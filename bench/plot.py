#!/usr/bin/env python3
"""Pareto charts: decompression throughput (log x) against compression ratio.

Encoding decisions, so they are not re-litigated later:
  * form  -- the question is "what ratio is reachable at >= 1 GB/s", i.e. a
             trade-off between two continuous measures, so: scatter with an
             explicit frontier line, not bars.
  * color -- three categories only, which is what a scatter (all-pairs CVD)
             can carry: on-frontier-and-in-budget, in-budget-but-dominated
             (folded to muted "other"), and out-of-budget reference points.
             Palette from the validated reference instance; verified with
             scripts/validate_palette.js --pairs all in both modes.
  * budget-- a codec whose window could not be established is NOT drawn as
             in-budget and never enters the frontier. Treating "unknown" as
             "fits" would quietly promote a codec into the recommendation.
  * labels-- direct labels on frontier points only; never one per point.
  * modes -- light and dark PNGs are emitted as separate selected renderings.
"""
import argparse, csv, math, pathlib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import LogLocator, FuncFormatter

ROOT = pathlib.Path(__file__).resolve().parent.parent

THEME = {
    "light": dict(surface="#fcfcfb", ink="#0b0b0b", ink2="#52514e", ink3="#8a8880",
                  grid="#e3e2dd", s1="#2a78d6", s2="#eb6834", other="#b6b4ac"),
    "dark":  dict(surface="#1a1a19", ink="#ffffff", ink2="#c3c2b7", ink3="#8a8880",
                  grid="#33322f", s1="#3987e5", s2="#d95926", other="#6d6b64"),
}


def pareto_front(points):
    """Points maximising ratio for a given decode speed (upper-right frontier)."""
    front, best = [], -1.0
    for p in sorted(points, key=lambda r: -r["dspeed"]):
        if p["ratio"] > best:
            front.append(p); best = p["ratio"]
    return list(reversed(front))


def load(csv_path, fname, budget, sources=None):
    rows = []
    with open(csv_path, newline="") as fh:
        for r in csv.DictReader(fh):
            if r["file"] != fname or not r["ratio"] or not r["dspeed_mbs"]:
                continue
            if sources and r["source"] not in sources:
                continue
            if r["codec"] == "memcpy" or r["roundtrip"] != "OK":
                continue
            try:
                d = float(r["dspeed_mbs"]); ra = float(r["ratio"])
            except ValueError:
                continue
            if d <= 0:
                continue
            wb = r.get("within_budget", "unknown")
            rows.append(dict(label=r["config"], codec=r["codec"], ratio=ra,
                             dspeed=d, cspeed=r["cspeed_mbs"],
                             budget=wb, window=r["dec_window_bytes"],
                             wsrc=r.get("window_source", "")))
    return rows


def draw(rows, fname, mode, out, target_mbs, budget_mb, ceiling=None):
    t = THEME[mode]
    in_budget = [r for r in rows if r["budget"] == "yes"]
    over = [r for r in rows if r["budget"] == "no"]
    unknown = [r for r in rows if r["budget"] == "unknown"]
    front = pareto_front(in_budget)
    front_lbl = {id(r) for r in front}

    fig, ax = plt.subplots(figsize=(10, 6.4), dpi=170)
    fig.patch.set_facecolor(t["surface"]); ax.set_facecolor(t["surface"])

    ax.set_xscale("log")
    ax.grid(True, which="major", color=t["grid"], lw=0.8, zorder=0)
    ax.grid(True, which="minor", color=t["grid"], lw=0.4, alpha=0.6, zorder=0)
    for s in ax.spines.values():
        s.set_color(t["grid"])

    # target line: the brief's >= 1 GB/s per-core decode requirement
    ax.axvline(target_mbs, color=t["ink3"], lw=1.6, ls=(0, (5, 3)), zorder=1)
    ax.annotate(f"target  {target_mbs:,.0f} MB/s".replace(",", " "),
                xy=(target_mbs, 1.0), xycoords=("data", "axes fraction"),
                xytext=(6, -14), textcoords="offset points",
                color=t["ink2"], fontsize=9, rotation=90, va="top")

    if ceiling:
        ax.axhline(ceiling["ratio"], color=t["ink3"], lw=1.2, ls=(0, (2, 3)), zorder=1)
        ax.annotate(ceiling["label"], xy=(0.005, ceiling["ratio"]),
                    xycoords=("axes fraction", "data"), xytext=(0, 5),
                    textcoords="offset points", color=t["ink2"], fontsize=9)

    # dominated in-budget points fold into a muted "other"
    dom = [r for r in in_budget if id(r) not in front_lbl]
    if dom:
        ax.scatter([r["dspeed"] for r in dom], [r["ratio"] for r in dom],
                   s=46, c=t["other"], edgecolors=t["surface"], linewidths=2,
                   zorder=3, label=f"within {budget_mb} MiB budget (dominated)")
    if unknown:
        ax.scatter([r["dspeed"] for r in unknown], [r["ratio"] for r in unknown],
                   s=46, facecolors="none", edgecolors=t["other"], linewidths=1.6,
                   zorder=3, label="decoder window not established")
    if over:
        ax.scatter([r["dspeed"] for r in over], [r["ratio"] for r in over],
                   s=52, c=t["s2"], marker="^", edgecolors=t["surface"],
                   linewidths=2, zorder=4,
                   label=f"exceeds {budget_mb} MiB budget (reference only)")
    if front:
        ax.plot([r["dspeed"] for r in front], [r["ratio"] for r in front],
                color=t["s1"], lw=2, zorder=5, alpha=0.9)
        ax.scatter([r["dspeed"] for r in front], [r["ratio"] for r in front],
                   s=74, c=t["s1"], edgecolors=t["surface"], linewidths=2,
                   zorder=6, label="Pareto frontier within budget")
        for r in front:
            ax.annotate(r["label"], xy=(r["dspeed"], r["ratio"]),
                        xytext=(7, 5), textcoords="offset points",
                        fontsize=8.2, color=t["ink"], zorder=7)

    ax.set_xlabel("decompression throughput, 1 core (MB/s, log scale)",
                  color=t["ink2"], fontsize=10)
    ax.set_ylabel("compression ratio (original / compressed)",
                  color=t["ink2"], fontsize=10)
    ax.set_title(f"{fname} — ratio reachable at a given decode speed",
                 color=t["ink"], fontsize=13, pad=12, loc="left")
    ax.tick_params(colors=t["ink2"], labelsize=9)
    ax.xaxis.set_major_locator(LogLocator(base=10, numticks=12))
    ax.xaxis.set_major_formatter(FuncFormatter(
        lambda v, _: f"{v:,.0f}".replace(",", " ") if v >= 1 else f"{v:g}"))

    # widen the right margin so a frontier label at the fast end still fits
    lo, hi = ax.get_xlim(); ax.set_xlim(lo, hi * 1.6)
    ylo, yhi = ax.get_ylim(); ax.set_ylim(ylo, yhi + 0.05 * (yhi - ylo))

    leg = ax.legend(loc="lower left", frameon=True, fontsize=9)
    leg.get_frame().set_facecolor(t["surface"])
    leg.get_frame().set_edgecolor(t["grid"])
    for txt in leg.get_texts():
        txt.set_color(t["ink2"])

    fig.tight_layout()
    fig.savefig(out, facecolor=t["surface"])
    plt.close(fig)
    return front


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(ROOT / "results/all_results.csv"))
    ap.add_argument("--outdir", default=str(ROOT / "report/figs"))
    ap.add_argument("--target-mbs", type=float, default=1000.0)
    ap.add_argument("--budget-mb", type=int, default=16)
    ap.add_argument("--files", nargs="*", default=None)
    args = ap.parse_args()

    outdir = pathlib.Path(args.outdir); outdir.mkdir(parents=True, exist_ok=True)
    budget = args.budget_mb * 1024 * 1024
    with open(args.csv, newline="") as fh:
        names = sorted({r["file"] for r in csv.DictReader(fh)})
    if args.files:
        names = [n for n in names if n in args.files]

    for fname in names:
        rows = load(args.csv, fname, budget)
        if len(rows) < 3:
            continue
        for mode in ("light", "dark"):
            out = outdir / f"pareto_{fname.replace('.', '_')}_{mode}.png"
            front = draw(rows, fname, mode, out, args.target_mbs, args.budget_mb)
        print(f"{fname}: {len(rows)} configs, frontier {len(front)} points -> "
              f"{outdir.name}/pareto_{fname.replace('.', '_')}_*.png")
