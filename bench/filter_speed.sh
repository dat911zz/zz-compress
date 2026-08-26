#!/usr/bin/env bash
# In-memory throughput of every pre-filter, forward and inverse, on the real
# corpora -- so the figures the report quotes for filter cost trace to a file
# rather than to a scratch measurement.
#
# The inverse rate is the one that matters: it lands on the decode path and is
# what decides whether a filtered pipeline still clears the throughput target.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/bench/lib.sh"
F="$ROOT/bench/filters"
CORPUS="${CORPUS:-$ROOT/data/corpus}"
OUT="${OUT:-$ROOT/results/filter_speed.csv}"
PIN="${PIN:-taskset -c 0}"
REPS="${REPS:-7}"

mkdir -p "$WORK" "$(dirname "$OUT")"
trap 'rm -rf "$WORK"' EXIT
echo "file,bytes,direction,op,args,mbs,roundtrip" > "$OUT"

# file | forward | inverse
CASES=(
  "power.csv|csvsplit 9 ;|csvjoin ;"
  "silesia-sao|shuffle 4|unshuffle 4"
  "silesia-sao|delta 4|undelta 4"
  "silesia-sao|xor 4|unxor 4"
  "silesia-x-ray|shuffle 2|unshuffle 2"
  "silesia-x-ray|delta 2|undelta 2"
)

for spec in "${CASES[@]}"; do
  IFS='|' read -r fname fwd inv <<< "$spec"
  src="$CORPUS/$fname"
  [[ -f "$src" ]] || { echo "skip missing $fname"; continue; }
  n=$(stat -c%s "$src")
  fq=$(printf '%q ' $fwd); iq=$(printf '%q ' $inv)
  eval "$F $fq < '$src' > '$WORK/f.bin'" || { echo "  forward failed: $fname $fwd"; continue; }
  eval "$F $iq < '$WORK/f.bin' > '$WORK/b.bin'" || { echo "  inverse failed: $fname $inv"; continue; }
  rt="FAIL"; cmp -s "$WORK/b.bin" "$src" && rt="OK"

  read -r fop frest <<< "$fwd"; read -r iop irest <<< "$inv"
  fm=$($PIN "$F" bench "$fop" "$src" $frest "$REPS" 2>/dev/null | cut -d, -f5)
  im=$($PIN "$F" bench "$iop" "$WORK/f.bin" $irest "$REPS" 2>/dev/null | cut -d, -f5)
  printf '%s,%d,forward,%s,"%s",%s,%s\n' "$fname" "$n" "$fop" "$frest" "${fm:-}" "$rt" >> "$OUT"
  printf '%s,%d,inverse,%s,"%s",%s,%s\n' "$fname" "$n" "$iop" "$irest" "${im:-}" "$rt" >> "$OUT"
  printf '  %-16s %-18s forward %8s MB/s   inverse %8s MB/s   %s\n' \
    "$fname" "$fwd" "${fm:-?}" "${im:-?}" "$rt"
  rm -f "$WORK/f.bin" "$WORK/b.bin"
done
echo "wrote $OUT ($(( $(wc -l < "$OUT") - 1 )) rows)"
