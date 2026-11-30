#!/usr/bin/env bash
# Sequential build-performance matrix. Order interleaves candidates so slow drift
# (network, thermal, other host load) spreads across all of them.
cd "$(dirname "$0")/.."
for rep in 1 2 3 4 5; do for c in a b c d e; do
  for m in warm fe be; do scripts/build.sh "$c" "$m" "$rep" || echo "FAILED $c $m $rep"; done
done; done
for rep in 2 3; do for c in a b c d e; do scripts/build.sh "$c" cold "$rep" || echo "FAILED $c cold $rep"; done; done
for rep in 1 2; do for c in a b c d e; do scripts/build.sh "$c" dep "$rep" || echo "FAILED $c dep $rep"; done; done
# Leave every candidate image built from the unmodified tree.
for c in a b c d e; do scripts/build.sh "$c" warm 6 || echo "FAILED final $c"; done
echo MATRIX-DONE
