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

# Only windows that were actually looked up are listed. Each entry names where
# the figure comes from; anything not verified stays `unknown` rather than being
# assumed to fit, because assuming would quietly promote a codec into the
# recommendation tables. The block-mode runs are what make the remaining codecs
# comparable: with BLOCK=N no decoder can reach further back than one block,
# whatever its format nominally permits.
FORMAT_WINDOW = {
    # 16-bit match offsets in the block format
    "lz4": 65536, "lz4fast": 65536, "lz4hc": 65536,
    # DEFLATE, RFC 1951 section 3.2.1
    "zlib": 32768, "zlib-ng": 32768, "libdeflate": 32768, "slz_deflate": 32768,
    # bzip2 block size at -9
    "bzip2": 900000,
    # lz/lzav/lzav.h: LZAV_WIN_LEN = 1 << 21
    "lzav": 1 << 21,
    # lz/lzsse/lzsse4/lzsse4.cpp: WINDOW_BITS = 16
    "lzsse2": 65536, "lzsse4": 65536, "lzsse8": 65536,
    "lzsse4fast": 65536, "lzsse8fast": 65536,
    # lz/zxc/include/zxc_constants.h: ZXC_BLOCK_SIZE_MAX = 1 << 21
    "zxc": 1 << 21,
    # brotli with no -dNN flag uses BROTLI_DEFAULT_WINDOW = 22
    "brotli": 1 << 22,
}

WINDOW_SOURCE = {
    "lz4": "format: 16-bit offset", "lz4fast": "format: 16-bit offset",
    "lz4hc": "format: 16-bit offset",
    "zlib": "RFC 1951", "zlib-ng": "RFC 1951", "libdeflate": "RFC 1951",
    "slz_deflate": "RFC 1951", "bzip2": "block size at -9",
    "lzav": "lzav.h LZAV_WIN_LEN", "lzsse2": "lzsse4.cpp WINDOW_BITS",
    "lzsse4": "lzsse4.cpp WINDOW_BITS", "lzsse8": "lzsse4.cpp WINDOW_BITS",
    "lzsse4fast": "lzsse4.cpp WINDOW_BITS", "lzsse8fast": "lzsse4.cpp WINDOW_BITS",
    "zxc": "zxc_constants.h ZXC_BLOCK_SIZE_MAX", "brotli": "BROTLI_DEFAULT_WINDOW",
}

# misa77 decodes matches out of the output buffer itself -- its README states
# "Decompression uses no extra memory" -- so without blocking its decoder needs
# the whole decompressed stream resident, not a bounded window. It qualifies for
# the budget only in block mode, and is marked unknown otherwise.
WHOLE_BUFFER = {"misa77", "misa77_safe"}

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


def load_lzbench(path, tier, block_kib, threads=1):
    rows = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            if not r.get("Compressor name"):
                continue
            try:
                orig = int(r["Original size"]); comp = int(r["Compressed size"])
                dspeed = float(r["Decompression speed"])
            except (TypeError, ValueError):
                continue                      # a malformed or truncated line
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
            elif fam in WHOLE_BUFFER:
                win = None                     # unbounded unless blocked
            else:
                win = FORMAT_WINDOW.get(fam)
            wsrc = ("lzbench -dNN flag" if m else
                    "zstd --show-default-cparams" if fam == "zstd" and level else
                    "lizard_common.h WINDOWLOG" if fam == "lizard" else
                    "unbounded without blocking" if fam in WHOLE_BUFFER else
                    WINDOW_SOURCE.get(fam, "not established"))
            if block_kib:                      # blocks cap the window regardless
                win = min(win, block_kib * 1024) if win else block_kib * 1024
                wsrc = f"block size {block_kib} KiB"
            rows.append(dict(
                source="lzbench", tier=tier, src_file=path.name, threads=threads,
                file=pathlib.Path(r["Filename"]).name,
                codec=fam, version=ver, config=r["Compressor name"],
                level=level, block_kib=block_kib,
                orig_bytes=orig, comp_bytes=comp,
                ratio=round(orig / comp, 4) if comp else "",
                bits_per_byte=round(8 * comp / orig, 4) if orig else "",
                cspeed_mbs=r["Compression speed"],
                dspeed_mbs=r["Decompression speed"],
                dec_window_bytes=win if win else "",
                dec_total_mem_bytes="",
                window_source=wsrc,
                # lzbench zeroes the decompression speed on a codec whose output
                # did not round-trip, and prints ERROR alongside. Either way a row
                # with no decode measurement cannot support a claim here, so it is
                # marked failed rather than carried as OK.
                roundtrip=("OK" if dspeed > 0 else "FAIL (no decode measured)"),
            ))
    return rows


def load_cli(path):
    rows = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            rows.append(dict(
                source="cli", tier="cli", src_file=path.name, threads=1,
                file=r["file"], codec=r["codec"], version="",
                config=r["label"], level="", block_kib=0,
                orig_bytes=int(r["file_bytes"]), comp_bytes=int(r["comp_bytes"]),
                ratio=r["ratio"], bits_per_byte=r["bits_per_byte"],
                cspeed_mbs=r["cspeed_mbs"], dspeed_mbs=r["dspeed_mbs"],
                dec_window_bytes=r["dec_window_bytes"],
                dec_total_mem_bytes=r.get("dec_total_mem_bytes", ""),
                window_source="read back from the container",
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
        # A multi-thread run reports AGGREGATE throughput. Carrying the thread
        # count is what keeps those rows out of the per-core tables -- without it
        # a four-thread figure ranks as though one core produced it, which is how
        # zstd -9 came to be recommended for enwik8 at "1092 MB/s".
        mt = re.search(r"_T(\d+)", tier)
        threads = int(mt.group(1)) if mt else 1
        tier = re.sub(r"_T\d+", "", tier)
        rows += load_lzbench(p, tier, block, threads)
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
