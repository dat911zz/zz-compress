#!/usr/bin/env bash
# In-memory codec sweep via lzbench. This is the authoritative speed measurement:
# the CLI harness pays fork/exec and page-cache costs that are a large share of
# the total once a codec passes ~1 GB/s, which is exactly the regime we care about.
#
# Tiers:
#   fast    codecs that plausibly clear 1 GB/s decode -- the answer to the brief
#   effort  asymmetric candidates: expensive encoder, still-quick decoder
#   ceiling high-ratio references that define how much is left on the table
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export LD_LIBRARY_PATH="$ROOT/third_party/lzbench/misc/density/src/target/release:${LD_LIBRARY_PATH:-}"
LZB="$ROOT/third_party/lzbench/lzbench"
CORPUS="${CORPUS:-$ROOT/data/corpus}"
TIER="${TIER:-fast}"
OUT="${OUT:-$ROOT/results/lzbench_$TIER.csv}"
PIN="${PIN:-taskset -c 0}"

# --- codec sets -------------------------------------------------------------
# Every window-bounded variant is chosen so the decoder stays within 16 MiB:
#   zstd24* = 16 MiB window, brotli24 = 16 MiB, brotli22 = 4 MiB, lz4 = 64 KiB.
FAST="memcpy/lz4/lz4fast,3,9,17/lz4hc,1,4,9\
/lzo1x,1,999/snappy/lzsse4,16/lzsse8,1,16/lzvn/lzfse\
/density,1,2,3/misa77,-1,1,2,3,4/lzav,1,2/aceapex,1,2/quicklz,1,3/fastlz,1,2\
/memlz/gipfeli/yappy,1,12/tamp,10,15\
/lizard,10,12,15,19,20,22,29,30,32,39,40,42\
/zstd_fast,-5,-3,-1/zstd,1,2,3,5,7,9,12,15\
/zxc,1,3,5,7/libdeflate,1,6,12/zlib-ng,1,6,9/zlib,6"

# lizard,49 and lzsse8,17 are the extreme effort levels of families whose next
# level down is already measured in the fast tier, and misa77,4 / zxc,7 are
# already in the block-mode run. They dominated the wall clock and would have
# changed no conclusion, so this set is the configurations that answer something
# the other tiers cannot: maximum encoder effort at a pinned decoder window, and
# the stock high levels whose window breaks the budget (which is what makes the
# cost of that budget measurable at all).
EFFORT="memcpy/lz4hc,12/zstd,17,19,22/zstd24,16,19,22/zstd24LDM,19,22\
/zstd22,19,22/brotli22,9,11/brotli24,9,11/openzl_serial/openzl_zstd,19"

CEILING="memcpy/xz,6,9/lzma,9/csc,1,5/lzham24,0,4/bzip2,9/bzip3,1,4\
/bsc0/bsc5/kanzi,1,3,5,7,9/ppmd8,4,9/fastlzma2,10/lzlib,9/brotli24,11/zstd24,22"

ZPAQ="memcpy/zpaq,1,3,5"

# The block-mode run exists to put every codec on a footing where its decoder
# window is bounded by construction, so codecs whose window could not be
# established from source can legitimately enter the frontier. It does not need
# the full breadth of the whole-stream tier, which already showed which families
# are nowhere near the frontier on any corpus -- so this is the plausible
# frontier set plus a few controls, and it costs a third of the time.
FASTBLOCK="memcpy/lz4/lz4fast,3,9/lz4hc,1,4,9,12/lzo1x,1/snappy\
/lzsse4,16/lzsse8,1,16/lzfse/density,2/misa77,-1,1,2,3,4/lzav,1,2/aceapex,1,2\
/lizard,10,12,15,19,20,22,30,32,40,42/zstd_fast,-3,-1/zstd,1,2,3,5,7,9,12,15,19\
/zxc,1,3,5,7/libdeflate,1,6,12/zlib-ng,6"

BLOCKSWEEP="memcpy/lz4/lz4hc,9/lizard,12/lizard,22/zstd,1,3,9,15,19/brotli22,9,11/libdeflate,6"

case "$TIER" in
  fast)    SET="$FAST";    ITER="-t0,3 -i1,5 -p3" ;;
  fastblock) SET="$FASTBLOCK"; ITER="-t0,2 -i1,5 -p3" ;;
  effort)  SET="$EFFORT";  ITER="-t0,2 -i1,5 -p3" ;;
  ceiling) SET="$CEILING"; ITER="-t0,2 -i1,3 -p3" ;;
  zpaq)    SET="$ZPAQ";    ITER="-t0,0 -i1,1 -p1" ;;
  block)   SET="$BLOCKSWEEP"; ITER="-t0,1 -i1,5 -p3" ;;
  *) echo "unknown TIER=$TIER" >&2; exit 2 ;;
esac

# BLOCK (in KiB) splits the input into independently-coded blocks. Setting it to
# 16384 is how the 16 MiB decoder budget is enforced uniformly across codecs that
# expose no window knob: no match can reach further back than one block, and each
# block decodes on its own -- which is also what the "many parallel threads"
# requirement needs. BLOCK=0 (whole file) is kept as the reference case.
BLOCK="${BLOCK:-0}"
BLKARG=""
[[ "$BLOCK" != "0" ]] && BLKARG="-b$BLOCK"

# THREADS drives lzbench's block-level thread pool. Only meaningful with BLOCK
# set, since it is the independent blocks that get handed to separate threads --
# which is exactly the parallel-decode arrangement the brief asks about.
THREADS="${THREADS:-1}"
THRARG=""
[[ "$THREADS" != "1" ]] && THRARG="-T$THREADS"
# a single pinned core would serialise the pool, so widen the affinity for MT runs
[[ "$THREADS" != "1" && "$PIN" == taskset* ]] && PIN="taskset -c 0-$((THREADS-1))"

FILES="${FILES:-$(cd "$CORPUS" && ls)}"
mkdir -p "$(dirname "$OUT")"
: > "$OUT"
first=1
for f in $FILES; do
  [[ -f "$CORPUS/$f" ]] || { echo "skip missing $f" >&2; continue; }
  echo "== [$TIER] $f ($(stat -c%s "$CORPUS/$f") bytes)" >&2
  # lzbench verifies the roundtrip itself and prints ERROR on any mismatch
  # lzbench reports round-trip failures on stdout, mixed in with the CSV rows.
  # They are split out here rather than filtered away: a codec that fails must be
  # excluded from every table AND recorded, not silently dropped.
  $PIN stdbuf -oL "$LZB" -o4 $ITER $BLKARG $THRARG -e"$SET" "$CORPUS/$f" 2>>"${OUT%.csv}.log" \
    | awk -F, -v first="$first" -v fail="$ROOT/results/roundtrip_failures.txt" \
          -v src="$f" -v tier="$TIER" '
        /^ERROR/ { print tier"\t"src"\t"$0 >> fail; next }
        NR==1    { if (first) print; next }
        NF >= 7  { print }
      ' >> "$OUT"
  first=0
done
n_rows=$(( $(wc -l < "$OUT") - 1 ))
echo "wrote $OUT ($n_rows rows)" >&2
if (( n_rows <= 0 )); then
  # A stage that measures nothing must not read like a stage that succeeded:
  # a silent empty file passes straight through the collector and simply omits
  # the codecs it was supposed to establish.
  echo "######## WARNING: tier '$TIER' produced NO ROWS -- $OUT is empty ########" >&2
fi
grep -i error "${OUT%.csv}.log" 2>/dev/null | head -5
