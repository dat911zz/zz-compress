#!/usr/bin/env bash
# Run every remaining measurement, strictly one after another.
#
# Serial is not an oversight: these are timing measurements on a 4-core box, and
# anything running alongside them would contend for memory bandwidth and make the
# >1 GB/s figures meaningless. Each stage writes its own results file, so a stage
# that fails costs only itself.
#
# Where a stage exists to establish a *bound* rather than a recommendation, it
# runs on the 10 MiB samples: the context-mixing and BWT references decode far
# below the target anyway, so measuring them at full scale would buy hours of
# wall clock and change no conclusion. Sample size is recorded in every row.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
AGG="enwik8 gharchive.ndjson power.csv silesia.tar"
MEMBERS="silesia-dickens silesia-mozilla silesia-nci silesia-osdb silesia-sao silesia-webster silesia-x-ray silesia-xml"

stage() { echo; echo "######## $* ######## $(date -u +%H:%M:%S)"; }

stage "fast tier at 16 MiB independent blocks -- the budget-clean dataset"
TIER=fastblock BLOCK=16384 OUT=results/lzbench_fastblock_b16384.csv FILES="$AGG" bash bench/bench_lzbench.sh

stage "effort tier: expensive encoders, quick decoders (whole stream)"
TIER=effort FILES="$AGG" bash bench/bench_lzbench.sh

stage "block-size sweep: what smaller blocks cost in ratio and buy in parallelism"
for KB in 16384 1024 256; do
  TIER=block BLOCK=$KB OUT=results/lzbench_block_b${KB}.csv FILES="$AGG" bash bench/bench_lzbench.sh
done

stage "multi-thread aggregate throughput at 16 MiB blocks (whole-machine Gbps)"
for T in 1 2 4; do
  TIER=block BLOCK=16384 THREADS=$T OUT=results/lzbench_mt_T${T}_b16384.csv \
    FILES="$AGG" bash bench/bench_lzbench.sh
done

stage "high-ratio references on 10 MiB samples -- establishes the ceiling only"
CORPUS=data/samples TIER=ceiling bash bench/bench_lzbench.sh

stage "zpaq context-mixing ceiling, 10 MiB samples"
CORPUS=data/samples TIER=zpaq bash bench/bench_lzbench.sh

stage "fast tier on the individual Silesia members (per-domain breakdown)"
TIER=fast FILES="$MEMBERS" OUT=results/lzbench_fast_members.csv bash bench/bench_lzbench.sh

stage "CLI harness: SHA-256 roundtrip, peak RSS, declared decoder window"
FILES="$AGG" bash bench/bench_cli.sh

stage "Phase 3: domain pre-filters, scored on end-to-end decode"
bash bench/preprocess.sh

stage "Phase 3b: pre-filters paired with the codecs that clear the target"
bash bench/prefilter_fast.sh

stage "Phase 3: trained dictionaries in block mode"
bash bench/dict.sh $AGG

stage "entropy bounds"
python3 bench/entropy.py --max-order 3 --csv results/entropy.csv \
  $(for f in $AGG $MEMBERS; do echo "data/corpus/$f"; done)

stage "build-flag check: does -march=native move anything?"
bash bench/march_native.sh || echo "(march=native stage failed; primary results unaffected)"

stage "collect + figures + tables"
python3 bench/collect.py && python3 bench/plot.py && python3 bench/tables.py

echo; echo "######## ALL STAGES DONE $(date -u +%H:%M:%S) ########"
