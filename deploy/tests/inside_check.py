"""In-container checks, run as the container's runtime user:

    docker exec -i -w /app/backend <container> python - [--live] < deploy/tests/inside_check.py

Spec: DEP-05. Origin: experiments/docker/scripts on branch experiment/docker-architecture.

Prints one JSON object. Writes only to /tmp, /data and /backups (paths the
app itself writes). --live also scrapes one real Wikipedia article (network).
Gemini is never called: the pipeline check uses a fake verifier.
"""
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, "/app/backend")
LIVE = "--live" in sys.argv
out: dict = {}


def record(name, fn):
    started = time.perf_counter()
    try:
        value = fn()
        out[name] = {"ok": True, "value": value}
    except Exception as exc:  # noqa: BLE001 - report every failure
        out[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:400]}
    out[name]["seconds"] = round(time.perf_counter() - started, 2)


def identity():
    status = dict(
        line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line
    )
    keep = ("Uid", "Gid", "Groups", "CapEff", "CapPrm", "CapBnd", "CapAmb", "NoNewPrivs", "Seccomp")
    info = {k: status[k].strip() for k in keep if k in status}
    info["euid"] = os.geteuid()
    return info


def mounts():
    rows = []
    for line in Path("/proc/self/mounts").read_text().splitlines():
        dev, mnt, fstype, opts, *_ = line.split()
        if mnt in ("/", "/tmp", "/data", "/backups", "/dev/shm", "/run/secrets") or mnt.startswith("/run/secrets"):
            rows.append({"mount": mnt, "type": fstype, "opts": ",".join(o for o in opts.split(",") if not o.startswith(("lowerdir", "upperdir", "workdir")))})
    return rows


PROBE_DIRS = [
    "/", "/app", "/app/backend", "/app/backend/app", "/app/frontend/dist", "/opt/venv",
    "/usr/local/lib/python3.12/site-packages", "/ms-playwright", "/etc", "/usr/local/bin",
    "/home/verifylens", "/var/tmp", "/tmp", "/dev/shm", "/data", "/backups", "/run/secrets",
]
PROBE_FILES = ["/app/backend/app/main.py", "/app/frontend/dist/index.html", "/etc/passwd"]


def write_probes():
    result = {}
    for d in PROBE_DIRS:
        if not os.path.isdir(d):
            result[d] = "absent"
            continue
        try:
            fd, path = tempfile.mkstemp(dir=d, prefix=".probe-")
            os.close(fd)
            os.unlink(path)
            result[d] = "WRITABLE"
        except OSError as exc:
            result[d] = f"denied ({exc.strerror})"
    for f in PROBE_FILES + [_playwright_init()]:
        if not f or not os.path.exists(f):
            continue
        try:
            with open(f, "a"):
                pass
            result[f] = "WRITABLE"
        except OSError as exc:
            result[f] = f"denied ({exc.strerror})"
    return result


def _playwright_init():
    try:
        import playwright
        return playwright.__file__
    except ImportError:
        return None


def secrets_readable():
    base = Path("/run/secrets")
    return {p.name: {"readable": os.access(p, os.R_OK), "mode": oct(p.stat().st_mode & 0o777),
                     "uid": p.stat().st_uid} for p in sorted(base.glob("*"))} if base.is_dir() else "absent"


def sqlite_rw():
    from sqlalchemy import text
    from sqlmodel import Session
    from app.infra.db.database import DB_FILE, engine
    with Session(engine) as s:
        mode = s.exec(text("PRAGMA journal_mode")).one()[0]
        s.exec(text("CREATE TABLE IF NOT EXISTS _vlx_probe (id INTEGER PRIMARY KEY, at TEXT)"))
        s.exec(text("INSERT INTO _vlx_probe (at) VALUES (datetime('now'))"))
        s.commit()
        n = s.exec(text("SELECT COUNT(*) FROM _vlx_probe")).one()[0]
    files = sorted(p.name for p in DB_FILE.parent.iterdir())
    return {"db": str(DB_FILE), "journal_mode": mode, "probe_rows": n, "files": files}


def chromium_offline():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content("<h1 id=t>verifylens</h1><script>document.title='ok:'+(1+1)</script>")
            return {"title": page.title(), "text": page.inner_text("#t"), "version": browser.version}
        finally:
            browser.close()


def chromium_sandbox():
    """Can Chromium start with its own sandbox (chromium_sandbox=True)?"""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, chromium_sandbox=True)
        try:
            page = browser.new_page()
            page.set_content("<p>sandboxed</p>")
            return page.inner_text("p")
        finally:
            browser.close()


def wikipedia_live():
    from playwright.sync_api import sync_playwright
    from app.services.wikipedia_service import download_infobox_image, scrape_article
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            data = scrape_article(page, "Eiffel Tower")
            img = download_infobox_image(page, data["image_url"], Path(tmp) / "downloads")
            return {"title": data["title"], "fields": len(data["fields"]), "image_bytes": img.stat().st_size}
        finally:
            browser.close()


def pipeline_fake_gemini():
    """Full PipelineService (real Chromium + Wikipedia, fake Gemini) -> report."""
    from app.config import Settings
    from app.dto.models import VerificationDTO
    from app.services.pipeline_service import PipelineService

    def fake_verify(article, image_path, gemini, *, blind_description=None):
        assert image_path.stat().st_size > 0
        return VerificationDTO(description="fake (experiment)", matches=True, reason="fake verifier")

    svc = PipelineService(Settings(), verifier=fake_verify, describer=lambda *_a, **_k: "fake description")
    with tempfile.TemporaryDirectory() as tmp:
        r = svc.generate_with_details("Eiffel Tower", Path(tmp), mode="thorough")
        return {"title": r.article.title, "report_bytes": r.report_path.stat().st_size, "labels": r.labels.status}


def backup():
    import contextlib
    import io
    from scripts.backup_db import main
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main(["--keep", "3"])
    files = sorted(p.name for p in Path(os.environ.get("BACKUP_DIR", "/backups")).glob("*.db"))
    with sqlite3.connect(f"file:{Path(os.environ['BACKUP_DIR']) / files[-1]}?mode=ro", uri=True) as c:
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    return {"rc": rc, "count": len(files), "latest": files[-1], "tables": len(tables)}


def zombies():
    z = []
    for st in Path("/proc").glob("[0-9]*/stat"):
        try:
            parts = st.read_text().rsplit(")", 1)[1].split()
            if parts[0] == "Z":
                z.append(st.parent.name)
        except OSError:
            pass
    return {"zombies": len(z), "pid1": Path("/proc/1/cmdline").read_bytes().replace(b"\0", b" ").decode()[:80]}


def pip_cache():
    import subprocess
    r = subprocess.run([sys.executable, "-m", "pip", "cache", "dir"], capture_output=True, text=True)
    return {"rc": r.returncode, "out": (r.stdout + r.stderr).strip()[:200],
            "root_cache_exists": os.path.exists("/root/.cache/pip")}


record("identity", identity)
record("mounts", mounts)
record("write_probes", write_probes)
record("secrets", secrets_readable)
record("sqlite_rw", sqlite_rw)
record("chromium_offline", chromium_offline)
record("chromium_sandbox", chromium_sandbox)
if LIVE:
    record("wikipedia_live", wikipedia_live)
    record("pipeline_fake_gemini", pipeline_fake_gemini)
record("backup", backup)
record("zombies", zombies)
record("pip_cache", pip_cache)
print(json.dumps(out, indent=1))
