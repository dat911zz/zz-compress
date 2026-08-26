#!/usr/bin/env bash
# Does -march=native change the picture on this CPU?
#
# Upstream lzbench builds with -O3 and no -march flag, so the primary results in
# this study are portable-baseline builds. This rebuilds the same tree with
# -march=native and re-runs a narrow set, to say whether the recommendation is
# an artefact of the build. The default binary is restored afterwards.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LZB="$ROOT/third_party/lzbench"
export LD_LIBRARY_PATH="$LZB/misc/density/src/target/release:${LD_LIBRARY_PATH:-}"
SET="memcpy/lz4/lz4hc,9/lizard,12,22/zstd,1,3,9,19/libdeflate,6/brotli22,9"
FILES="${FILES:-enwik8 silesia.tar}"
OUT="$ROOT/results/march_native.csv"

cp "$LZB/lzbench" "$LZB/lzbench.default"
echo "== rebuilding with -march=native"
make -C "$LZB" clean >/dev/null 2>&1
if ! make -C "$LZB" -j"$(nproc)" MOREFLAGS=-march=native >"$ROOT/results/march_native_build.log" 2>&1; then
  echo "build failed; see results/march_native_build.log" >&2
  tail -20 "$ROOT/results/march_native_build.log" >&2
  cp "$LZB/lzbench.default" "$LZB/lzbench"; exit 1
fi
cp "$LZB/lzbench" "$LZB/lzbench.native"

: > "$OUT"; first=1
for build in default native; do
  for f in $FILES; do
    taskset -c 0 stdbuf -oL "$LZB/lzbench.$build" -o4 -t0,2 -i1,5 -p3 \
      -e"$SET" "$ROOT/data/corpus/$f" 2>/dev/null \
      | awk -v first="$first" -v b="$build" \
          'NR==1{ if(first) print "build,"$0; next } {print b","$0}' >> "$OUT"
    first=0
  done
done
cp "$LZB/lzbench.default" "$LZB/lzbench"
echo "wrote $OUT ($(( $(wc -l < "$OUT") - 1 )) rows); default binary restored"
