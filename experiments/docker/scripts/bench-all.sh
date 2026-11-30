#!/usr/bin/env bash
# One candidate at a time; everything else from the experiment stopped.
cd "$(dirname "$0")/.."
source scripts/lib.sh
for c in a b c d e; do compose "$c" stop >/dev/null 2>&1 || true; done
for c in b c d a e; do
  echo "== $c $(date +%T)"; scripts/benchmark.sh "$c" 5 || echo "FAILED bench $c"
  compose "$c" stop >/dev/null 2>&1 || true
done
echo BENCH-DONE
