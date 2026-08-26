#!/usr/bin/env python3
"""Render the report's tables straight from results/, so no number is retyped.

Every table prints the results file it was built from. If a table is empty the
reason is printed rather than the row being dropped silently.
"""
import argparse, csv, math, pathlib, collections

ROOT = pathlib.Path(__file__).resolve().parent.parent
RES = ROOT / "results"

FILE_LABEL = {
    "enwik8": "enwik8 (Wikipedia XML)",
    "gharchive.ndjson": "gharchive.ndjson (GitHub event log)",
    "power.csv": "power.csv (numeric time-series)",
    "silesia.tar": "silesia.tar (mixed corpus)",
}


def rows(path=RES / "all_results.csv"):
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            if r["codec"] == "memcpy" or r["roundtrip"] != "OK":
                continue
            try:
                r["_ratio"] = float(r["ratio"]); r["_d"] = float(r["dspeed_mbs"])
                r["_c"] = float(r["cspeed_mbs"])
            except (ValueError, KeyError):
                continue
            if r["_d"] <= 0:
                continue
            yield r


def pareto(rs):
    front, best = [], -1.0
    for p in sorted(rs, key=lambda r: (-r["_d"], -r["_ratio"])):
        if p["_ratio"] > best:
            front.append(p); best = p["_ratio"]
    return list(reversed(front))


def md(headers, body, align=None):
    align = align or ["---"] * len(headers)
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(align) + "|"]
    for r in body:
        out.append("| " + " | ".join(str(x) for x in r) + " |")
    return "\n".join(out)


def t_speed_tiers(all_rows, tiers=(1000, 700, 400, 200, 100, 0)):
    """Best in-budget ratio available at or above each decode-speed floor."""
    out = []
    by_file = collections.defaultdict(list)
    for r in all_rows:
        if r["within_budget"] == "yes":
            by_file[r["file"]].append(r)
    for fname in sorted(by_file, key=lambda f: (f not in FILE_LABEL, f)):
        rs = by_file[fname]
        body = []
        for t in tiers:
            cand = [r for r in rs if r["_d"] >= t]
            if not cand:
                body.append([f"≥ {t:,}".replace(",", " "), "— none —", "", "", ""])
                continue
            b = max(cand, key=lambda r: r["_ratio"])
            body.append([
                f"**≥ {t:,}**".replace(",", " ") if t else "**any speed**",
                f"`{b['config']}`",
                f"{b['_ratio']:.3f}",
                f"{float(b['bits_per_byte']):.3f}",
                f"{b['_d']:,.0f}".replace(",", " "),
            ])
        out.append((fname, md(
            ["decode floor (MB/s)", "best config within 16 MiB", "ratio",
             "bits/byte", "measured decode MB/s"],
            body, ["---", "---", "--:", "--:", "--:"])))
    return out


def t_pareto(all_rows, fname):
    rs = [r for r in all_rows if r["file"] == fname and r["within_budget"] == "yes"]
    body = [[f"`{r['config']}`", f"{r['_ratio']:.3f}", f"{float(r['bits_per_byte']):.3f}",
             f"{r['_c']:,.1f}".replace(",", " "), f"{r['_d']:,.0f}".replace(",", " "),
             (f"{int(r['dec_window_bytes'])//1024} KiB" if r["dec_window_bytes"] else "?")]
            for r in reversed(pareto(rs))]
    return md(["config", "ratio", "bits/byte", "compress MB/s", "decode MB/s",
               "decoder window"], body, ["---", "--:", "--:", "--:", "--:", "--:"])


def t_over_budget(all_rows):
    """What breaking the 16 MiB rule would actually buy."""
    body = []
    for fname in sorted({r["file"] for r in all_rows}):
        ins = [r for r in all_rows if r["file"] == fname and r["within_budget"] == "yes"]
        out = [r for r in all_rows if r["file"] == fname and r["within_budget"] == "no"]
        if not ins or not out:
            continue
        bi = max(ins, key=lambda r: r["_ratio"]); bo = max(out, key=lambda r: r["_ratio"])
        body.append([fname, f"`{bi['config']}`", f"{bi['_ratio']:.3f}",
                     f"`{bo['config']}`", f"{bo['_ratio']:.3f}",
                     f"{100*(bo['_ratio']/bi['_ratio']-1):+.1f}%"])
    return md(["file", "best within budget", "ratio", "best over budget", "ratio",
               "gain from breaking the budget"], body,
              ["---", "---", "--:", "---", "--:", "--:"])


def t_entropy(path=RES / "entropy.csv"):
    if not path.exists():
        return "_(results/entropy.csv not present)_"
    by = collections.defaultdict(dict)
    for r in csv.DictReader(open(path, newline="")):
        by[r["file"]][int(r["order"])] = r
    body = []
    for fname, orders in by.items():
        if fname not in FILE_LABEL and not fname.startswith("silesia"):
            continue
        row = [fname]
        for k in (0, 1, 2, 3):
            if k in orders:
                row.append(f"{float(orders[k]['entropy_bpb']):.3f} / "
                           f"{float(orders[k]['mdl_bound_bpb']):.3f}")
            else:
                row.append("—")
        body.append(row)
    return md(["file", "order 0", "order 1", "order 2", "order 3"], body,
              ["---", "--:", "--:", "--:", "--:"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "report/tables.md"))
    args = ap.parse_args()
    all_rows = list(rows())
    parts = ["<!-- generated by bench/tables.py; do not edit by hand -->",
             "\n## Best ratio available at each decode-speed floor\n",
             "_source: `results/all_results.csv` (within the 16 MiB decoder budget)_\n"]
    for fname, table in t_speed_tiers(all_rows):
        parts.append(f"\n### {FILE_LABEL.get(fname, fname)}\n")
        parts.append(table)
    parts.append("\n\n## Pareto frontier within budget\n")
    for fname in sorted({r["file"] for r in all_rows if r["file"] in FILE_LABEL}):
        parts.append(f"\n### {FILE_LABEL[fname]}\n")
        parts.append(t_pareto(all_rows, fname))
    parts.append("\n\n## Cost of the 16 MiB decoder budget\n")
    parts.append("_source: `results/all_results.csv`_\n")
    parts.append(t_over_budget(all_rows))
    parts.append("\n\n## Entropy bounds — plug-in / MDL-corrected, bits per byte\n")
    parts.append("_source: `results/entropy.csv`. The plug-in figure is biased "
                 "downwards; the MDL figure charges for the model._\n")
    parts.append(t_entropy())
    text = "\n".join(parts) + "\n"
    pathlib.Path(args.out).write_text(text)
    print(f"wrote {args.out} ({len(text.splitlines())} lines)")
