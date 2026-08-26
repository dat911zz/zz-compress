#!/usr/bin/env python3
"""Normalise every raw results file into one tidy CSV: results/all_results.csv.

Nothing is invented here. Each output row carries `source` and `src_file` so
any number in the report can be traced back to the file it came from.
"""
import csv, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
RES = ROOT / "results"

# Decoder-side window that the *format* forces, for codecs with no CLI to ask.
# Values are the documented maximum match offset / dictionary size of the format.
# Anything not listed is reported as unknown rather than guessed.
# zstd's per-level default window is resolved empirically by bench/windows.sh
# (zstd --show-default-cparams against a 100 MiB stream size) rather than guessed.
def _zstd_windows():
    f = RES / "zstd_windows.csv"
    if not f.exists():
        return {}
    with open(f, newline="") as fh:
        return {int(r["level"]): int(r["window_bytes"]) for r in csv.DictReader(fh)}


ZSTD_WINDOW = _zstd_windows()

FORMAT_WINDOW = {
    "lz4": 65536, "lz4fast": 65536, "lz4hc": 65536,
    "lzo1x": 49152, "lzo1b": 49152, "lzo1c": 49152, "lzo1f": 49152,
    "snappy": 65536, "fastlz": 8192, "quicklz": 131072,
    "lzf": 8192, "memlz": 65536, "gipfeli": 65536,
    "lzvn": 65536, "lzfse": 262144, "yappy": 65536,
    "zlib": 32768, "zlib-ng": 32768, "libdeflate": 32768, "slz_deflate": 32768,
    "bzip2": 900000,
    # lz/lzav/lzav.h: LZAV_WIN_LEN = 1 << 21
    "lzav": 1 << 21,
    # brotli with no -dNN uses BROTLI_DEFAULT_WINDOW = 22
    "brotli": 1 << 22,
}

# lz/lizard/lizard_common.h: LIZARD_WINDOWLOG_LZ4 = 16 for the LZ4-style methods
# (levels 10-19 and 30-39), LIZARD_WINDOWLOG_LIZv1 = 22 for the rest.
def _lizard_window(level):
    try:
        L = int(level)
    except (TypeError, ValueError):
        return None
    return (1 << 16) if (10 <= L <= 19 or 30 <= L <= 39) else (1 << 22)
FAMILY_RE = re.compile(r"^([A-Za-z0-9_+-]+?)(?:\s|$)")


def parse_lzbench_name(name):
    """'zstd 1.5.7 -d24 -19' -> (family, version, flags, level)."""
    parts = name.split()
    fam = parts[0]
    ver = parts[1] if len(parts) > 1 else ""
    rest = parts[2:]
    level = ""
    flags = []
    for tok in rest:
        if re.fullmatch(r"-?-?\d+", tok):
            level = tok.lstrip("-")
        else:
            flags.append(tok)
    return fam, ver, " ".join(flags), level


def load_lzbench(path, tier, block_kib):
    rows = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            if not r.get("Compressor name"):
                continue
            orig = int(r["Original size"]); comp = int(r["Compressed size"])
            fam, ver, flags, level = parse_lzbench_name(r["Compressor name"])
            # a -dNN flag states the window explicitly; otherwise fall back to
            # the format table, and finally to "unknown"
            m = re.search(r"-d(\d+)", flags)
            if m:
                win = 1 << int(m.group(1))
            elif fam == "zstd" and level:
                win = ZSTD_WINDOW.get(int(level))
            elif fam == "lizard":
                win = _lizard_window(level)
            else:
                win = FORMAT_WINDOW.get(fam)
            if block_kib:                      # blocks cap the window regardless
                win = min(win, block_kib * 1024) if win else block_kib * 1024
            rows.append(dict(
                source="lzbench", tier=tier, src_file=path.name,
                file=pathlib.Path(r["Filename"]).name,
                codec=fam, version=ver, config=r["Compressor name"],
                level=level, block_kib=block_kib,
                orig_bytes=orig, comp_bytes=comp,
                ratio=round(orig / comp, 4) if comp else "",
                bits_per_byte=round(8 * comp / orig, 4) if orig else "",
                cspeed_mbs=r["Compression speed"],
                dspeed_mbs=r["Decompression speed"],
                dec_window_bytes=win if win else "",
                roundtrip="OK",   # lzbench aborts the row and logs ERROR otherwise
            ))
    return rows


def load_cli(path):
    rows = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            rows.append(dict(
                source="cli", tier="cli", src_file=path.name,
                file=r["file"], codec=r["codec"], version="",
                config=r["label"], level="", block_kib=0,
                orig_bytes=int(r["file_bytes"]), comp_bytes=int(r["comp_bytes"]),
                ratio=r["ratio"], bits_per_byte=r["bits_per_byte"],
                cspeed_mbs=r["cspeed_mbs"], dspeed_mbs=r["dspeed_mbs"],
                dec_window_bytes=r["dec_window_bytes"],
                roundtrip=r["roundtrip"],
            ))
    return rows


def main(budget_bytes=16 * 1024 * 1024):
    rows = []
    for p in sorted(RES.glob("lzbench_*.csv")):
        tier = p.stem.replace("lzbench_", "")
        m = re.search(r"_b(\d+)$", tier)
        block = int(m.group(1)) if m else 0
        tier = re.sub(r"_b\d+$", "", tier)
        rows += load_lzbench(p, tier, block)
    for p in sorted(RES.glob("baseline_cli*.csv")):
        rows += load_cli(p)
    if not rows:
        sys.exit("no result files found in results/")
    for r in rows:
        w = r["dec_window_bytes"]
        r["within_budget"] = ("unknown" if w in ("", None)
                              else ("yes" if int(w) <= budget_bytes else "no"))
    out = RES / "all_results.csv"
    cols = list(rows[0].keys())
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader(); w.writerows(rows)
    print(f"wrote {out} ({len(rows)} rows)")
    return out


if __name__ == "__main__":
    main()
