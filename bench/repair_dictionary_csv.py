#!/usr/bin/env python3
"""One-time repair of results/dictionary.csv, written to be auditable.

What went wrong: bench/dict.sh's printf format string was extended with a
break_even_bytes column, but the patch that was supposed to add the matching
argument silently did not apply. The format then had 19 specifiers and the call
supplied 18 arguments, so every column from position 12 onwards carried the value
of the next one along, and the final column came out empty.

What is and is not affected: nothing about the measurements. Every number in the
file is a real measurement of the run it describes; only the labels above them
were off by one. This script relabels the columns to what they actually contain
and derives break_even_bytes from the ratios, which is how it was always defined:

    break_even = dict_bytes / (1/ratio_without - 1/ratio_with)

Re-running the stage would produce the same figures at the cost of about seventy
minutes, so it is repaired rather than repeated -- and this file exists so that
choice is visible rather than implied.
"""
import csv, pathlib, sys, collections

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "results/dictionary.csv"

# what the columns actually contain, in order, in the damaged file
ACTUAL = ["file", "block_kib", "level", "trainer", "dict_target_kib", "dict_bytes",
          "measured_bytes", "blocks", "comp_bytes", "ratio_excl_dict",
          "amortised_ratio", "bits_per_byte", "ctime_s", "dtime_s",
          "cspeed_mbs", "dspeed_mbs", "speed_valid", "roundtrip", "_empty"]

OUT_COLS = ["file", "block_kib", "level", "trainer", "dict_target_kib", "dict_bytes",
            "measured_bytes", "blocks", "comp_bytes", "ratio_excl_dict",
            "amortised_ratio", "break_even_bytes", "bits_per_byte", "ctime_s",
            "dtime_s", "cspeed_mbs", "dspeed_mbs", "speed_valid", "roundtrip"]


def main():
    lines = SRC.read_text().splitlines()
    header = lines[0].split(",")
    if header == OUT_COLS and "_repaired" not in lines[0]:
        # detect whether it is already correct: a repaired file has a numeric or
        # empty break-even column, the damaged one has bits/byte values there
        probe = [l.split(",") for l in lines[1:] if l]
        damaged = any(p[-1] == "" and p[17] in ("OK", "FAIL") for p in probe)
        if not damaged:
            print("dictionary.csv looks already repaired; nothing to do")
            return 0

    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = line.split(",")
        if len(parts) != len(ACTUAL):
            print(f"unexpected field count {len(parts)}: {line[:80]}", file=sys.stderr)
            return 1
        rows.append(dict(zip(ACTUAL, parts)))

    # the no-dictionary row of each (file, block, level) is the reference
    base = {}
    for r in rows:
        if r["trainer"] == "none":
            base[(r["file"], r["block_kib"], r["level"])] = float(r["ratio_excl_dict"])

    out = []
    for r in rows:
        be = ""
        if r["trainer"] != "none":
            r0 = base.get((r["file"], r["block_kib"], r["level"]))
            r1 = float(r["ratio_excl_dict"])
            d = float(r["dict_bytes"])
            if r0:
                gain = 1 / r0 - 1 / r1
                be = "never" if gain <= 0 else str(int(d / gain))
        r["break_even_bytes"] = be
        out.append({c: r[c] for c in OUT_COLS})

    with open(SRC, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=OUT_COLS)
        w.writeheader(); w.writerows(out)
    print(f"repaired {SRC} ({len(out)} rows); break_even_bytes derived from the ratios")
    return 0


if __name__ == "__main__":
    sys.exit(main())
