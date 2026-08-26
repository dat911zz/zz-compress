#!/usr/bin/env bash
# Download and prepare the benchmark corpora.
# Every stream is capped at CAP_MB (default 100 MiB) so that the expensive
# encoder settings stay within a practical wall-clock budget; the cap is a
# prefix of the real file, never synthetic data.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RAW="$ROOT/data/raw"
COR="$ROOT/data/corpus"
CAP_MB="${CAP_MB:-100}"
CAP_BYTES=$((CAP_MB * 1024 * 1024))

mkdir -p "$RAW" "$COR"

# fetch <dest> <expected-magic-hex> <url...>
# Tries each mirror in turn and validates the magic bytes, because some hosts
# answer with an HTML interstitial and HTTP 200 instead of the file.
fetch() {
  local dest="$1" magic="$2"; shift 2
  if [[ -s "$dest" ]]; then echo "have  $(basename "$dest")"; return; fi
  local url got
  for url in "$@"; do
    echo "get   $(basename "$dest")  <- $url"
    if ! curl -sSL --retry 4 --retry-delay 2 --max-time 900 -o "$dest.part" "$url"; then
      rm -f "$dest.part"; continue
    fi
    got=$(head -c "$(( ${#magic} / 2 ))" "$dest.part" | od -An -tx1 | tr -d ' \n')
    if [[ "$got" == "$magic" ]]; then mv "$dest.part" "$dest"; return; fi
    echo "      rejected: magic=$got want=$magic ($(stat -c%s "$dest.part") bytes)"
    rm -f "$dest.part"
  done
  echo "FATAL: could not fetch $dest from any mirror" >&2; return 1
}

cap() { # src dst -- copy at most CAP_BYTES of src to dst
  local src="$1" dst="$2"
  if [[ -s "$dst" ]]; then return; fi
  head -c "$CAP_BYTES" "$src" > "$dst.part" && mv "$dst.part" "$dst"
}

# --- 1. Silesia corpus: mixed text / binary / image / database ---------------
fetch "$RAW/silesia.zip" "504b0304" \
      "http://sun.aei.polsl.pl/~sdeor/corpus/silesia.zip"
if [[ ! -d "$RAW/silesia" ]]; then
  mkdir -p "$RAW/silesia" && (cd "$RAW/silesia" && unzip -oq "$RAW/silesia.zip")
fi
# Aggregate stream: tar of all 12 members, in a fixed order for reproducibility.
if [[ ! -s "$RAW/silesia.tar" ]]; then
  (cd "$RAW/silesia" && tar --sort=name --owner=0 --group=0 --numeric-owner \
      --mtime='2000-01-01 00:00:00' -cf "$RAW/silesia.tar" \
      dickens mozilla mr nci ooffice osdb reymont samba sao webster x-ray xml)
fi
cap "$RAW/silesia.tar" "$COR/silesia.tar"
# Per-domain members (each already <= 100 MiB except mozilla/webster/nci).
for m in dickens mozilla nci osdb sao webster x-ray xml; do
  cap "$RAW/silesia/$m" "$COR/silesia-$m"
done

# --- 2. enwik8: first 1e8 bytes of English Wikipedia XML --------------------
fetch "$RAW/enwik8.zip" "504b0304" \
      "http://mattmahoney.net/dc/enwik8.zip" \
      "https://data.deepai.org/enwik8.zip"
[[ -s "$RAW/enwik8" ]] || unzip -oq "$RAW/enwik8.zip" -d "$RAW"
cap "$RAW/enwik8" "$COR/enwik8"

# --- 3. Real NDJSON event log: GH Archive, one hour of GitHub events --------
fetch "$RAW/gharchive.json.gz" "1f8b" \
      "https://data.gharchive.org/2024-01-01-15.json.gz"
[[ -s "$RAW/gharchive.ndjson" ]] || gzip -dc "$RAW/gharchive.json.gz" > "$RAW/gharchive.ndjson"
cap "$RAW/gharchive.ndjson" "$COR/gharchive.ndjson"

# --- 4. Real numeric time-series CSV: UCI household power consumption ------
fetch "$RAW/power.zip" "504b0304" \
      "https://archive.ics.uci.edu/static/public/235/individual+household+electric+power+consumption.zip"
[[ -s "$RAW/household_power_consumption.txt" ]] || unzip -oq "$RAW/power.zip" -d "$RAW"
cap "$RAW/household_power_consumption.txt" "$COR/power.csv"

echo
echo "=== corpus (cap ${CAP_MB} MiB) ==="
ls -l "$COR" | awk 'NR>1 {printf "%-24s %12d\n", $9, $5}'
