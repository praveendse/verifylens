#!/usr/bin/env bash
# opt-round.sh <label> <candidates...>: rebuild, record size, full validation.
cd "$(dirname "$0")/.."; source scripts/lib.sh
label=$1; shift
for c in "$@"; do
  scripts/build.sh "$c" "$label" 1 || { echo "FAILED build $c"; continue; }
  for i in $(images_of "$c"); do echo "$c $i $(docker image inspect -f '{{.Size}}' $i)" >> "$RESULTS/build/$label-sizes.txt"; done
  scripts/validate.sh "$c" > /dev/null 2>&1 || echo "FAILED validate $c"
  mkdir -p "$RESULTS/validate-$label"; cp -r "$RESULTS/validate/$c" "$RESULTS/validate/$c.json" "$RESULTS/validate-$label/" 
  jq -c --arg l "$label" '{label:$l,candidate,functional_1,functional_2,healthy_s}' "$RESULTS/validate/$c.json"
  compose "$c" stop >/dev/null 2>&1
done
echo OPT-DONE
