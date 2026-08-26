#!/usr/bin/env bash
# Run every remaining measurement, strictly one after another.
#
# Serial is not an oversight: these are timing measurements on a 4-core box, and
# anything running alongside them would contend for memory bandwidth and make the
# >1 GB/s numbers meaningless. Each stage writes its own results file, so a stage
# that fails costs only itself.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
AGG="enwik8 gharchive.ndjson power.csv silesia.tar"
MEMBERS="silesia-dickens silesia-mozilla silesia-nci silesia-osdb silesia-sao silesia-webster silesia-x-ray silesia-xml"

stage() { echo; echo "######## $* ######## $(date -u +%H:%M:%S)"; }

stage "fast tier, 16 MiB independent blocks (enforces the decoder budget)"
TIER=fast BLOCK=16384 OUT=results/lzbench_fast_b16384.csv FILES="$AGG" bash bench/bench_lzbench.sh

stage "effort tier: expensive encoders, quick decoders"
TIER=effort FILES="$AGG" bash bench/bench_lzbench.sh

stage "ceiling tier: high-ratio references"
TIER=ceiling FILES="$AGG" bash bench/bench_lzbench.sh

stage "zpaq: context-mixing empirical ceiling, 10 MiB samples"
CORPUS=data/samples TIER=zpaq bash bench/bench_lzbench.sh

stage "fast tier on the individual Silesia members"
TIER=fast FILES="$MEMBERS" OUT=results/lzbench_fast_members.csv bash bench/bench_lzbench.sh

stage "CLI harness: SHA-256 roundtrip, peak RSS, declared decoder window"
FILES="$AGG" bash bench/bench_cli.sh

stage "Phase 3: domain pre-filters, scored on end-to-end decode"
bash bench/preprocess.sh

stage "Phase 3: trained dictionaries in block mode"
bash bench/dict.sh $AGG

stage "entropy bounds"
python3 bench/entropy.py --max-order 3 --csv results/entropy.csv \
  $(for f in $AGG $MEMBERS; do echo "data/corpus/$f"; done)

stage "collect + figures"
python3 bench/collect.py && python3 bench/plot.py

echo; echo "######## ALL STAGES DONE $(date -u +%H:%M:%S) ########"
