#!/usr/bin/env bash
# Everything the main pipeline did not deliver, in order of what changes a
# conclusion. Each gap and its cause is recorded next to the stage that repairs
# it, because most of them were harness mistakes rather than anything about the
# codecs.
#
# Results are committed after every stage. A container restart during the first
# attempt cost the stage that was in flight; committing per stage bounds that
# loss to one stage instead of the run.
#
# Run only when nothing else is measuring: these are timing measurements on a
# four-core box.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
AGG="enwik8 gharchive.ndjson power.csv silesia.tar"

# Anchored on purpose: an unanchored pattern also matches any shell whose argv
# happens to contain this script's text, including the wrapper that launched it.
if pgrep -f "^bash bench/(run_all|bench_lzbench|bench_cli|preprocess|dict)\.sh" >/dev/null \
   || pgrep -x lzbench >/dev/null; then
  echo "another measurement is running -- refusing to contend with it." >&2
  exit 1
fi

stage() { echo; echo "######## $* ######## $(date -u +%H:%M:%S)"; }
save() {
  git add -A results/ report/ 2>/dev/null
  git -c user.email="datcy20121@gmail.com" -c user.name="dat911zz" \
      commit -q -m "results: $1" 2>/dev/null && echo "  [saved: $1]"
}
checkpoint() {
  python3 bench/collect.py && python3 bench/plot.py && python3 bench/correlate.py \
    && python3 bench/tables.py && python3 bench/recommend.py && python3 bench/verify.py
}

stage "effort tier, remaining corpora"
# enwik8 and gharchive completed before the restart and are committed; the tier
# script truncates its output file, so the rest goes to its own file and the
# collector picks up both.
TIER=effort FILES="power.csv silesia.tar" OUT=results/lzbench_effort_rest.csv \
  bash bench/bench_lzbench.sh
save "effort tier, power.csv and silesia.tar"

stage "parallel decode of independent blocks -- whole-machine throughput"
bash bench/parallel_decode.sh $AGG
save "parallel decode"

stage "pre-filter throughput on the real corpora"
bash bench/filter_speed.sh
save "filter throughput"

stage "pre-filters with the fast codecs"
bash bench/prefilter_fast.sh
save "pre-filters with fast codecs"

stage "checkpoint"
checkpoint
save "regenerate tables and figures"

stage "zpaq context-mixing ceiling, 10 MiB samples"
CORPUS=data/samples TIER=zpaq bash bench/bench_lzbench.sh
save "zpaq ceiling"

stage "ceiling on silesia.10m"
CORPUS=data/samples TIER=ceiling FILES="silesia.10m" \
  OUT=results/lzbench_ceiling_silesia.csv bash bench/bench_lzbench.sh
save "ceiling on silesia.10m"

stage "pre-filters against the CLI codecs, remaining corpora"
bash bench/preprocess.sh
save "CLI pre-filters"

stage "CLI verification on two corpora"
FILES="gharchive.ndjson power.csv" bash bench/bench_cli.sh
save "CLI verification"

stage "build-flag check: does -march=native move anything?"
bash bench/march_native.sh || echo "(march=native stage failed; primary results unaffected)"
save "march=native comparison"

stage "final"
checkpoint
save "final regeneration"
echo; echo "######## CATCH-UP DONE $(date -u +%H:%M:%S) ########"
