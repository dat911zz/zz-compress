#!/usr/bin/env bash
# Resolve, without compressing anything, the decoder window each zstd level
# would choose for a stream of SIZE bytes. Levels are otherwise reported as
# "unknown" and would silently drop out of the within-budget tables.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SIZE="${SIZE:-104857600}"
OUT="${OUT:-$ROOT/results/zstd_windows.csv}"
mkdir -p "$(dirname "$OUT")"
echo "level,window_log,window_bytes,within_16mib,stream_size" > "$OUT"
for L in $(seq 1 19) 20 21 22; do
  U=""; (( L >= 20 )) && U="--ultra"
  wl=$(zstd $U -"$L" --show-default-cparams --stream-size="$SIZE" -c < /dev/null 2>&1 \
        | awk '/windowLog/{print $4; exit}')
  [[ -n "$wl" ]] || { echo "level $L: could not resolve windowLog" >&2; continue; }
  wb=$(( 1 << wl ))
  ok=$(( wb <= 16*1024*1024 )) && :
  printf '%d,%d,%d,%s,%d\n' "$L" "$wl" "$wb" \
    "$( (( wb <= 16*1024*1024 )) && echo yes || echo no )" "$SIZE" >> "$OUT"
done
awk -F, '{printf "%-6s %-11s %-12s %s\n",$1,$2,$3,$4}' "$OUT"
