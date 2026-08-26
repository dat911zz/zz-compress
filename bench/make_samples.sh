#!/usr/bin/env bash
# 10 MiB samples for the context-mixing ceiling runs, which are far too slow to
# run on the full streams (zpaq -m5 decodes at roughly the speed it encodes).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$ROOT/data/samples"
for f in enwik8 gharchive.ndjson power.csv silesia.tar; do
  head -c $((10*1024*1024)) "$ROOT/data/corpus/$f" > "$ROOT/data/samples/${f%.*}.10m"
done
ls -l "$ROOT/data/samples"
