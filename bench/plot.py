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
import argparse, csv, math, pathlib, re
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import LogLocator, FuncFormatter

ROOT = pathlib.Path(__file__).resolve().parent.parent

FILE_LABEL = {
    "enwik8": "enwik8 — Wikipedia XML",
    "gharchive.ndjson": "gharchive.ndjson — GitHub event log",
    "power.csv": "power.csv — numeric time-series",
    "silesia.tar": "silesia.tar — mixed corpus",
}

THEME = {
    "light": dict(surface="#fcfcfb", ink="#0b0b0b", ink2="#52514e", ink3="#8a8880",
                  grid="#e3e2dd", s1="#2a78d6", s2="#eb6834", other="#b6b4ac"),
    "dark":  dict(surface="#1a1a19", ink="#ffffff", ink2="#c3c2b7", ink3="#8a8880",
                  grid="#33322f", s1="#3987e5", s2="#d95926", other="#6d6b64"),
}


VERSION_RE = re.compile(r"^(?:\d[\w.]*|\d{4}-\d{2}-\d{2})$")


def short_label(config):
    """'lzsse4 2019-04-18 -16' -> 'lzsse4 -16'.

    The version belongs in the table, not on the plot: on a crowded frontier it
    is the difference between labels that read and labels that collide.
    """
    parts = [t for t in config.split() if not VERSION_RE.match(t)]
    return " ".join(parts) if parts else config


def thin_labels(front, ax, min_sep=0.075):
    """Label frontier points that are far enough apart to read.

    Labelling every frontier point is what produced an unreadable pile where
    several codecs sat within a few percent of each other. The endpoints always
    carry a label -- they are the two answers a reader came for -- and the rest
    are kept only if they clear a minimum separation in normalised plot space.
    """
    if len(front) <= 2:
        return list(front)
    xs = [math.log10(p["dspeed"]) for p in front]
    ys = [p["ratio"] for p in front]
    xr = (max(xs) - min(xs)) or 1.0
    yr = (max(ys) - min(ys)) or 1.0
    keep, last = [front[0]], (xs[0], ys[0])
    for p, x, y in list(zip(front, xs, ys))[1:-1]:
        d = math.hypot((x - last[0]) / xr, (y - last[1]) / yr)
        if d >= min_sep:
            keep.append(p); last = (x, y)
    # the final point is always kept, so anything that crept in right beside it
    # has to go -- otherwise two labels land on the same pixels
    end = (xs[-1], ys[-1])
    while len(keep) > 1:
        i = front.index(keep[-1])
        if math.hypot((xs[i] - end[0]) / xr, (ys[i] - end[1]) / yr) >= min_sep:
            break
        keep.pop()
    keep.append(front[-1])
    return keep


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
            # in-memory rows only: the CLI harness times whole processes and
            # plotting both would put two different measurements on one axis
            if r["source"] != "lzbench":
                continue
            if r.get("threads", "1") not in ("1", 1, ""):
                continue          # aggregate, not per-core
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

    # target line: the brief's >= 1 GB/s per-core decode requirement.
    # Anchored at the bottom of the axes: frontier labels live in the upper
    # region, and a top-anchored caption collides with them.
    ax.axvline(target_mbs, color=t["ink3"], lw=1.6, ls=(0, (5, 3)), zorder=1)
    ax.annotate(f"target  {target_mbs:,.0f} MB/s".replace(",", " "),
                xy=(target_mbs, 0.0), xycoords=("data", "axes fraction"),
                xytext=(6, 8), textcoords="offset points",
                color=t["ink2"], fontsize=9, rotation=90, va="bottom")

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
        for r in thin_labels(front, ax):
            ax.annotate(short_label(r["label"]), xy=(r["dspeed"], r["ratio"]),
                        xytext=(7, 5), textcoords="offset points",
                        fontsize=8.2, color=t["ink"], zorder=7)

    ax.set_xlabel("decompression throughput, 1 core (MB/s, log scale)",
                  color=t["ink2"], fontsize=10)
    ax.set_ylabel("compression ratio (original / compressed)",
                  color=t["ink2"], fontsize=10)
    ax.set_title(f"{fname} — ratio reachable at a given decode speed",
                 color=t["ink"], fontsize=13, pad=12, loc="left")
    ax.tick_params(colors=t["ink2"], labelsize=9)
    # Plain numbers on both major and minor ticks. Only two or three decades are
    # ever in view, so the minor ticks carry most of the information -- but left
    # to matplotlib they render as "2 x 10^2", which is noise at these magnitudes.
    plain = FuncFormatter(
        lambda v, _: f"{v:,.0f}".replace(",", " ") if v >= 1 else f"{v:g}")
    ax.xaxis.set_major_locator(LogLocator(base=10, numticks=12))
    ax.xaxis.set_major_formatter(plain)
    ax.xaxis.set_minor_locator(LogLocator(base=10, subs=(2.0, 3.0, 5.0), numticks=12))
    ax.xaxis.set_minor_formatter(plain)
    ax.tick_params(axis="x", which="minor", labelsize=8)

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


def draw_paired_speed(csv_path, outdir, mode, target_mbs=1000.0, base="enwik8"):
    """Same codec, two corpora: does it decode faster where it compresses better?

    A first attempt plotted ratio against decode speed within each corpus and
    titled it "throughput rises with ratio". The data does not say that: inside
    one corpus the two are uncorrelated, because a codec's speed there is set by
    its own design, not by the file. The real effect is *paired* -- take one
    codec and move it to more redundant data, and it speeds up, because an LZ
    decoder pays per literal byte and comparatively little per match, so a higher
    ratio means more of the output arrives as cheap match copies.

    So this is the paired comparison, with a y = x reference: every point above
    the diagonal is a codec that decodes faster on the more redundant corpus.
    One series per panel, so no legend and no categorical-colour cap.
    """
    import collections
    by = collections.defaultdict(dict)
    with open(csv_path, newline="") as fh:
        for r in csv.DictReader(fh):
            if (r["codec"] == "memcpy" or r["roundtrip"] != "OK"
                    or r["source"] != "lzbench" or str(r["block_kib"]) != "0"):
                continue
            try:
                by[r["file"]][r["config"]] = (float(r["ratio"]),
                                              float(r["dspeed_mbs"]))
            except ValueError:
                continue
    if base not in by:
        return None, []
    # Only the named corpora take part: the 10 MiB ceiling samples share no
    # configuration list with the full streams, and pairing them would compare
    # different measurements as if they were the same one.
    others = [f for f in FILE_LABEL if f in by and f != base
              and len(set(by[base]) & set(by[f])) >= 10]
    if not others:
        return None, []

    t = THEME[mode]
    n = len(others)
    fig, axes = plt.subplots(1, n, figsize=(max(4.9 * n, 8.6), 4.6), dpi=170,
                             squeeze=False)
    fig.patch.set_facecolor(t["surface"])
    stats = []
    for i, other in enumerate(others):
        ax = axes[0][i]; ax.set_facecolor(t["surface"])
        shared = sorted(set(by[base]) & set(by[other]))
        xs = [by[base][c][1] for c in shared]
        ys = [by[other][c][1] for c in shared]
        faster = sum(1 for x, y in zip(xs, ys) if y > x)
        speedups = sorted(y / x for x, y in zip(xs, ys) if x > 0)
        med = speedups[len(speedups) // 2] if speedups else float("nan")
        stats.append(dict(base=base, other=other, n=len(shared), faster=faster,
                          median_speedup=med,
                          base_median_ratio=sorted(v[0] for v in by[base].values())[len(by[base]) // 2],
                          other_median_ratio=sorted(v[0] for v in by[other].values())[len(by[other]) // 2]))
        lim = max(xs + ys) * 1.08
        ax.plot([0, lim], [0, lim], color=t["ink3"], lw=1.4, ls=(0, (5, 3)), zorder=2)
        ax.annotate("equal speed", xy=(lim * 0.62, lim * 0.62), xytext=(4, -14),
                    textcoords="offset points", color=t["ink2"], fontsize=8,
                    rotation=45, rotation_mode="anchor")
        ax.scatter(xs, ys, s=42, c=t["s1"], edgecolors=t["surface"],
                   linewidths=1.6, zorder=3, alpha=0.9)
        ax.set_xlim(0, lim); ax.set_ylim(0, lim)
        ax.grid(True, color=t["grid"], lw=0.7, zorder=0)
        for sp in ax.spines.values():
            sp.set_color(t["grid"])
        ax.set_xlabel(f"decode MB/s on {base}", color=t["ink2"], fontsize=9)
        ax.set_ylabel(f"decode MB/s on {other}", color=t["ink2"], fontsize=9)
        ax.set_title(f"{FILE_LABEL.get(other, other)}\n"
                     f"{faster} of {len(shared)} codecs faster · median {med:.2f}x",
                     color=t["ink"], fontsize=10, loc="left", pad=8)
        ax.tick_params(colors=t["ink2"], labelsize=8)
    fig.suptitle("The same codec decodes faster on data it compresses better",
                 color=t["ink"], fontsize=12, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    out = pathlib.Path(outdir) / f"paired_decode_speed_{mode}.png"
    fig.savefig(out, facecolor=t["surface"])
    plt.close(fig)
    return out, stats


def draw_prefilter(csv_path, outdir, mode, target_mbs=1000.0):
    """Pre-filtered against unfiltered, scored on end-to-end decode.

    The x axis is the pair's throughput -- codec decode and inverse filter in
    series -- because that is the figure the target applies to. Plotting the
    codec's own decode speed would flatter every filtered point by exactly the
    cost the decoder actually pays.

    Two categories only, so the all-pairs colour cap is not in play: with and
    without a filter.
    """
    import collections
    path = pathlib.Path(csv_path)
    if not path.exists():
        return None
    by = collections.defaultdict(list)
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            try:
                by[r["file"]].append(dict(
                    filt=r["filter"], codec=r["codec"],
                    ratio=float(r["ratio_vs_original"]),
                    e2e=float(r["e2e_dspeed_mbs"])))
            except ValueError:
                continue
    names = [f for f in by if any(x["filt"] != "none" for x in by[f])]
    if not names:
        return None
    t = THEME[mode]
    n = len(names)
    fig, axes = plt.subplots(1, n, figsize=(max(5.2 * n, 8.6), 4.8), dpi=170,
                             squeeze=False)
    fig.patch.set_facecolor(t["surface"])
    for i, fname in enumerate(names):
        ax = axes[0][i]; ax.set_facecolor(t["surface"])
        pts = by[fname]
        raw = [p for p in pts if p["filt"] == "none"]
        filt = [p for p in pts if p["filt"] != "none"]
        ax.set_xscale("log")
        ax.axvline(target_mbs, color=t["ink3"], lw=1.5, ls=(0, (5, 3)), zorder=2)
        ax.annotate(f"{target_mbs:,.0f} MB/s".replace(",", " "),
                    xy=(target_mbs, 1.0), xycoords=("data", "axes fraction"),
                    xytext=(5, -12), textcoords="offset points",
                    color=t["ink2"], fontsize=8, rotation=90, va="top")
        ax.scatter([p["e2e"] for p in raw], [p["ratio"] for p in raw], s=52,
                   c=t["s1"], edgecolors=t["surface"], linewidths=2, zorder=3,
                   label="no pre-filter")
        ax.scatter([p["e2e"] for p in filt], [p["ratio"] for p in filt], s=52,
                   c=t["s2"], marker="D", edgecolors=t["surface"], linewidths=2,
                   zorder=4, label="with pre-filter")
        # label only what a reader would act on: the best ratio that still clears
        # the target, and the best ratio overall
        ok = [p for p in pts if p["e2e"] >= target_mbs]
        marks = []
        if ok:
            marks.append(max(ok, key=lambda p: p["ratio"]))
        top = max(pts, key=lambda p: p["ratio"])
        if top not in marks:
            marks.append(top)
        for p in marks:
            lab = (short_label(p["codec"]) if p["filt"] == "none"
                   else f"{p['filt']} + {short_label(p['codec'])}")
            ax.annotate(lab, xy=(p["e2e"], p["ratio"]), xytext=(7, 5),
                        textcoords="offset points", fontsize=8.2, color=t["ink"],
                        zorder=6)
        ax.grid(True, which="both", color=t["grid"], lw=0.7, zorder=0)
        for sp in ax.spines.values():
            sp.set_color(t["grid"])
        ax.set_title(FILE_LABEL.get(fname, fname), color=t["ink"], fontsize=10,
                     loc="left", pad=8)
        ax.set_xlabel("end-to-end decode MB/s (codec + inverse filter)",
                      color=t["ink2"], fontsize=9)
        if i == 0:
            ax.set_ylabel("compression ratio", color=t["ink2"], fontsize=9)
        ax.tick_params(colors=t["ink2"], labelsize=8)
        ax.xaxis.set_major_formatter(FuncFormatter(
            lambda v, _: f"{v:,.0f}".replace(",", " ") if v >= 1 else f"{v:g}"))
        ax.xaxis.set_minor_formatter(FuncFormatter(lambda v, _: ""))
        lo, hi = ax.get_xlim(); ax.set_xlim(lo, hi * 1.5)
        leg = ax.legend(loc="lower left", frameon=True, fontsize=8.5)
        leg.get_frame().set_facecolor(t["surface"])
        leg.get_frame().set_edgecolor(t["grid"])
        for txt in leg.get_texts():
            txt.set_color(t["ink2"])
    # The title has to survive all three panels. An earlier one claimed the
    # filter wins on both axes, which is true of the image and false of the star
    # catalogue -- where the unfiltered points sit above the filtered ones.
    fig.suptitle("A pre-filter can win on both axes, or lose on both — "
                 "which one is a property of the data",
                 color=t["ink"], fontsize=12, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    out = pathlib.Path(outdir) / f"prefilter_{mode}.png"
    fig.savefig(out, facecolor=t["surface"])
    plt.close(fig)
    return out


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

    stats = []
    for mode in ("light", "dark"):
        out, stats = draw_paired_speed(args.csv, outdir, mode, args.target_mbs)
        if out:
            print(f"paired decode speed -> {outdir.name}/{out.name}")
    for mode in ("light", "dark"):
        out = draw_prefilter(ROOT / "results/prefilter_fast.csv", outdir, mode,
                             args.target_mbs)
        if out:
            print(f"pre-filter comparison -> {outdir.name}/{out.name}")

    if stats:
        import json
        (pathlib.Path(args.outdir).parent.parent / "results"
         / "paired_speed_stats.json").write_text(json.dumps(stats, indent=2))
        for st in stats:
            print(f"  {st['other']}: {st['faster']}/{st['n']} codecs faster than on "
                  f"{st['base']}, median {st['median_speedup']:.2f}x "
                  f"(median ratio {st['base_median_ratio']:.2f} -> "
                  f"{st['other_median_ratio']:.2f})")
