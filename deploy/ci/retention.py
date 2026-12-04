#!/usr/bin/env python3
"""Registry retention for VerifyLens images. Spec: DEP-21, DEP-23.

    retention.py --backend ghcr|registry --repo <host/path> [--keep 5] [--grace-days 3]
                 [--protect sha256:...]... [--dry-run]

Policy (plan()):
  - A version is "successful" if it has a tag deployed-run-<run_id>-<attempt>
    (added after the VM reported healthy). Order: newest deploy run first.
  - Keep the newest <keep> successful versions.
  - Keep versions that never deployed successfully for <grace-days> (in-flight
    builds, failed deploys under investigation); delete them afterwards.
  - Never delete a --protect digest (running and rollback image), the newest
    successful version, or an untagged version (on GHCR these can be the
    platform/attestation manifests of a kept image). Refuse to run if the plan would leave no successful version.
  - A Cosign signature (tag sha256-<image hex>[.sig|.att]) is kept exactly as long
    as the image it signs, and is never counted as a version (DEP-32).

Backends:
  ghcr      GitHub REST API (GITHUB_TOKEN env; needs packages: write and admin on
            the package). Owner and package come from --repo ghcr.io/<owner>/<name>.
  registry  OCI distribution API (registry.py; local test registry with delete enabled).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from registry import Registry, split_ref  # noqa: E402

DEPLOYED = re.compile(r"^deployed-run-(\d+)-(\d+)$")
SIGNATURE = re.compile(r"^sha256-([0-9a-f]{64})(?:\.(?:sig|att|sbom))?$")


def signature_subject(tag: str) -> str | None:
    """'sha256-<hex>[.sig]' (where Cosign stores a signature) -> 'sha256:<hex>' of the signed image."""
    m = SIGNATURE.match(tag)
    return f"sha256:{m.group(1)}" if m else None


def signed_image(version: dict) -> str | None:
    """Digest of the image this version signs, if every tag of it is a signature tag."""
    subjects = {signature_subject(t) for t in version["tags"]}
    return subjects.pop() if version["tags"] and len(subjects) == 1 and None not in subjects else None


class PolicyError(Exception):
    pass


def deploy_order(tags: list[str]) -> tuple[int, int] | None:
    """Newest deploy marker of a version as (run_id, attempt), or None if never deployed."""
    marks = [(int(m.group(1)), int(m.group(2))) for t in tags if (m := DEPLOYED.match(t))]
    return max(marks) if marks else None


def plan(versions: list[dict], keep: int, grace_days: float, protect: set[str], now: dt.datetime) -> dict:
    """versions: [{id, digest, tags, created (aware datetime)}] -> {keep: {digest: reason}, delete: [version]}."""
    if keep < 1:
        raise PolicyError("keep must be >= 1")
    signatures = [v for v in versions if signed_image(v)]
    versions = [v for v in versions if not signed_image(v)]
    deployed = sorted((v for v in versions if deploy_order(v["tags"])), key=lambda v: deploy_order(v["tags"]),
                      reverse=True)
    keep_map: dict[str, str] = {}
    for i, v in enumerate(deployed[:keep]):
        keep_map[v["digest"]] = "newest successful" if i == 0 else f"successful #{i + 1}"
    for v in versions:
        if v["digest"] in protect:
            keep_map.setdefault(v["digest"], "protected (running or rollback)")
        elif not v["tags"]:
            # On GHCR the platform/attestation manifests of an index are untagged
            # versions; deleting them would break a kept image. Left for manual review.
            keep_map.setdefault(v["digest"], "untagged (possible child of an index)")
        elif not deploy_order(v["tags"]) and now - v["created"] < dt.timedelta(days=grace_days):
            keep_map.setdefault(v["digest"], f"not deployed, younger than {grace_days} days")
    delete = [v for v in versions if v["digest"] not in keep_map]
    for sig in signatures:  # DEP-32: a signature lives exactly as long as its image
        if signed_image(sig) in keep_map:
            keep_map.setdefault(sig["digest"], f"signature of {signed_image(sig)[:19]}")
        else:
            delete.append(sig)

    if deployed and deployed[0]["digest"] not in keep_map:
        raise PolicyError("plan would delete the newest successful version")
    if deployed and not any(v["digest"] in keep_map for v in deployed):
        raise PolicyError("plan would leave no successful version")
    missing = protect - {v["digest"] for v in versions}
    return {"keep": keep_map, "delete": delete, "protected_not_found": sorted(missing)}


# -- backends -----------------------------------------------------------------
def _parse_time(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


class Ghcr:
    API = "https://api.github.com"

    def __init__(self, repo: str):
        host, path, _ = split_ref(repo)
        if host != "ghcr.io":
            raise SystemExit("ghcr backend needs a ghcr.io/<owner>/<name> repository")
        self.owner, _, name = path.partition("/")
        self.package = urllib.parse.quote(name, safe="")
        self.token = os.environ["GITHUB_TOKEN"]
        kind = self._get(f"/users/{self.owner}")["type"]
        self.prefix = f"/orgs/{self.owner}" if kind == "Organization" else f"/users/{self.owner}"

    def _req(self, method: str, path: str):
        req = urllib.request.Request(self.API + path, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"})
        return urllib.request.urlopen(req, timeout=60)

    def _get(self, path: str):
        with self._req("GET", path) as r:
            return json.load(r)

    def versions(self) -> list[dict]:
        out, page = [], 1
        while True:
            batch = self._get(f"{self.prefix}/packages/container/{self.package}/versions?per_page=100&page={page}")
            for v in batch:
                out.append({"id": v["id"], "digest": v["name"], "created": _parse_time(v["created_at"]),
                            "tags": v.get("metadata", {}).get("container", {}).get("tags", [])})
            if len(batch) < 100:
                return out
            page += 1

    def delete(self, version: dict) -> None:
        with self._req("DELETE", f"{self.prefix}/packages/container/{self.package}/versions/{version['id']}"):
            pass

    def visibility(self) -> str:
        return self._get(f"{self.prefix}/packages/container/{self.package}")["visibility"]


class LocalRegistry:
    def __init__(self, repo: str):
        host, path, _ = split_ref(repo)
        self.reg = Registry(host, path)

    def versions(self) -> list[dict]:
        by_digest: dict[str, dict] = {}
        for tag in self.reg.tags():
            d = self.reg.resolve(tag)
            by_digest.setdefault(d, {"id": d, "digest": d, "tags": []})["tags"].append(tag)
        for v in by_digest.values():
            if signed_image(v):  # Sigstore bundle index: no image labels; follows its image (DEP-32)
                v["created"] = dt.datetime.now(dt.timezone.utc)
                continue
            created = self.reg.labels(v["digest"]).get("org.opencontainers.image.created", "")
            v["created"] = _parse_time(created) if created else dt.datetime.now(dt.timezone.utc)
        return list(by_digest.values())

    def delete(self, version: dict) -> None:
        self.reg.delete(version["digest"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", choices=("ghcr", "registry"), required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--keep", type=int, default=5)
    ap.add_argument("--grace-days", type=float, default=3)
    ap.add_argument("--protect", action="append", default=[])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--now", help="ISO time, for tests")
    ap.add_argument("--check-private", action="store_true", help="ghcr: fail if the package is not private")
    ap.add_argument("--only-check-private", action="store_true", help="ghcr: visibility check, no retention")
    a = ap.parse_args()
    a.check_private = a.check_private or a.only_check_private

    backend = Ghcr(a.repo) if a.backend == "ghcr" else LocalRegistry(a.repo)
    if a.check_private and a.backend == "ghcr":
        vis = backend.visibility()
        print(f"package visibility: {vis}")
        if vis != "private":
            print("::error::GHCR package is not private (spec DEP-13)")
            return 1
        if a.only_check_private:
            return 0
    now = _parse_time(a.now) if a.now else dt.datetime.now(dt.timezone.utc)
    versions = backend.versions()
    try:
        p = plan(versions, a.keep, a.grace_days, {d for d in a.protect if d}, now)
    except PolicyError as e:
        print(f"::error::retention refused: {e}")
        return 1
    report = {
        "versions": len(versions),
        "keep": [{"digest": d, "reason": r, "tags": next(v["tags"] for v in versions if v["digest"] == d)}
                 for d, r in p["keep"].items()],
        "delete": [{"digest": v["digest"], "tags": v["tags"]} for v in p["delete"]],
        "protected_not_found": p["protected_not_found"],
        "dry_run": a.dry_run,
    }
    print(json.dumps(report, indent=1))
    if not a.dry_run:
        for v in p["delete"]:
            backend.delete(v)
    return 0


if __name__ == "__main__":
    sys.exit(main())
