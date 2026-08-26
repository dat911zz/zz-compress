#!/usr/bin/env bash
# End-to-end CLI benchmark with mandatory SHA-256 roundtrip verification.
#
# Every file lives on tmpfs, so no number here is disk I/O. Reported speeds are
# whole-process wall clock (fork+exec included) -- that is what a user actually
# experiences from a CLI, and it is stated as such in the report. For codecs
# above ~1 GB/s the process startup is a non-trivial share of the total, which
# is exactly why bench/bench_lzbench.sh measures the same codecs in-memory.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/bench/lib.sh"

CORPUS="${CORPUS:-$ROOT/data/corpus}"
OUT="${OUT:-$ROOT/results/baseline_cli.csv}"
LOGDIR="$ROOT/results/logs"
FILES="${FILES:-}"                 # space separated basenames; empty = all
ONLY="${ONLY:-}"                   # regex over config label
BUDGET_BYTES="${BUDGET_BYTES:-$((16*1024*1024))}"

mkdir -p "$WORK" "$LOGDIR" "$(dirname "$OUT")"
trap 'rm -rf "$WORK"' EXIT

[[ -n "$FILES" ]] || FILES=$(cd "$CORPUS" && ls)

echo "file,file_bytes,label,codec,budget_class,comp_bytes,ratio,bits_per_byte,\
ctime_s,dtime_s,cspeed_mbs,dspeed_mbs,creps,dreps,cpeak_rss_kb,dpeak_rss_kb,\
dec_window_bytes,dec_total_mem_bytes,within_budget,roundtrip,compress_cmd,decompress_cmd" > "$OUT"

# reps_for <seconds> -> how many timed repetitions to spend on this operation
reps_for() { awk -v t="$1" 'BEGIN{ if(t<2) print 5; else if(t<15) print 3; else print 1 }'; }

# run_one <file> <label> <codec> <cargs> <dargs> <budget_class>
run_one() {
  local fname="$1" label="$2" codec="$3" cargs="$4" dargs="$5" bclass="$6"
  local src="$CORPUS/$fname"
  local cz="$WORK/c.bin" dz="$WORK/d.bin"
  local log="$LOGDIR/${fname}.${label}.log"
  local n; n=$(stat -c%s "$src")

  # --- compress (one probe run decides how many timed repetitions we afford)
  local t0 t1 ct creps
  t0=$(NOW); eval "$PIN $codec $cargs < '$src' > '$cz'" 2>"$log"; t1=$(NOW)
  if [[ ! -s "$cz" ]]; then echo "  FAIL compress $label ($fname)"; return 1; fi
  ct=$(awk -v s="$t0" -v e="$t1" 'BEGIN{printf "%.9f",(e-s)/1e9}')
  creps=$(reps_for "$ct")
  if (( creps > 1 )); then
    local -a ts=("$ct") i
    for ((i=1;i<creps;i++)); do
      t0=$(NOW); eval "$PIN $codec $cargs < '$src' > '$cz'" 2>/dev/null; t1=$(NOW)
      ts+=( "$(awk -v s="$t0" -v e="$t1" 'BEGIN{printf "%.9f",(e-s)/1e9}')" )
    done
    ct=$(median "${ts[@]}")
  fi
  local cn; cn=$(stat -c%s "$cz")

  # --- decompress (always 5 timed repetitions; decoding is the cheap side)
  local dt dreps=5
  local -a dts=()
  for ((i=0;i<dreps;i++)); do
    t0=$(NOW); eval "$PIN $codec $dargs < '$cz' > '$dz'" 2>>"$log"; t1=$(NOW)
    dts+=( "$(awk -v s="$t0" -v e="$t1" 'BEGIN{printf "%.9f",(e-s)/1e9}')" )
  done
  dt=$(median "${dts[@]}")

  # --- mandatory roundtrip check
  local rt="FAIL"
  if [[ "$(sha256sum < "$src" | cut -d' ' -f1)" == "$(sha256sum < "$dz" | cut -d' ' -f1)" ]]; then
    rt="OK"
  fi

  # --- peak RSS, measured in separate untimed runs
  local crss drss
  crss=$(/usr/bin/time -f '%M' bash -c "$codec $cargs < '$src' > '$WORK/x.bin'" 2>&1 >/dev/null | tail -1)
  drss=$(/usr/bin/time -f '%M' bash -c "$codec $dargs < '$cz' > '$WORK/x.bin'" 2>&1 >/dev/null | tail -1)
  [[ "$crss" =~ ^[0-9]+$ ]] || crss=""
  [[ "$drss" =~ ^[0-9]+$ ]] || drss=""

  local win totmem
  win=$(dec_window_bytes "$codec" "$cz")
  totmem=$(dec_total_mem_bytes "$codec" "$cz")
  local inb="unknown"
  [[ "$win" =~ ^[0-9]+$ ]] && { (( win <= BUDGET_BYTES )) && inb="yes" || inb="no"; }

  printf '%s,%d,%s,%s,%s,%d,%.4f,%.4f,%.6f,%.6f,%s,%s,%d,%d,%s,%s,%s,%s,%s,%s,"%s","%s"\n' \
    "$fname" "$n" "$label" "$codec" "$bclass" "$cn" \
    "$(awk -v a="$n" -v b="$cn" 'BEGIN{printf "%.4f",a/b}')" \
    "$(awk -v a="$n" -v b="$cn" 'BEGIN{printf "%.4f",8*b/a}')" \
    "$ct" "$dt" "$(mbps "$n" "$ct")" "$(mbps "$n" "$dt")" \
    "$creps" "$dreps" "$crss" "$drss" "${win:-}" "${totmem:-}" "$inb" "$rt" \
    "$codec $cargs" "$codec $dargs" >> "$OUT"

  printf '  %-16s %-14s ratio %6.3f  c %7s MB/s  d %8s MB/s  win %-10s %s\n' \
    "$fname" "$label" "$(awk -v a="$n" -v b="$cn" 'BEGIN{printf "%.3f",a/b}')" \
    "$(mbps "$n" "$ct")" "$(mbps "$n" "$dt")" "${win:-?}" "$rt"
  rm -f "$cz" "$dz" "$WORK/x.bin"
}

for fname in $FILES; do
  [[ -f "$CORPUS/$fname" ]] || { echo "skip missing $fname"; continue; }
  echo "== $fname ($(stat -c%s "$CORPUS/$fname") bytes)"
  while IFS=$'\t' read -r label codec cargs dargs bclass note; do
    [[ "$label" == \#* || -z "$label" ]] && continue
    [[ -n "$ONLY" && ! "$label" =~ $ONLY ]] && continue
    # brotli reports no window in the container; carry the -w we asked for
    BROTLI_WINDOW=""
    if [[ "$codec" == brotli ]]; then
      local_w=$(grep -oP '(?<=-w )\d+' <<<"$cargs" || true)
      [[ -n "${local_w:-}" ]] && BROTLI_WINDOW=$(( (1 << local_w) - 16 ))
    fi
    export BROTLI_WINDOW
    run_one "$fname" "$label" "$codec" "$cargs" "$dargs" "$bclass"
  done < "$ROOT/bench/configs.tsv"
done

echo "wrote $OUT ($(( $(wc -l < "$OUT") - 1 )) rows)"
