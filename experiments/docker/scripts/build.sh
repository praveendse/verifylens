#!/usr/bin/env bash
# build.sh <candidate a|b|c|d|e> <mode> <rep>
#   mode: cold  = --no-cache (base images already local; their pull is timed separately)
#         warm  = no source change
#         fe    = frontend-only change (temporary untracked file frontend/src/__bench_marker.ts)
#         be    = backend-only change  (temporary untracked file backend/app/__bench_marker.py)
#         dep   = dependency change    (comment appended to backend/requirements-prod.txt, restored after)
# Writes results/build/<cand>-<mode>-<rep>.{log,json}. Never prunes caches.
source "$(dirname "$0")/lib.sh"
cand=$1 mode=$2 rep=${3:-1}
out=$RESULTS/build; mkdir -p "$out"
log=$out/$cand-$mode-$rep.log
req=$REPO/backend/requirements-prod.txt
cleanup_marks() {
  rm -f "$REPO/frontend/src/__bench_marker.ts" "$REPO/backend/app/__bench_marker.py"
  if [[ -f $req.vlx-orig ]]; then mv "$req.vlx-orig" "$req"; fi
}
trap cleanup_marks EXIT
stamp=$(date +%s%N)
case $mode in
  fe)  echo "export const benchMarker = '$stamp';" > "$REPO/frontend/src/__bench_marker.ts" ;;
  be)  echo "BENCH_MARKER = '$stamp'" > "$REPO/backend/app/__bench_marker.py" ;;
  dep) cp "$req" "$req.vlx-orig"; echo "# bench $stamp" >> "$req" ;;
esac
flags=(); [[ $mode == cold ]] && flags+=(--no-cache)
state=$(host_state)
t0=$(date +%s.%N)
rc=0
compose "$cand" --progress plain build "${flags[@]}" >"$log" 2>&1 || rc=$?
t1=$(date +%s.%N)
cleanup_marks; trap - EXIT
secs=$(echo "$t1 - $t0" | bc | awk "{printf \"%.3f\", \$1}")
steps=$("$PY" "$EXP_DIR/scripts/parse_buildlog.py" "$log")
printf '{"candidate":"%s","mode":"%s","rep":%s,"rc":%s,"seconds":%s,"host":%s,"steps":%s}\n' \
  "$cand" "$mode" "$rep" "$rc" "$secs" "$state" "$steps" | tee "$out/$cand-$mode-$rep.json" | jq -c '{candidate,mode,rep,rc,seconds}'
exit $rc
