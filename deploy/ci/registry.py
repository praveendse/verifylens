#!/usr/bin/env python3
"""Minimal OCI registry client (standard library only). Spec: DEP-04, 09, 14, 21.

    registry.py resolve <repo>:<tag>            -> prints sha256:... (exit 1 if missing)
    registry.py labels  <repo>@<digest|tag>     -> prints the image's labels as JSON
    registry.py tag     <repo>@<digest> <tag>   -> adds a tag (manifest copy, no layer transfer)
    registry.py tags    <repo>                  -> prints all tags as JSON
    registry.py delete  <repo>@<digest>         -> deletes a manifest (local registry only; GHCR uses REST)

<repo> is host/path, e.g. ghcr.io/owner/verifylens or 127.0.0.1:5000/vlx/verifylens.
Credentials come from the environment only (REGISTRY_USER, REGISTRY_PASSWORD), never
from arguments. REGISTRY_INSECURE=1 uses http (local test registry).
Works with Basic auth (registry:2 + htpasswd) and Bearer token auth (ghcr.io).
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

MANIFEST_TYPES = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])
INDEX_TYPES = {"application/vnd.oci.image.index.v1+json",
               "application/vnd.docker.distribution.manifest.list.v2+json"}


class RegistryError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are followed by hand so credentials never go to another host
    (urllib would copy the Authorization header to GHCR's blob storage CDN)."""
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def split_ref(ref: str) -> tuple[str, str, str]:
    """'host/path[:tag|@digest]' -> (host, path, reference or '')."""
    host, _, rest = ref.partition("/")
    if not rest or ("." not in host and ":" not in host and host != "localhost"):
        raise RegistryError(f"reference must start with a registry host: {ref!r}")
    if "@" in rest:
        path, _, reference = rest.partition("@")
    elif re.search(r":[^/]+$", rest):
        path, _, reference = rest.rpartition(":")
    else:
        path, reference = rest, ""
    return host, path, reference


class Registry:
    def __init__(self, host: str, path: str):
        self.host, self.path = host, path
        scheme = "http" if os.environ.get("REGISTRY_INSECURE") == "1" else "https"
        self.base = f"{scheme}://{host}/v2/{path}"
        self._auth: str | None = None
        user, pw = os.environ.get("REGISTRY_USER", ""), os.environ.get("REGISTRY_PASSWORD", "")
        self._basic = "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode() if pw else None

    # -- HTTP with auth challenge handling ------------------------------------
    def _request(self, method: str, url: str, headers: dict | None = None, data: bytes | None = None,
                 scope: str = "pull"):
        headers = dict(headers or {})
        for attempt in range(2):
            if self._auth:
                headers["Authorization"] = self._auth
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                return _OPENER.open(req, timeout=60)
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 303, 307, 308) and method == "GET":
                    location = urllib.parse.urljoin(url, e.headers["Location"])
                    same_host = urllib.parse.urlsplit(location).netloc == urllib.parse.urlsplit(url).netloc
                    plain = {k: v for k, v in headers.items() if k != "Authorization" or same_host}
                    return _OPENER.open(urllib.request.Request(location, headers=plain), timeout=60)
                if e.code == 401 and attempt == 0:
                    self._authenticate(e.headers.get("WWW-Authenticate", ""), scope)
                    continue
                raise

    def _authenticate(self, challenge: str, scope: str) -> None:
        if challenge.lower().startswith("basic"):
            if not self._basic:
                raise RegistryError("registry wants credentials: set REGISTRY_USER/REGISTRY_PASSWORD")
            self._auth = self._basic
            return
        if not challenge.lower().startswith("bearer"):
            raise RegistryError(f"unsupported auth challenge: {challenge[:40]!r}")
        params = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        query = {"service": params.get("service", ""), "scope": f"repository:{self.path}:{scope}"}
        token_url = params["realm"] + "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(token_url, headers={"Authorization": self._basic} if self._basic else {})
        with urllib.request.urlopen(req, timeout=60) as r:
            body = json.load(r)
        self._auth = "Bearer " + (body.get("token") or body["access_token"])

    # -- operations -----------------------------------------------------------
    def manifest(self, reference: str) -> tuple[bytes, str, str]:
        """-> (raw bytes, content type, digest). Raises RegistryError(404) if missing."""
        try:
            with self._request("GET", f"{self.base}/manifests/{reference}", {"Accept": MANIFEST_TYPES}) as r:
                raw = r.read()
                return raw, r.headers.get("Content-Type", ""), r.headers.get("Docker-Content-Digest", "")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise RegistryError(f"not found: {self.host}/{self.path}:{reference}") from None
            raise

    def resolve(self, reference: str) -> str:
        raw, _, digest = self.manifest(reference)
        if not digest:  # some registries omit the header; compute it
            import hashlib
            digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        return digest

    def labels(self, reference: str) -> dict:
        raw, ctype, _ = self.manifest(reference)
        doc = json.loads(raw)
        if ctype in INDEX_TYPES or doc.get("manifests"):
            # Pick the linux/amd64 image; skip attestation manifests (platform unknown/unknown).
            images = [m for m in doc["manifests"]
                      if m.get("platform", {}).get("os") == "linux"
                      and m.get("platform", {}).get("architecture") == "amd64"]
            if not images:
                raise RegistryError("no linux/amd64 image in index")
            raw, _, _ = self.manifest(images[0]["digest"])
            doc = json.loads(raw)
        cfg_digest = doc["config"]["digest"]
        with self._request("GET", f"{self.base}/blobs/{cfg_digest}") as r:
            config = json.load(r)
        return config.get("config", {}).get("Labels") or {}

    def tag(self, digest: str, new_tag: str) -> None:
        raw, ctype, _ = self.manifest(digest)
        with self._request("PUT", f"{self.base}/manifests/{new_tag}", {"Content-Type": ctype}, raw,
                           scope="pull,push"):
            pass
        if self.resolve(new_tag) != digest:
            raise RegistryError(f"tag {new_tag} does not point at {digest} after tagging")

    def tags(self) -> list[str]:
        out, url = [], f"{self.base}/tags/list?n=1000"
        while url:
            with self._request("GET", url) as r:
                out += json.load(r).get("tags") or []
                link = r.headers.get("Link", "")
            m = re.search(r"<([^>]+)>", link)
            url = urllib.parse.urljoin(url, m.group(1)) if m else ""
        return out

    def delete(self, digest: str) -> None:
        with self._request("DELETE", f"{self.base}/manifests/{digest}", scope="pull,push,delete"):
            pass


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, ref = argv[0], argv[1]
    host, path, reference = split_ref(ref)
    reg = Registry(host, path)
    try:
        if cmd == "resolve":
            print(reg.resolve(reference or "latest"))
        elif cmd == "labels":
            print(json.dumps(reg.labels(reference), indent=1, sort_keys=True))
        elif cmd == "tag":
            reg.tag(reference, argv[2])
        elif cmd == "tags":
            print(json.dumps(reg.tags()))
        elif cmd == "delete":
            reg.delete(reference)
        else:
            print(f"unknown command {cmd}", file=sys.stderr)
            return 2
    except RegistryError as e:
        print(f"registry: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
