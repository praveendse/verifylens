"""Black-box API/UI checks against a running container (host side). Spec: DEP-05.

    python functional_check.py http://127.0.0.1:18080 [--search] [--expect-records N]

Assumes an admin "vlxadmin" exists (deploy/ci/container-test.sh creates it with
scripts.bootstrap_admin). Prints JSON; exit 1 if any check failed. Needs httpx.
Origin: experiments/docker/scripts on branch experiment/docker-architecture.
The refresh cookie is Secure, so it is carried by hand over plain HTTP.
"""
import json
import re
import sys

import httpx

BASE = sys.argv[1].rstrip("/")
API = BASE + "/api/v1"
ADMIN = ("vlxadmin", "vlx-admin-pass-123456")
USER = ("vlxuser", "vlx-user-pass-1234567")
USER_FINAL_PW = "vlx-user-changed-7654321"  # admin-created users must change their password
CSRF = {"X-Requested-With": "verifylens"}
checks: list[dict] = []


def check(name, cond, detail=""):
    checks.append({"check": name, "pass": bool(cond), "detail": str(detail)[:200]})
    return cond


def login(c, user, pw):
    r = c.post(API + "/auth/login", data={"username": user, "password": pw})
    cookie = None
    m = re.search(r"verifylens_refresh=([^;]+)", r.headers.get("set-cookie", ""))
    if m:
        cookie = m.group(1)
    return r, cookie


with httpx.Client(timeout=180) as c:
    r = c.get(API + "/health")
    check("health 200", r.status_code == 200, r.text)

    r = c.get(BASE + "/")
    check("UI index served", r.status_code == 200 and 'id="root"' in r.text, r.status_code)
    check("UI index no-cache", "no-cache" in r.headers.get("cache-control", ""), r.headers.get("cache-control"))
    assets = re.findall(r'/assets/[^"]+\.js', r.text)
    if check("UI references a JS asset", assets, assets[:1]):
        a = c.get(BASE + assets[0])
        check("JS asset served", a.status_code == 200 and "javascript" in a.headers.get("content-type", ""),
              (a.status_code, a.headers.get("content-type")))
    r = c.get(BASE + "/history/some-client-route")
    check("SPA fallback -> index", r.status_code == 200 and 'id="root"' in r.text, r.status_code)
    r = c.get(API + "/does-not-exist")
    check("unknown API path -> JSON 404", r.status_code == 404 and r.headers.get("content-type", "").startswith("application/json"), r.text)
    r = c.get(BASE + "/../../etc/passwd")
    check("no path traversal", "root:" not in r.text, r.status_code)

    r = c.get(API + "/history")
    check("history requires auth (401)", r.status_code == 401, r.status_code)

    r, admin_cookie = login(c, *ADMIN)
    ok = check("admin login", r.status_code == 200 and "access_token" in r.text, r.status_code)
    admin = {"Authorization": f"Bearer {r.json()['access_token']}"} if ok else {}
    check("refresh cookie set (HttpOnly, Secure, SameSite=Strict, path)",
          all(s in r.headers.get("set-cookie", "") for s in ("HttpOnly", "Secure", "SameSite=strict", "Path=/api/v1/auth")),
          r.headers.get("set-cookie", "")[:160].replace(admin_cookie or "", "<redacted>"))

    r = c.get(API + "/auth/me", headers=admin)
    check("me = admin", r.status_code == 200 and r.json().get("role") == "admin", r.text)

    # Refresh: CSRF header required, then rotation.
    jar = {"Cookie": f"verifylens_refresh={admin_cookie}"}
    r = c.post(API + "/auth/refresh", headers=jar)
    check("refresh without CSRF header rejected", r.status_code in (400, 401, 403), r.status_code)
    r = c.post(API + "/auth/refresh", headers={**jar, **CSRF})
    check("refresh with CSRF header -> new token", r.status_code == 200 and "access_token" in r.text, r.status_code)
    m = re.search(r"verifylens_refresh=([^;]+)", r.headers.get("set-cookie", ""))
    check("refresh rotates cookie", m and m.group(1) != admin_cookie)
    # Within ROTATION_GRACE (30 s) the old cookie still yields a token but no new cookie.
    r = c.post(API + "/auth/refresh", headers={**jar, **CSRF})
    check("old cookie within 30 s grace: token, no new cookie",
          r.status_code == 200 and "verifylens_refresh=" not in r.headers.get("set-cookie", ""), r.status_code)

    # Users / RBAC
    r = c.post(API + "/users", headers=admin, json={"username": USER[0], "password": USER[1], "role": "user"})
    check("admin creates user (201, or 409 if exists)", r.status_code in (200, 201, 409), r.status_code)
    r, _ = login(c, USER[0], USER_FINAL_PW)
    if r.status_code != 200:  # first run: initial password, forced change
        r, _ = login(c, *USER)
        tmp = {"Authorization": f"Bearer {r.json().get('access_token', '')}"}
        check("new user blocked until password change (403)", c.get(API + "/history", headers=tmp).status_code == 403)
        r = c.post(API + "/auth/password", headers=tmp, json={"current_password": USER[1], "new_password": USER_FINAL_PW})
        check("user changes password", r.status_code == 200, r.status_code)
    ok = check("user session", r.status_code == 200, r.status_code)
    user = {"Authorization": f"Bearer {r.json()['access_token']}"} if ok else {}
    for path in ("/users", "/admin/overview", "/users/count"):
        r = c.get(API + path, headers=user)
        check(f"user forbidden {path} (403)", r.status_code == 403, r.status_code)
    r = c.get(API + "/admin/overview", headers=admin)
    check("admin overview 200", r.status_code == 200, r.status_code)
    r = c.get(API + "/history", headers=user)
    check("user history 200", r.status_code == 200, r.status_code)
    r = c.get(API + "/history", headers={"Authorization": "Bearer not-a-token"})
    check("bad token -> 401", r.status_code == 401, r.status_code)

    if "--search" in sys.argv:
        # Real Chromium + live Wikipedia; Gemini has a dummy key so the search must
        # fail cleanly at the Gemini step and be saved in history as an error.
        r = c.post(API + "/search", headers=admin, json={"topic": "Eiffel Tower"})
        check("search reaches Gemini step and fails cleanly (5xx JSON)", r.status_code in (500, 503) and "detail" in r.text,
              (r.status_code, r.text[:120]))
        h = c.get(API + "/history", headers=admin).json()
        check("failed search saved in history", any(i.get("query") == "Eiffel Tower" for i in h), len(h))

    stats = c.get(API + "/history/stats", headers=admin)
    hist = c.get(API + "/history", headers=admin)
    n = stats.json().get("total", -1) if stats.status_code == 200 else -1
    check("history stats 200", stats.status_code == 200, stats.text[:120])
    check("history list 200", hist.status_code == 200, hist.status_code)
    if "--expect-records" in sys.argv:
        want = int(sys.argv[sys.argv.index("--expect-records") + 1])
        check(f"history persisted ({want} records)", n == want, n)

    r = c.post(API + "/auth/logout", headers={**CSRF, "Cookie": f"verifylens_refresh={m.group(1) if m else ''}"})
    check("logout 204", r.status_code == 204, r.status_code)

failed = [c_ for c_ in checks if not c_["pass"]]
print(json.dumps({"base": BASE, "passed": len(checks) - len(failed), "failed": len(failed),
                  "history_records": n, "checks": checks}, indent=1))
sys.exit(1 if failed else 0)
