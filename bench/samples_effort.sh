#!/usr/bin/env bash
# The effort tier on the 10 MiB samples, so the ceiling comparison is fair.
#
# The ceiling references decode at a fraction of a MB/s and can only be run on
# small samples. The frontier they were being compared against came from the
# block-mode sweep, which carries neither --long nor the clamped level-22
# variants -- so the fast side of that comparison was understated, and the gap to
# the ceiling looked larger than it is. This closes it: the same effort set, the
# same samples.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
CORPUS=data/samples TIER=effort OUT=results/lzbench_samples_effort.csv \
  bash bench/bench_lzbench.sh
