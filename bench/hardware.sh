#!/usr/bin/env bash
# Capture everything a reader needs to judge whether these numbers transfer.
set -uo pipefail
echo "== date =="; date -u +"%Y-%m-%dT%H:%M:%SZ"
echo; echo "== cpu =="
lscpu | grep -E "^(Architecture|Model name|CPU\(s\)|Thread|Core|Socket|CPU MHz|CPU max|BogoMIPS|L1d|L1i|L2|L3|Flags)" 
echo; echo "== memory =="; free -h
echo; echo "== kernel / os =="; uname -a; grep PRETTY /etc/os-release
echo; echo "== scaling governor =="
cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || echo "(not exposed)"
echo; echo "== toolchain =="
gcc --version | head -1; g++ --version | head -1; python3 --version
echo; echo "== compressor versions =="
zstd --version 2>&1 | head -1
lz4 --version 2>&1 | head -1
xz --version 2>&1 | head -1
echo "brotli $(brotli --version 2>&1 | head -1)"
gzip --version 2>&1 | head -1
bzip2 --help 2>&1 | grep -oE "Version [0-9.]+" | head -1
echo; echo "== lzbench =="
LD_LIBRARY_PATH="$PWD/third_party/lzbench/misc/density/src/target/release" \
  third_party/lzbench/lzbench -V 2>&1 | head -2
echo "lzbench commit: $(git -C third_party/lzbench rev-parse --short HEAD 2>/dev/null)"
# Print the flags the build actually used, not what the Makefile nominally says.
echo -n "lzbench compile flags: "
make -C third_party/lzbench -B -n bench/lzbench.o 2>/dev/null \
  | grep -m1 -E '^(g\+\+|gcc|cc|c\+\+) ' | tr ' ' '\n' | grep -E '^-' \
  | tr '\n' ' '
echo
echo "NOTE: upstream lzbench does NOT pass -march=native; see results/march_native.csv"
echo "      for the side-by-side effect of rebuilding with it on this CPU."
echo; echo "== working filesystem =="
df -h /dev/shm | tail -1
