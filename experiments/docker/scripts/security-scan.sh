#!/usr/bin/env bash
# security-scan.sh <candidate> | --static
#   --static : Hadolint on every Dockerfile, Trivy config (Dockerfile misconfig),
#              Trivy fs on the dependency lock files. Repo mounted read-only.
#   <cand>   : Trivy image scan (vuln + secret) and CycloneDX SBOM of the candidate's
#              image(s), from a `docker save` tar (the scanner gets no Docker socket).
# Scanners run as digest-pinned containers; the vulnerability DB is downloaded once
# into the experiment volume vlx-trivy-cache and then frozen (--skip-db-update), so
# every candidate is scanned against the same DB.
source "$(dirname "$0")/lib.sh"
TRIVY=aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb
HADOLINT=hadolint/hadolint:v2.15.1@sha256:32dac94127fd60b7b7e3fbfc65e1383b9b5e25c9bfd7b8536de7a539fe68a12d
out=$RESULTS/security; mkdir -p "$out"
SCRATCH=${SCRATCH:-/tmp/claude-1000/-home-praveen-task-task03/2fb3392c-4a3c-4597-b9a9-9bdfbc1453ad/scratchpad/images}
mkdir -p "$SCRATCH"
trivy() { docker run --rm --network "${TRIVY_NET:-none}" -v vlx-trivy-cache:/root/.cache/trivy "$@"; }

if [[ ${1:-} == --static ]]; then
  for f in Dockerfile.baseline Dockerfile.single-stage Dockerfile.hardened-two-stage Dockerfile.three-stage \
           separate-services/Dockerfile.backend separate-services/Dockerfile.frontend; do
    name=$(basename "$f")
    docker run --rm -i "$HADOLINT" hadolint --no-fail --format json - <"$EXP_DIR/$f" >"$out/hadolint-$name.json"
    echo "hadolint $name: $(jq -c '[.[] | .code] ' "$out/hadolint-$name.json")"
  done
  docker run --rm -i "$HADOLINT" hadolint --version >"$out/hadolint-version.txt"
  trivy -v "$REPO:/src:ro" "$TRIVY" config --skip-check-update --format json /src/experiments/docker >"$out/trivy-config.json" 2>"$out/trivy-config.err" \
    || TRIVY_NET=bridge trivy -v "$REPO:/src:ro" "$TRIVY" config --format json /src/experiments/docker >"$out/trivy-config.json" 2>"$out/trivy-config.err"
  # Trivy only recognises the file name requirements.txt.
  trivy -v "$REPO/backend/requirements-prod.txt:/src/requirements.txt:ro" "$TRIVY" fs --skip-db-update --scanners vuln --format json \
    /src >"$out/trivy-fs-python.json" 2>"$out/trivy-fs-python.err"
  trivy -v "$REPO:/src:ro" "$TRIVY" fs --skip-db-update --scanners vuln --include-dev-deps --format json \
    /src/frontend/package-lock.json >"$out/trivy-fs-npm.json" 2>"$out/trivy-fs-npm.err"
  exit 0
fi

if [[ ${1:-} == --update-db ]]; then
  TRIVY_NET=bridge trivy "$TRIVY" image --download-db-only
  TRIVY_NET=bridge trivy "$TRIVY" image --download-java-db-only || true
  trivy "$TRIVY" version --format json | tee "$out/trivy-version.json"
  exit 0
fi

cand=$1
for img in $(images_of "$cand"); do
  tag=${img//[\/:]/_}
  docker save -o "$SCRATCH/$tag.tar" "$img"
  trivy -v "$SCRATCH:/images:ro" "$TRIVY" image --skip-db-update --skip-java-db-update --offline-scan \
    --scanners vuln,secret --format json --input "/images/$tag.tar" >"$out/trivy-image-$tag.json" 2>"$out/trivy-image-$tag.err"
  trivy -v "$SCRATCH:/images:ro" "$TRIVY" image --skip-db-update --skip-java-db-update --offline-scan \
    --scanners vuln --format cyclonedx --input "/images/$tag.tar" >"$out/sbom-$tag.cdx.json" 2>/dev/null
  rm -f "$SCRATCH/$tag.tar"
  "$PY" "$EXP_DIR/scripts/summarize_trivy.py" "$out/trivy-image-$tag.json" | tee "$out/summary-$tag.json"
done
