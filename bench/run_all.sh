#!/usr/bin/env bash
# Run every remaining measurement, strictly one after another.
#
# Serial is not an oversight: these are timing measurements on a 4-core box, and
# anything running alongside them would contend for memory bandwidth and make the
# >1 GB/s figures meaningless. Each stage writes its own results file, so a stage
# that fails costs only itself.
#
# Stages are ordered by how much each one changes a conclusion, not by the phase
# numbering, and the collector runs at two checkpoints -- so an interrupted run
# still leaves a coherent report rather than nothing.
#
# Where a stage exists to establish a *bound* rather than a recommendation, it
# runs on the 10 MiB samples: the context-mixing and BWT references decode far
# below the target anyway, so measuring them at full scale would buy hours of
# wall clock and change no conclusion. Sample size is recorded in every row.
# NOTE: editing this file while it is running changes nothing. bash holds an open
# descriptor on the inode it started from, so a replace-and-rename leaves the
# running instance on the old content -- which is what makes such an edit safe,
# and equally what makes it ineffective. To change a run in flight, stop it.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
AGG="enwik8 gharchive.ndjson power.csv silesia.tar"
MEMBERS="silesia-dickens silesia-mozilla silesia-sao silesia-x-ray"

stage() { echo; echo "######## $* ######## $(date -u +%H:%M:%S)"; }
checkpoint() {
  python3 bench/collect.py && python3 bench/plot.py && python3 bench/correlate.py \
    && python3 bench/tables.py && python3 bench/recommend.py && python3 bench/verify.py
}

# ---- answers the headline question -----------------------------------------
stage "fast tier at 16 MiB independent blocks -- the budget-clean frontier"
TIER=fastblock BLOCK=16384 OUT=results/lzbench_fastblock_b16384.csv FILES="$AGG" bash bench/bench_lzbench.sh

stage "entropy bounds"
python3 bench/entropy.py --max-order 3 --csv results/entropy.csv \
  $(for f in $AGG $MEMBERS; do echo "data/corpus/$f"; done)

# The ceiling runs on 10 MiB samples, so the frontier it is compared against has
# to be measured on those same samples -- ratio depends on input size, and
# comparing a 100 MiB frontier to a 10 MiB ceiling would overstate the gap.
stage "frontier on the same 10 MiB samples, for a size-matched ceiling comparison"
CORPUS=data/samples TIER=fastblock BLOCK=16384 OUT=results/lzbench_samples_b16384.csv \
  bash bench/bench_lzbench.sh

stage "high-ratio references on 10 MiB samples -- establishes the ceiling"
CORPUS=data/samples TIER=ceiling bash bench/bench_lzbench.sh

stage "zpaq context-mixing ceiling, 10 MiB samples"
CORPUS=data/samples TIER=zpaq bash bench/bench_lzbench.sh

stage "checkpoint 1: collect, figures, tables"
checkpoint

# ---- the asymmetric levers --------------------------------------------------
stage "effort tier: expensive encoders, quick decoders (whole stream)"
TIER=effort FILES="$AGG" bash bench/bench_lzbench.sh

stage "Phase 3b: pre-filters paired with the codecs that clear the target"
bash bench/prefilter_fast.sh

stage "Phase 3: trained dictionaries in block mode"
bash bench/dict.sh $AGG

stage "checkpoint 2: collect, figures, tables"
checkpoint

# ---- shape of the deployment ------------------------------------------------
stage "block-size sweep: what smaller blocks cost in ratio"
for KB in 16384 256; do
  TIER=block BLOCK=$KB OUT=results/lzbench_block_b${KB}.csv FILES="$AGG" bash bench/bench_lzbench.sh
done

stage "multi-thread aggregate throughput at 16 MiB blocks"
for T in 1 2 4; do
  TIER=block BLOCK=16384 THREADS=$T OUT=results/lzbench_mt_T${T}_b16384.csv \
    FILES="$AGG" bash bench/bench_lzbench.sh
done

# ---- verification and caveats ------------------------------------------------
stage "CLI harness: SHA-256 roundtrip, peak RSS, declared decoder window"
FILES="$AGG" bash bench/bench_cli.sh

stage "build-flag check: does -march=native move anything?"
bash bench/march_native.sh || echo "(march=native stage failed; primary results unaffected)"

stage "final: collect, figures, tables"
checkpoint

echo; echo "######## ALL STAGES DONE $(date -u +%H:%M:%S) ########"
