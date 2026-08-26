#!/usr/bin/env bash
# Aggregate decode throughput when independent blocks are decoded concurrently.
#
# Why this exists: lzbench's -T thread pool only engages for codecs whose
# descriptor carries BENCH_POOL_MT (lzbench.cpp: "No support for lzbench's
# external thread pool"), which is a handful of them, and in practice it moved
# only compression. Its decode figures were flat from one thread to two -- for
# memcpy as well -- which says nothing about parallel decode and would be a false
# conclusion if reported as though it did.
#
# So this measures the thing directly, the way it would actually be built: the
# stream is cut into independently-decodable blocks, and N of them are decoded at
# once. That is the arrangement the brief's parallel-decode requirement implies,
# and the figure it produces is whole-machine throughput rather than per-core.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/bench/lib.sh"
CORPUS="${CORPUS:-$ROOT/data/corpus}"
OUT="${OUT:-$ROOT/results/parallel_decode.csv}"
BLOCK_KIB="${BLOCK_KIB:-16384}"
LEVELS="${LEVELS:-1 9 19}"
THREADS="${THREADS:-1 2 4}"
REPS="${REPS:-3}"

mkdir -p "$WORK" "$(dirname "$OUT")"
trap 'rm -rf "$WORK"' EXIT
echo "file,bytes,block_kib,level,blocks,threads,dtime_s,aggregate_mbs,\
speedup_vs_1,roundtrip" > "$OUT"

for fname in "$@"; do
  src="$CORPUS/$fname"
  [[ -f "$src" ]] || { echo "skip missing $fname"; continue; }
  n=$(stat -c%s "$src")
  rm -rf "$WORK/b"; mkdir -p "$WORK/b"
  split -b "$(( BLOCK_KIB * 1024 ))" -d -a 4 "$src" "$WORK/b/p"
  nblocks=$(ls "$WORK/b" | wc -l)
  echo "== $fname  $n bytes in $nblocks x ${BLOCK_KIB}KiB blocks"

  for level in $LEVELS; do
    for f in "$WORK/b"/p*; do zstd -q -f -"$level" -T1 -o "$f.zst" "$f"; done
    base=""
    for T in $THREADS; do
      local_best=""
      for ((i=0; i<REPS; i++)); do
        rm -f "$WORK/b"/*.out
        s=$(NOW)
        # one process per block, N at a time -- the fork cost is negligible
        # against a 16 MiB decode and is what a real implementation pays too
        printf '%s\n' "$WORK/b"/*.zst \
          | xargs -P "$T" -I{} zstd -q -f -d -o "{}.out" "{}" 2>/dev/null
        e=$(NOW)
        t=$(awk -v s="$s" -v e="$e" 'BEGIN{printf "%.9f",(e-s)/1e9}')
        local_best=$(awk -v a="${local_best:-999}" -v b="$t" 'BEGIN{print (b<a)?b:a}')
      done
      rt="FAIL"
      [[ "$(cat "$WORK/b"/*.zst.out | sha256sum | cut -d' ' -f1)" == \
         "$(sha256sum < "$src" | cut -d' ' -f1)" ]] && rt="OK"
      mbs=$(mbps "$n" "$local_best")
      [[ -z "$base" ]] && base="$mbs"
      printf '%s,%d,%d,%d,%d,%d,%s,%s,%s,%s\n' "$fname" "$n" "$BLOCK_KIB" \
        "$level" "$nblocks" "$T" "$local_best" "$mbs" \
        "$(awk -v a="$base" -v b="$mbs" 'BEGIN{printf "%.2f", b/a}')" "$rt" >> "$OUT"
      printf '  L%-3s %d thread%s  %8s MB/s aggregate  (%sx)  %s\n' \
        "$level" "$T" "$([[ $T -gt 1 ]] && echo s || echo ' ')" "$mbs" \
        "$(awk -v a="$base" -v b="$mbs" 'BEGIN{printf "%.2f", b/a}')" "$rt"
    done
    rm -f "$WORK/b"/*.zst "$WORK/b"/*.out
  done
done
echo "wrote $OUT ($(( $(wc -l < "$OUT") - 1 )) rows)"
