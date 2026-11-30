#!/usr/bin/env bash
# Remainder of the build matrix after reducing dependency-change reps to 1 (see PROGRESS).
cd "$(dirname "$0")/.."
while pgrep -f "build.sh c cold 2" >/dev/null; do sleep 5; done
for c in d e; do scripts/build.sh "$c" cold 2 || echo "FAILED $c cold 2"; done
for c in a b c d e; do scripts/build.sh "$c" cold 3 || echo "FAILED $c cold 3"; done
for c in a b c d e; do scripts/build.sh "$c" dep 1 || echo "FAILED $c dep 1"; done
for c in a b c d e; do scripts/build.sh "$c" warm 6 || echo "FAILED final $c"; done
echo MATRIX-DONE
