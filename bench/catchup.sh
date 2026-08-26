#!/usr/bin/env bash
# Everything the main pipeline did not deliver, in order of what changes a
# conclusion. Each gap and its cause is recorded next to the stage that repairs
# it, because most of them were mistakes in the harness rather than in the codecs.
#
# Run only when nothing else is measuring: these are timing measurements on a
# four-core box.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
AGG="enwik8 gharchive.ndjson power.csv silesia.tar"

# Anchored to the start of the command line on purpose: an unanchored pattern
# also matches any shell whose argv happens to contain this script's text, which
# includes the very wrapper that launched it.
if pgrep -f "^bash bench/(run_all|bench_lzbench|bench_cli|preprocess|dict)\.sh" >/dev/null \
   || pgrep -x lzbench >/dev/null; then
  echo "another measurement is running -- refusing to contend with it." >&2
  exit 1
fi

stage() { echo; echo "######## $* ######## $(date -u +%H:%M:%S)"; }
checkpoint() {
  python3 bench/collect.py && python3 bench/plot.py && python3 bench/tables.py \
    && python3 bench/recommend.py && python3 bench/verify.py
}

stage "effort tier -- the only source for what breaking the 16 MiB budget costs"
# First attempt ran before the awk -F, fix and wrote a header and nothing else.
TIER=effort FILES="$AGG" bash bench/bench_lzbench.sh

stage "parallel decode of independent blocks -- whole-machine throughput"
# lzbench's -T engages only for codecs carrying BENCH_POOL_MT and moved
# compression only, so this measures the arrangement directly.
bash bench/parallel_decode.sh $AGG

stage "pre-filter throughput on the real corpora"
bash bench/filter_speed.sh

stage "pre-filters with the fast codecs"
# First attempt used a cache keyed on a name that did not describe the file, and
# overlapped an orphaned process for its opening seconds.
bash bench/prefilter_fast.sh

stage "checkpoint"
checkpoint

stage "zpaq context-mixing ceiling, 10 MiB samples"
CORPUS=data/samples TIER=zpaq bash bench/bench_lzbench.sh

stage "ceiling on silesia.10m"
# Lost when the results file was rewritten in place while lzbench held it open.
CORPUS=data/samples TIER=ceiling FILES="silesia.10m" \
  OUT=results/lzbench_ceiling_silesia.csv bash bench/bench_lzbench.sh

stage "pre-filters against the CLI codecs, remaining corpora"
# First attempt died after its first corpus: the script was rewritten in place
# while bash was executing it.
bash bench/preprocess.sh

stage "CLI verification on two corpora"
# Verification, not ranking -- lzbench checks every configuration internally, so
# this is the independent SHA-256 confirmation plus peak RSS and declared window.
# Two corpora rather than four: at four minutes per expensive configuration the
# full grid was three hours for evidence that does not change with the corpus.
FILES="gharchive.ndjson power.csv" bash bench/bench_cli.sh

stage "build-flag check: does -march=native move anything?"
bash bench/march_native.sh || echo "(march=native stage failed; primary results unaffected)"

stage "final"
checkpoint
echo; echo "######## CATCH-UP DONE $(date -u +%H:%M:%S) ########"
