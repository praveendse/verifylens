#!/usr/bin/env bash
# Re-run of the builds that failed during the 2026-11-30 network outage (DNS / Docker Hub).
cd "$(dirname "$0")/.."
for c in a b c d e; do scripts/build.sh "$c" cold 3 || echo "FAILED $c cold 3"; done
for c in a b c d e; do scripts/build.sh "$c" dep 1 || echo "FAILED $c dep 1"; done
for c in a b c d e; do scripts/build.sh "$c" warm 6 || echo "FAILED final $c"; done
echo MATRIX-DONE
