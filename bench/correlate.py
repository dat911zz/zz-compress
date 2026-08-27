#!/usr/bin/env python3
"""Quantify the ratio/decode-speed relationship, regenerably.

This started as a one-off calculation pasted into a shell, which meant the figure
in the report stopped matching the data the moment more configurations were
measured. It is a script now, and the pipeline runs it alongside the tables.

Each point is one codec configuration measured on two corpora:
    x = ratio(B) / ratio(A),  y = decode_speed(B) / decode_speed(A)
Whole-stream, single-thread rows only -- block mode and multi-thread runs measure
different things and would mix scales.
"""
import csv, itertools, json, math, pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
RES = ROOT / "results"
FILES = ["enwik8", "gharchive.ndjson", "power.csv", "silesia.tar"]


def spearman(xs, ys):
    def rank(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0] * len(v)
        for k, i in enumerate(order):
            r[i] = k + 1
        return r
    rx, ry = rank(xs), rank(ys)
    n = len(xs)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return num / den if den else float("nan")


def main():
    by = {}
    with open(RES / "all_results.csv", newline="") as fh:
        for r in csv.DictReader(fh):
            if (r["source"] != "lzbench" or r["roundtrip"] != "OK"
                    or str(r["block_kib"]) != "0"
                    or r.get("threads", "1") not in ("1", "")
                    or r["codec"] == "memcpy"):
                continue
            try:
                by.setdefault(r["config"], {})[r["file"]] = (
                    float(r["ratio"]), float(r["dspeed_mbs"]))
            except ValueError:
                continue
    pts = []
    for d in by.values():
        for a, b in itertools.combinations(FILES, 2):
            if a in d and b in d and d[a][0] > 0 and d[a][1] > 0:
                pts.append((d[b][0] / d[a][0], d[b][1] / d[a][1]))
    if len(pts) < 10:
        raise SystemExit(f"only {len(pts)} paired points; nothing to report")
    rho = spearman([p[0] for p in pts], [p[1] for p in pts])
    agree = sum(1 for x, y in pts if (x > 1) == (y > 1)) / len(pts)
    out = dict(n_pairs=len(pts), spearman_rho=round(rho, 4),
               direction_agreement=round(agree, 4),
               note="Each point is one codec configuration measured on two "
                    "corpora; x = ratio(B)/ratio(A), y = decode(B)/decode(A). "
                    "Whole-stream single-thread rows only.")
    (RES / "ratio_speed_correlation.json").write_text(json.dumps(out, indent=2))
    print(f"{len(pts)} paired points; Spearman rho {rho:.3f}; "
          f"same direction {100*agree:.0f}%")


if __name__ == "__main__":
    main()
