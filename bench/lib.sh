# Shared measurement helpers. Sourced by bench/*.sh.
# All work happens on tmpfs so that nothing in the numbers is disk I/O.

# Per-process by default. Several scripts source this and install
# `trap rm -rf "$WORK" EXIT`; with a shared directory, two of them running at once
# would delete each other's working files, and the first to exit would take the
# other's data with it.
WORK="${WORK:-/dev/shm/zzbench.$$}"
PIN="${PIN:-}"          # e.g. "taskset -c 0"
NOW() { date +%s%N; }

# median <values...>  -> median as a float
median() { printf '%s\n' "$@" | sort -g | awk '{a[NR]=$1} END{ if(NR%2) print a[(NR+1)/2]; else printf "%.9f\n",(a[NR/2]+a[NR/2+1])/2 }'; }

# time_cmd <reps> <cmd...>  -> median wall seconds on stdout
time_cmd() {
  local reps="$1"; shift
  local -a t=()
  local i s e
  for ((i=0; i<reps; i++)); do
    s=$(NOW); "$@" >/dev/null 2>&1; e=$(NOW)
    t+=( "$(awk -v s="$s" -v e="$e" 'BEGIN{printf "%.9f",(e-s)/1e9}')" )
  done
  median "${t[@]}"
}

# peak_rss <cmd...> -> maximum resident set size in KiB
peak_rss() {
  local out
  out=$(/usr/bin/time -f '%M' "$@" 2>&1 >/dev/null | tail -1)
  [[ "$out" =~ ^[0-9]+$ ]] && echo "$out" || echo ""
}

# mbps <bytes> <seconds> -> MB/s (10^6 bytes per second)
mbps() { awk -v b="$1" -v s="$2" 'BEGIN{ if(s<=0){print ""} else printf "%.1f", b/s/1e6 }'; }

# ---- decoder-side memory that the format itself forces on the decoder -------
# Reported separately from peak RSS: RSS includes CLI buffers, this is the
# window/dictionary the format requires and is what a minimal decoder pays.
dec_window_bytes() { # <codec> <compressed-file>
  local codec="$1" f="$2"
  case "$codec" in
    zstd)
      # "Window Size: 2.86 MiB (3000000 B)" -- take the exact byte count
      zstd -lv "$f" 2>/dev/null | sed -n 's/.*Window Size:.*(\([0-9]*\) B).*/\1/p' | head -1 ;;
    xz)
      # The LZMA2 dictionary, from the block line of the robot listing
      # ("--lzma2=dict=16MiB"). Deliberately NOT "Memory needed", which is the
      # decoder's total footprint: zstd and brotli are judged on their history
      # window, so charging xz for its window *plus* its state would hold it to a
      # stricter standard than everything it is being compared with. The total is
      # reported separately by dec_total_mem_bytes.
      xz --robot -lvv "$f" 2>/dev/null | awk -F'\t' '$1=="block"{
        if (match($NF, /dict=[0-9]+[KMG]iB/)) {
          v = substr($NF, RSTART+5, RLENGTH-5);
          u = substr(v, length(v)-2, 1); n = substr(v, 1, length(v)-3) + 0;
          m = (u=="K")?1024:(u=="M")?1048576:1073741824;
          printf "%d", n*m; exit
        } }' ;;
    lz4)
      # LZ4 frame descriptor "B7I": block-size id 4..7 -> 64K/256K/1M/4M, I=independent
      # (a Linked frame additionally needs 64 KiB of history, added below)
      lz4 --list "$f" 2>/dev/null | awk 'NR==2{
        for(i=1;i<=NF;i++) if($i ~ /^B[4-7][ID]$/){
          id=substr($i,2,1)+0; link=substr($i,3,1);
          sz=(id==4?65536:id==5?262144:id==6?1048576:4194304);
          if(link=="D") sz+=65536;
          printf "%d", sz; exit }}' ;;
    brotli) echo "${BROTLI_WINDOW:-}" ;;
    gzip)   echo $((32*1024)) ;;
    bzip2)  echo $((900*1000)) ;;
    *) echo "" ;;
  esac
}

# Total decoder memory where the container states it. Only xz reports this; for
# other formats the window plus a small fixed state is the whole story, and the
# measured peak RSS in the CLI harness covers the rest.
dec_total_mem_bytes() { # <codec> <compressed-file>
  case "$1" in
    xz) xz -lvv "$2" 2>/dev/null | awk '/Memory needed:/{printf "%d", $3*1024*1024; exit}' ;;
    *)  echo "" ;;
  esac
}
