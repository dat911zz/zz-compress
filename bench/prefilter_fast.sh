#!/usr/bin/env bash
# Phase 3b: pre-filters paired with the codecs that actually clear 1 GB/s.
#
# bench/preprocess.sh pairs filters with CLI codecs, all of which decode well
# below the target. The interesting question is the other one: does a filter lift
# the ratio of a *fast* codec enough to matter, and does the inverse still leave
# the pair above 1 GB/s? Those codecs (lzsse, zxc, misa77, lizard) ship only
# inside lzbench, so the filter is applied to the file first and lzbench is run
# on the result.
#
# Two things this has to get right:
#   * ratio is computed against the ORIGINAL size, not the filtered size;
#   * decode throughput is the pair's -- the codec and the inverse run back to
#     back, so the combined rate is the harmonic combination of the two, with the
#     inverse measured separately at C speed.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/bench/lib.sh"
export LD_LIBRARY_PATH="$ROOT/third_party/lzbench/misc/density/src/target/release:${LD_LIBRARY_PATH:-}"
LZB="$ROOT/third_party/lzbench/lzbench"
F="$ROOT/bench/filters"
CORPUS="${CORPUS:-$ROOT/data/corpus}"
FILT="$ROOT/data/filtered"
OUT="${OUT:-$ROOT/results/prefilter_fast.csv}"
PIN="${PIN:-taskset -c 0}"
REPS="${REPS:-7}"
SET="${SET:-memcpy/lz4/lz4hc,9/lzsse4,16/lzsse8,16/zxc,1,5,7/misa77,1,3/lizard,12,22/zstd,1,3,9/libdeflate,6}"

mkdir -p "$WORK" "$FILT" "$(dirname "$OUT")"

# In-memory throughput of the inverse filter, in MB/s.
#
# Timing the stream mode instead would include two syscall-driven copies; a bare
# `cat` on this machine tops out around 1.1 GB/s, so a pipe-timed filter can
# never appear to clear a 1 GB/s target no matter how fast the transform is.
# `filters bench` runs the transform over a buffer it already holds, which is
# what a decoder does, and matches how lzbench times the codec it is paired with.
inverse_mbs() {
  local args="$1" file="$2" reps="$3"
  local op rest
  read -r op rest <<< "$args"
  $PIN "$F" bench "$op" "$file" $rest "$reps" 2>/dev/null | cut -d, -f5
}

# file | forward filter | inverse filter   ("-" = no filter, the baseline)
CASES=(
  "power.csv|-|-"
  "power.csv|csvsplit 9 ;|csvjoin ;"
  "silesia-sao|-|-"
  "silesia-sao|shuffle 4|unshuffle 4"
  "silesia-sao|delta 4|undelta 4"
  "silesia-x-ray|-|-"
  "silesia-x-ray|shuffle 2|unshuffle 2"
  "silesia-x-ray|delta 2|undelta 2"
  "gharchive.ndjson|-|-"
)

echo "file,orig_bytes,filter,codec,comp_bytes,ratio_vs_original,bits_per_byte,\
cspeed_mbs,codec_dspeed_mbs,inv_speed_mbs,e2e_dspeed_mbs,meets_1gbs" > "$OUT"

for spec in "${CASES[@]}"; do
  IFS='|' read -r fname fwd inv <<< "$spec"
  src="$CORPUS/$fname"
  [[ -f "$src" ]] || { echo "skip missing $fname"; continue; }
  orig=$(stat -c%s "$src")

  if [[ "$fwd" == "-" ]]; then
    target="$src"; inv_speed=""; ftag="none"
  else
    ftag="$fwd"
    tag=$(tr -cd 'a-z0-9' <<< "$fwd")
    target="$FILT/${fname}.${tag}"
    [[ -s "$target" ]] || eval "$F $(printf '%q ' $fwd) < '$src' > '$target'"
    # never build a ratio on a transform that is not exact
    if ! cmp -s <(eval "$F $(printf '%q ' $inv) < '$target'") "$src"; then
      echo "  ROUNDTRIP FAIL: $fname '$fwd' -> '$inv'"; continue
    fi
    inv_speed=$(inverse_mbs "$inv" "$target" "$REPS")
  fi

  echo "== $fname  filter='${ftag}'  inverse=${inv_speed:-n/a} MB/s"
  $PIN stdbuf -oL "$LZB" -o4 -t0,2 -i1,5 -p3 -e"$SET" "$target" 2>/dev/null \
  | awk -F, -v f="$fname" -v orig="$orig" -v filt="$ftag" -v invs="${inv_speed:-}" '
      NR==1 || $1=="memcpy" { next }
      {
        comp=$5+0; cs=$2+0; ds=$3+0;
        if (comp<=0 || ds<=0) next;
        e2e = (invs=="" ? ds : 1/(1/ds + 1/invs));
        printf "%s,%d,\"%s\",\"%s\",%d,%.4f,%.4f,%.1f,%.0f,%s,%.0f,%s\n",
               f, orig, filt, $1, comp, orig/comp, 8*comp/orig, cs, ds,
               (invs==""?"":invs), e2e, (e2e>=1000?"yes":"no");
      }' >> "$OUT"
done
echo "wrote $OUT ($(( $(wc -l < "$OUT") - 1 )) rows)"
