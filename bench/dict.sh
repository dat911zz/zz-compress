#!/usr/bin/env bash
# Phase 3: when does a trained dictionary actually pay?
#
# In whole-stream mode a shared dictionary is close to pointless -- the match
# finder already has the entire prefix. It earns its keep only when the stream is
# cut into independently-decodable pieces, which is what the brief's parallel
# decoding requires, because every piece after the first then starts cold. So the
# experiment sweeps *block size*: the dictionary should be invisible at 16 MiB
# blocks and decisive at 64 KiB ones, and the crossover is the useful number.
#
# The dictionary is not free:
#   * it is trained on a disjoint prefix, never on the bytes it is scored against;
#   * its size is charged once against the whole measured stream in
#     `amortised_ratio` = measured / (sum of block sizes + dictionary size).
#     That figure depends on how much data happened to be measured, which is an
#     arbitrary choice, so the row also carries `break_even_bytes`: how much
#     stream must pass through before the dictionary has paid for itself,
#         D / (1/r_without - 1/r_with),
#     which is the number that actually decides whether to ship one;
#   * the decoder must hold it resident, so it counts against the memory budget
#     and is reported in `dict_bytes`.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/bench/lib.sh"
CORPUS="${CORPUS:-$ROOT/data/corpus}"
OUT="${OUT:-$ROOT/results/dictionary.csv}"
PIN="${PIN:-taskset -c 0}"
TRAIN_FRAC="${TRAIN_FRAC:-4}"          # first 1/N trains, remainder is measured
BLOCKS_KIB="${BLOCKS_KIB:-16384 1024 64}"
LEVELS="${LEVELS:-3 19}"

mkdir -p "$WORK" "$(dirname "$OUT")"
trap 'rm -rf "$WORK"' EXIT

echo "file,block_kib,level,trainer,dict_target_kib,dict_bytes,measured_bytes,blocks,\
comp_bytes,ratio_excl_dict,amortised_ratio,break_even_bytes,bits_per_byte,\
ctime_s,dtime_s,cspeed_mbs,dspeed_mbs,speed_valid,roundtrip" > "$OUT"

# train <trainer> <target-kib> <out>  -> 0 on success
train_dict() {
  local trainer="$1" kib="$2" out="$3"
  local flag="--train-fastcover"
  [[ "$trainer" == "cover" ]] && flag="--train-cover"
  zstd "$flag" "$WORK/samples"/* --maxdict="$(( kib * 1024 ))" -o "$out" -q \
       2>"$WORK/train.log"
}

BASE_RATIO=""      # ratio with no dictionary for the current (block, level)

# measure <file> <block_kib> <level> <trainer> <target_kib> <dict-path|"">
measure() {
  local fname="$1" bkib="$2" level="$3" trainer="$4" tkib="$5" dict="$6"
  local mn dbytes=0 dflag=()
  mn=$(stat -c%s "$WORK/measure.bin")
  if [[ -n "$dict" ]]; then dflag=(-D "$dict"); dbytes=$(stat -c%s "$dict"); fi

  local s e ct dt cn nblocks
  nblocks=$(ls "$WORK/blocks_$bkib" | wc -l)
  s=$(NOW)
  for b in "$WORK/blocks_$bkib"/b*; do
    $PIN zstd -q -f -"$level" -T1 "${dflag[@]}" -o "$b.zst" "$b" 2>/dev/null
  done
  e=$(NOW); ct=$(awk -v s="$s" -v e="$e" 'BEGIN{printf "%.6f",(e-s)/1e9}')
  cn=$(cat "$WORK/blocks_$bkib"/*.zst | wc -c)

  s=$(NOW)
  for b in "$WORK/blocks_$bkib"/*.zst; do
    $PIN zstd -q -f -d "${dflag[@]}" -o "${b%.zst}.out" "$b" 2>/dev/null
  done
  e=$(NOW); dt=$(awk -v s="$s" -v e="$e" 'BEGIN{printf "%.6f",(e-s)/1e9}')

  local rt="FAIL"
  [[ "$(cat "$WORK/blocks_$bkib"/*.out | sha256sum | cut -d' ' -f1)" == \
     "$(sha256sum < "$WORK/measure.bin" | cut -d' ' -f1)" ]] && rt="OK"

  # Small blocks mean one process launch per block, so the throughput columns
  # there measure fork/exec, not the codec. Say so in the row instead of letting
  # a reader mistake it for a codec result.
  local svalid="yes"; (( bkib < 1024 )) && svalid="spawn-dominated"

  local ratio_here beq=""
  ratio_here=$(awk -v a="$mn" -v b="$cn" 'BEGIN{printf "%.6f",a/b}')
  if [[ -z "$dict" ]]; then
    BASE_RATIO="$ratio_here"
  elif [[ -n "$BASE_RATIO" ]]; then
    beq=$(awk -v r0="$BASE_RATIO" -v r1="$ratio_here" -v d="$dbytes" \
          'BEGIN{ g = 1/r0 - 1/r1; if (g <= 0) print "never"; else printf "%d", d/g }')
  fi

  printf '%s,%d,%d,%s,%d,%d,%d,%d,%d,%.4f,%.4f,%s,%.4f,%s,%s,%s,%s,%s,%s\n' \
    "$fname" "$bkib" "$level" "${trainer:-none}" "$tkib" "$dbytes" "$mn" \
    "$nblocks" "$cn" \
    "$(awk -v a="$mn" -v b="$cn" 'BEGIN{printf "%.4f",a/b}')" \
    "$(awk -v a="$mn" -v b="$cn" -v d="$dbytes" 'BEGIN{printf "%.4f",a/(b+d)}')" \
    "${beq:-}" \
    "$(awk -v a="$mn" -v b="$cn" 'BEGIN{printf "%.4f",8*b/a}')" \
    "$ct" "$dt" "$(mbps "$mn" "$ct")" "$(mbps "$mn" "$dt")" "$svalid" "$rt" >> "$OUT"
  printf '  %5sKiB L%-3s %-10s %7s B dict  ratio %6.3f  break-even %12s B  %s\n' \
    "$bkib" "$level" "${trainer:-none}" "$dbytes" "$ratio_here" "${beq:--}" "$rt"
  rm -f "$WORK/blocks_$bkib"/*.zst "$WORK/blocks_$bkib"/*.out
}

for fname in "$@"; do
  src="$CORPUS/$fname"
  [[ -f "$src" ]] || { echo "skip missing $fname"; continue; }
  n=$(stat -c%s "$src"); train_bytes=$(( n / TRAIN_FRAC ))
  head -c "$train_bytes" "$src" > "$WORK/train.bin"
  tail -c $(( n - train_bytes )) "$src" > "$WORK/measure.bin"

  # training samples: many small pieces, not one lump, and capped so that the
  # trainer stays a minute-scale step rather than an hour-scale one
  rm -rf "$WORK/samples"; mkdir -p "$WORK/samples"
  split -b 16384 -d -a 5 "$WORK/train.bin" "$WORK/samples/s"
  ls "$WORK/samples" | tail -n +2001 | while read -r f; do rm -f "$WORK/samples/$f"; done

  echo "== $fname  measured $(stat -c%s "$WORK/measure.bin") bytes, \
trained on $(ls "$WORK/samples" | wc -l) x 16 KiB samples"

  for bkib in $BLOCKS_KIB; do
    rm -rf "$WORK/blocks_$bkib"; mkdir -p "$WORK/blocks_$bkib"
    split -b "$(( bkib * 1024 ))" -d -a 5 "$WORK/measure.bin" "$WORK/blocks_$bkib/b"
    for level in $LEVELS; do
      measure "$fname" "$bkib" "$level" "" 0 ""            # no dictionary
      for tkib in 16 110; do
        d="$WORK/d_fast_${tkib}.bin"
        [[ -s "$d" ]] || train_dict fastcover "$tkib" "$d" || { echo "  train failed (fastcover ${tkib}K)"; continue; }
        measure "$fname" "$bkib" "$level" "fastcover" "$tkib" "$d"
      done
      # one cover-trained dictionary at the usual 110 KiB, to show whether the
      # slower trainer is worth it
      d="$WORK/d_cover_110.bin"
      [[ -s "$d" ]] || train_dict cover 110 "$d" || { echo "  train failed (cover 110K)"; d=""; }
      [[ -n "$d" ]] && measure "$fname" "$bkib" "$level" "cover" 110 "$d"
    done
  done
  rm -f "$WORK"/d_*.bin
done
echo "wrote $OUT ($(( $(wc -l < "$OUT") - 1 )) rows)"
