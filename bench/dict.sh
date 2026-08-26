#!/usr/bin/env bash
# Phase 3: does a trained dictionary pay for itself in *block* mode?
#
# In whole-stream mode a shared dictionary is nearly pointless -- the match
# finder has the whole prefix anyway. But the brief also asks for parallel
# decoding, which means independently-decodable blocks, and every block after
# the first starts cold. A dictionary is what refills that cold start.
#
# The dictionary is NOT free. It is trained on a disjoint slice of the stream,
# its bytes are counted, and the reported `amortised_ratio` charges the
# dictionary once against the whole stream:
#     amortised_ratio = original / (sum(block sizes) + dictionary size)
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/bench/lib.sh"
CORPUS="${CORPUS:-$ROOT/data/corpus}"
OUT="${OUT:-$ROOT/results/dictionary.csv}"
PIN="${PIN:-taskset -c 0}"
BLOCK_KIB="${BLOCK_KIB:-16384}"     # matches the 16 MiB decoder budget
TRAIN_FRAC="${TRAIN_FRAC:-4}"       # first 1/N of the stream trains; the rest is measured

mkdir -p "$WORK" "$(dirname "$OUT")"
trap 'rm -rf "$WORK"' EXIT

echo "file,block_kib,level,dict_kind,dict_bytes,measured_bytes,blocks,comp_bytes,\
ratio_excl_dict,amortised_ratio,bits_per_byte,ctime_s,dtime_s,cspeed_mbs,dspeed_mbs,\
roundtrip" > "$OUT"

for fname in "$@"; do
  src="$CORPUS/$fname"
  [[ -f "$src" ]] || { echo "skip missing $fname"; continue; }
  n=$(stat -c%s "$src")
  train_bytes=$(( n / TRAIN_FRAC ))
  # split: [0, train) trains the dictionary, [train, n) is what we measure, so
  # the dictionary never sees the bytes it is scored on
  head -c "$train_bytes" "$src" > "$WORK/train.bin"
  tail -c $(( n - train_bytes )) "$src" > "$WORK/measure.bin"
  mn=$(stat -c%s "$WORK/measure.bin")

  # cut the measured part into independent blocks
  rm -rf "$WORK/blocks"; mkdir -p "$WORK/blocks"
  split -b "$(( BLOCK_KIB * 1024 ))" -d -a 4 "$WORK/measure.bin" "$WORK/blocks/b"
  nblocks=$(ls "$WORK/blocks" | wc -l)
  # training samples must be many small pieces, not one big lump
  rm -rf "$WORK/samples"; mkdir -p "$WORK/samples"
  split -b 16384 -d -a 5 "$WORK/train.bin" "$WORK/samples/s"

  echo "== $fname  measured $mn bytes in $nblocks x ${BLOCK_KIB}KiB blocks, \
train $(stat -c%s "$WORK/train.bin") bytes"

  for maxdict in 0 16 110 1024; do
    dict=""
    dkind="none"; dbytes=0
    if (( maxdict > 0 )); then
      dict="$WORK/dict_${maxdict}.bin"
      if ! zstd --train "$WORK/samples"/* --maxdict="$(( maxdict * 1024 ))" \
             -o "$dict" -q 2>"$WORK/train.log"; then
        echo "  dictionary training failed at maxdict=${maxdict}K"; sed -n 1,3p "$WORK/train.log"; continue
      fi
      dkind="cover-${maxdict}K"; dbytes=$(stat -c%s "$dict")
    fi
    for level in 3 12 19; do
      dflag=(); [[ -n "$dict" ]] && dflag=(-D "$dict")
      s=$(NOW)
      for b in "$WORK/blocks"/*; do
        $PIN zstd -q -f -"$level" -T1 "${dflag[@]}" -o "$b.zst" "$b" 2>/dev/null
      done
      e=$(NOW); ct=$(awk -v s="$s" -v e="$e" 'BEGIN{printf "%.6f",(e-s)/1e9}')
      cn=$(cat "$WORK/blocks"/*.zst | wc -c)

      s=$(NOW)
      for b in "$WORK/blocks"/*.zst; do
        $PIN zstd -q -f -d "${dflag[@]}" -o "${b%.zst}.out" "$b" 2>/dev/null
      done
      e=$(NOW); dt=$(awk -v s="$s" -v e="$e" 'BEGIN{printf "%.6f",(e-s)/1e9}')

      rt="FAIL"
      [[ "$(cat "$WORK/blocks"/*.out | sha256sum | cut -d' ' -f1)" == \
         "$(sha256sum < "$WORK/measure.bin" | cut -d' ' -f1)" ]] && rt="OK"

      printf '%s,%d,%d,%s,%d,%d,%d,%d,%.4f,%.4f,%.4f,%s,%s,%s,%s,%s\n' \
        "$fname" "$BLOCK_KIB" "$level" "$dkind" "$dbytes" "$mn" "$nblocks" "$cn" \
        "$(awk -v a="$mn" -v b="$cn" 'BEGIN{printf "%.4f",a/b}')" \
        "$(awk -v a="$mn" -v b="$cn" -v d="$dbytes" 'BEGIN{printf "%.4f",a/(b+d)}')" \
        "$(awk -v a="$mn" -v b="$cn" 'BEGIN{printf "%.4f",8*b/a}')" \
        "$ct" "$dt" "$(mbps "$mn" "$ct")" "$(mbps "$mn" "$dt")" "$rt" >> "$OUT"
      printf '  L%-3s %-12s dict %7s B  ratio %6.3f  amortised %6.3f  %s\n' \
        "$level" "$dkind" "$dbytes" \
        "$(awk -v a="$mn" -v b="$cn" 'BEGIN{printf "%.3f",a/b}')" \
        "$(awk -v a="$mn" -v b="$cn" -v d="$dbytes" 'BEGIN{printf "%.3f",a/(b+d)}')" "$rt"
      rm -f "$WORK/blocks"/*.zst "$WORK/blocks"/*.out
    done
  done
done
echo "wrote $OUT ($(( $(wc -l < "$OUT") - 1 )) rows)"
