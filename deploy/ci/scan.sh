#!/usr/bin/env bash
# Scan the built image (vulnerabilities + secrets), write a CycloneDX SBOM, apply
# the vulnerability gate. Spec: DEP-06 to DEP-08. Usage: scan.sh <image> <out-dir>
#
# TRIVY_CACHE: host directory or Docker volume for Trivy's database (optional).
# shellcheck source=deploy/ci/lib.sh
source "$(dirname "$0")/lib.sh"
IMAGE=${1:?image}; OUT=$(mkdir -p "${2:?out dir}" && cd "$2" && pwd)
TRIVY=aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb

work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
docker save -o "$work/image.tar" "$IMAGE"
chmod 644 "$work/image.tar"
cache=(); if [[ -n ${TRIVY_CACHE:-} ]]; then cache=(-v "$TRIVY_CACHE:/root/.cache/"); fi
trivy() { docker run --rm "${cache[@]}" -v "$work/image.tar:/image.tar:ro" "$TRIVY" "$@"; }

trivy image --quiet --input /image.tar --scanners vuln,secret --format json >"$OUT/trivy-image.json"
trivy image --quiet --input /image.tar --format cyclonedx >"$OUT/sbom.cdx.json"

set +e
"$PY" "$CI_DIR/vuln_gate.py" "$OUT/trivy-image.json" "$REPO_ROOT/security/vulnerability-exceptions.toml" \
  --summary "$OUT/gate.md" --json "$OUT/gate.json"
rc=$?
set -e
summary "$OUT/gate.md"
exit "$rc"
