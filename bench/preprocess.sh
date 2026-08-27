#!/usr/bin/env bash
# Phase 3: does a domain pre-filter still pay once the decoder has to undo it?
#
# NOTE ON WHAT THIS MEASURES, AND WHAT IT DOES NOT.
#
# Everything here runs as a shell pipeline, so every stage reads its input and
# writes its output. A decoder applying an inverse filter does neither -- it works
# on a buffer it already holds -- so these figures charge the filter for I/O the
# real thing never performs, and the same filter and codec measured in memory by
# bench/prefilter_fast.sh come out several times faster.
#
# That does not make these numbers wrong; it makes them a different question. They
# are what a naive shell implementation actually delivers, and the gap between the
# two is worth knowing before someone builds the pipeline that way. For the
# question of what a codec and filter *can* do, read prefilter_fast.csv instead.
#
# The headline column is `e2e_dspeed_mbs` = original_bytes / (decompress + inverse).
# A filter that lifts the ratio but drags the end-to-end decode below the target
# has not helped; only this combined figure can show that, so it is the one the
# report ranks on. Compression-side cost is recorded but not weighted -- the whole
# premise of the study is that encoder time is cheap and decoder time is not.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/bench/lib.sh"
CORPUS="${CORPUS:-$ROOT/data/corpus}"
OUT="${OUT:-$ROOT/results/preprocess.csv}"
F="$ROOT/bench/filters"
PIN="${PIN:-taskset -c 0}"
REPS="${REPS:-5}"

mkdir -p "$WORK" "$(dirname "$OUT")"
trap 'rm -rf "$WORK"' EXIT

echo "file,file_bytes,filter,filter_inv,codec_label,codec_cmd,filtered_bytes,comp_bytes,\
ratio,bits_per_byte,fwd_s,ctime_s,dtime_s,inv_s,cspeed_mbs,dspeed_raw_mbs,\
e2e_dspeed_mbs,inv_speed_mbs,roundtrip" > "$OUT"

# codec label -> "compress args :: decompress args" (all within a 16 MiB decoder window)
declare -A CODEC=(
  [lz4-12]="lz4 -12 -c :: lz4 -dc"
  [zstd-1]="zstd -1 -T1 -c :: zstd -dc"
  [zstd-9]="zstd -9 -T1 -c :: zstd -dc"
  [zstd-19]="zstd -19 -T1 -c :: zstd -dc"
  [zstd-19-w24]="zstd -19 -T1 --zstd=wlog=24 -c :: zstd -dc"
  [zstd-22-w24]="zstd --ultra -22 -T1 --zstd=wlog=24 -c :: zstd -dc"
  [brotli-11-w24]="brotli -q 11 -w 24 -c :: brotli -dc"
  [xz-9e-d16m]="xz -T1 -c --lzma2=preset=9e,dict=16MiB :: xz -dc -T1"
)

# timed <reps> <shell pipeline string> -> median seconds
timed() {
  local reps="$1" cmd="$2"; local -a t=(); local i s e
  for ((i=0;i<reps;i++)); do
    s=$(NOW); eval "$cmd" >/dev/null 2>&1; e=$(NOW)
    t+=( "$(awk -v s="$s" -v e="$e" 'BEGIN{printf "%.9f",(e-s)/1e9}')" )
  done
  median "${t[@]}"
}

# run <file> <filter-fwd|-> <filter-inv|-> <codec-label>
run() {
  local fname="$1" fwd="$2" inv="$3" clabel="$4"
  local src="$CORPUS/$fname"
  [[ -f "$src" ]] || { echo "skip missing $fname"; return; }
  local spec="${CODEC[$clabel]}" cargs dargs
  cargs="${spec%% :: *}"; dargs="${spec##* :: }"
  # The filter arguments reach `timed` through eval, and a CSV separator such as
  # ';' would otherwise be read as a command separator. Requote each word.
  local fwdq="" invq=""
  [[ "$fwd" != "-" ]] && fwdq=$(printf '%q ' $fwd)
  [[ "$inv" != "-" ]] && invq=$(printf '%q ' $inv)
  local n; n=$(stat -c%s "$src")
  local pre="$WORK/pre.bin" cz="$WORK/c.bin" dz="$WORK/d.bin" post="$WORK/post.bin"

  # forward filter
  local fwd_s=0
  if [[ "$fwd" == "-" ]]; then cp "$src" "$pre"
  else
    fwd_s=$(timed "$REPS" "$PIN $F $fwdq < '$src' > '$pre'")
  fi
  local fn; fn=$(stat -c%s "$pre")

  local ct; ct=$(timed 1 "$PIN $cargs < '$pre' > '$cz'")
  [[ -s "$cz" ]] || { echo "  FAIL compress $fname $fwd $clabel"; return; }
  local cn; cn=$(stat -c%s "$cz")

  local dt; dt=$(timed "$REPS" "$PIN $dargs < '$cz' > '$dz'")

  # inverse filter
  local inv_s=0
  if [[ "$inv" == "-" ]]; then cp "$dz" "$post"
  else inv_s=$(timed "$REPS" "$PIN $F $invq < '$dz' > '$post'"); fi

  local rt="FAIL"
  [[ "$(sha256sum < "$src" | cut -d' ' -f1)" == "$(sha256sum < "$post" | cut -d' ' -f1)" ]] && rt="OK"

  local e2e; e2e=$(awk -v d="$dt" -v i="$inv_s" 'BEGIN{printf "%.9f", d+i}')
  printf '%s,%d,%s,%s,%s,"%s",%d,%d,%.4f,%.4f,%.6f,%.6f,%.6f,%.6f,%s,%s,%s,%s,%s\n' \
    "$fname" "$n" "$fwd" "$inv" "$clabel" "$cargs" "$fn" "$cn" \
    "$(awk -v a="$n" -v b="$cn" 'BEGIN{printf "%.4f",a/b}')" \
    "$(awk -v a="$n" -v b="$cn" 'BEGIN{printf "%.4f",8*b/a}')" \
    "$fwd_s" "$ct" "$dt" "$inv_s" \
    "$(mbps "$n" "$ct")" "$(mbps "$n" "$dt")" "$(mbps "$n" "$e2e")" \
    "$( [[ "$inv" == "-" ]] && echo "" || mbps "$n" "$inv_s")" "$rt" >> "$OUT"

  printf '  %-20s %-14s %-14s ratio %6.3f  d_raw %7s  d_e2e %7s MB/s  %s\n' \
    "$fname" "${fwd// /}" "$clabel" \
    "$(awk -v a="$n" -v b="$cn" 'BEGIN{printf "%.3f",a/b}')" \
    "$(mbps "$n" "$dt")" "$(mbps "$n" "$e2e")" "$rt"
  rm -f "$pre" "$cz" "$dz" "$post"
}

# --- experiment matrix ------------------------------------------------------
# Each block pairs a data type with the transforms that plausibly suit it, and
# always includes the unfiltered baseline so the delta is visible.
CODECS_MAIN="${CODECS_MAIN:-zstd-1 zstd-9 zstd-19-w24 zstd-22-w24 brotli-11-w24 xz-9e-d16m}"

echo "== numeric CSV: column-major rewrite (power.csv, 9 ';'-separated fields)"
for c in $CODECS_MAIN; do
  run power.csv "-" "-" "$c"
  run power.csv "csvsplit 9 ;" "csvjoin ;" "$c"
done

echo "== star catalogue, 4-byte binary records (silesia-sao)"
for c in $CODECS_MAIN; do
  run silesia-sao "-" "-" "$c"
  run silesia-sao "shuffle 4" "unshuffle 4" "$c"
  run silesia-sao "delta 4" "undelta 4" "$c"
done

echo "== 16-bit medical image (silesia-x-ray)"
for c in $CODECS_MAIN; do
  run silesia-x-ray "-" "-" "$c"
  run silesia-x-ray "shuffle 2" "unshuffle 2" "$c"
  run silesia-x-ray "delta 2" "undelta 2" "$c"
done

echo "== NDJSON event log (gharchive.ndjson) -- no structural filter, baseline only"
for c in $CODECS_MAIN; do
  run gharchive.ndjson "-" "-" "$c"
done

echo "wrote $OUT ($(( $(wc -l < "$OUT") - 1 )) rows)"
