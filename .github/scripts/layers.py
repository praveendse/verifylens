"""TEMPORARY helper for build-cache-check.yml: print an image's layer digests as JSON.

Usage: layers.py <host/path:tag>   (REGISTRY_INSECURE=1 for a local http registry)
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "deploy", "ci"))
from registry import Registry, split_ref  # noqa: E402

host, path, tag = split_ref(sys.argv[1])
reg = Registry(host, path)
raw, _, _ = reg.manifest(tag)
doc = json.loads(raw)
if doc.get("manifests"):  # index: take the linux/amd64 image
    child = next(m for m in doc["manifests"] if m.get("platform", {}).get("architecture") == "amd64")
    raw, _, _ = reg.manifest(child["digest"])
    doc = json.loads(raw)
print(json.dumps([layer["digest"] for layer in doc["layers"]]))
