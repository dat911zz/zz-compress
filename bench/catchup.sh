#!/usr/bin/env bash
# Re-run the stages that did not produce usable data the first time.
#
# Two gaps, both from mistakes made while the pipeline was running rather than
# from anything about the codecs:
#
#   * zpaq -- the round-trip splitter was added without -F,, so awk counted
#     whitespace fields on comma-separated rows and the NF guard rejected every
#     one. The stage wrote a header and nothing else.
#   * ceiling on silesia.10m -- the results file was rewritten in place to strip
#     ERROR lines while lzbench still held it open for append. Replacing the
#     inode sent the remaining appends to the unlinked original. Filtering
#     belongs in the collector, not in the results file.
#
# Run this only once the timing-sensitive stages are done: the ceiling codecs
# decode at single-digit MB/s and would otherwise contend with them.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if pgrep -f run_all.sh >/dev/null; then
  echo "run_all.sh is still running -- refusing to contend with it." >&2
  echo "Re-run bench/catchup.sh once it has finished." >&2
  exit 1
fi

echo "######## catch-up: effort tier ########"
# The first attempt ran with the broken awk filter and wrote a header and nothing
# else, for fifty minutes per file. The set is trimmed to the configurations the
# other tiers cannot supply: maximum encoder effort at a pinned decoder window,
# and the stock high levels whose window breaks the budget.
TIER=effort FILES="enwik8 gharchive.ndjson power.csv silesia.tar" \
  bash bench/bench_lzbench.sh

echo "######## catch-up: pre-filters with fast codecs ########"
# The first attempt overlapped an orphaned benchmark process for its opening
# seconds, which would have flattered the filtered variants against a depressed
# baseline.
bash bench/prefilter_fast.sh

echo "######## catch-up: parallel decode of independent blocks ########"
bash bench/parallel_decode.sh enwik8 gharchive.ndjson power.csv silesia.tar

echo "######## catch-up: pre-filters against the CLI codecs ########"
# The first attempt died after its first corpus: the script was rewritten in
# place while bash was executing it, which moves the byte offset its open
# descriptor is reading from and leaves it resuming mid-token.
bash bench/preprocess.sh

echo "######## catch-up: pre-filter throughput on the real corpora ########"
bash bench/filter_speed.sh

echo "######## catch-up: zpaq ceiling on the 10 MiB samples ########"
CORPUS=data/samples TIER=zpaq bash bench/bench_lzbench.sh

echo "######## catch-up: ceiling on silesia.10m ########"
CORPUS=data/samples TIER=ceiling FILES="silesia.10m" \
  OUT=results/lzbench_ceiling_silesia.csv bash bench/bench_lzbench.sh

echo "######## re-collect ########"
python3 bench/collect.py && python3 bench/plot.py && python3 bench/tables.py \
  && python3 bench/recommend.py && python3 bench/verify.py
