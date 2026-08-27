#!/usr/bin/env python3
"""Render the report's tables straight from results/, so no number is retyped.

Every table prints the results file it was built from. If a table is empty the
reason is printed rather than the row being dropped silently.
"""
import argparse, csv, math, pathlib, collections, re

ROOT = pathlib.Path(__file__).resolve().parent.parent
RES = ROOT / "results"

FILE_LABEL = {
    "enwik8": "enwik8 (Wikipedia XML)",
    "gharchive.ndjson": "gharchive.ndjson (GitHub event log)",
    "power.csv": "power.csv (numeric time-series)",
    "silesia.tar": "silesia.tar (mixed corpus)",
}


def rows(path=RES / "all_results.csv", keep_failed=False, source="lzbench"):
    """Rows for ranking. Defaults to the in-memory measurements only.

    The CLI harness times whole processes on tmpfs and the in-memory harness
    times the codec alone; the two are not on the same scale, and ranking across
    both would let a configuration qualify for a speed floor on whichever number
    happened to flatter it. Pass source=None to get everything -- the
    verification table wants the CLI rows and nothing else does.
    """
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            if r["codec"] == "memcpy":
                continue
            if source and r["source"] != source:
                continue
            # multi-thread rows are aggregate throughput, not per-core
            if r.get("threads", "1") not in ("1", 1, ""):
                continue
            if not keep_failed and r["roundtrip"] != "OK":
                continue
            try:
                r["_ratio"] = float(r["ratio"]); r["_d"] = float(r["dspeed_mbs"])
                r["_c"] = float(r["cspeed_mbs"])
            except (ValueError, KeyError):
                continue
            # a zero decode speed is exactly how a failed configuration presents,
            # so it must survive when the caller asked for the failures
            if r["_d"] <= 0 and not keep_failed:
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


def t_speed_tiers(all_rows, tiers=(2000, 1500, 1000, 700, 400, 200, 0)):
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


def t_floor_cost(all_rows, target=1000.0):
    """What the decode floor costs, per corpus — the headline answer.

    Generated rather than written into the report by hand: this table moved
    materially once higher zstd levels entered the measurement, and a hand-typed
    version would have gone stale without anything catching it.
    """
    body = []
    for fname in [f for f in FILE_LABEL if any(r["file"] == f for r in all_rows)]:
        rs = [r for r in all_rows
              if r["file"] == fname and r["within_budget"] == "yes"]
        if not rs:
            continue
        fast = [r for r in rs if r["_d"] >= target]
        if not fast:
            body.append([FILE_LABEL[fname], "— none —", "—", "—", "—", "—", "—"])
            continue
        bf = max(fast, key=lambda r: r["_ratio"])
        ba = max(rs, key=lambda r: r["_ratio"])
        body.append([FILE_LABEL[fname],
                     f"`{short(bf['config'])}`", f"{bf['_ratio']:.3f}",
                     f"{bf['_d']:,.0f}".replace(",", " "),
                     f"`{short(ba['config'])}`", f"{ba['_ratio']:.3f}",
                     ("**free**" if ba["_ratio"] <= bf["_ratio"] * 1.001
                      else f"**{100*(bf['_ratio']/ba['_ratio']-1):+.0f}%**")])
    return md(["corpus", f"best at ≥ {target:,.0f} MB/s".replace(",", " "), "ratio",
               "its decode MB/s", "best at any speed", "ratio", "cost of the floor"],
              body, ["---", "---", "--:", "--:", "---", "--:", "--:"])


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
        body.append([fname, f"`{short(bi['config'])}`", f"{bi['_ratio']:.3f}",
                     f"`{short(bo['config'])}`", f"{bo['_ratio']:.3f}",
                     f"{100*(bo['_ratio']/bi['_ratio']-1):+.1f}%"])
    if not body:
        return ("_No configuration exceeding the budget has been measured yet, so "
                "there is nothing to compare against. An empty table here means "
                "the over-budget references have not run, not that breaking the "
                "budget buys nothing._")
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




def t_prefilter(path=RES / "prefilter_fast.csv"):
    """Pre-filters paired with fast codecs, ranked on end-to-end decode."""
    if not path.exists():
        return "_(results/prefilter_fast.csv not present)_"
    by = collections.defaultdict(list)
    for r in csv.DictReader(open(path, newline="")):
        by[r["file"]].append(r)
    out = []
    for fname, rs in by.items():
        base = {r["codec"]: r for r in rs if r["filter"] == "none"}
        body = []
        for r in sorted(rs, key=lambda x: -float(x["ratio_vs_original"])):
            if r["filter"] == "none":
                continue
            b = base.get(r["codec"])
            gain = (f"{100*(float(r['ratio_vs_original'])/float(b['ratio_vs_original'])-1):+.0f}%"
                    if b else "—")
            body.append([f"`{r['filter']}`", f"`{r['codec']}`",
                         f"{float(r['ratio_vs_original']):.3f}",
                         f"{float(b['ratio_vs_original']):.3f}" if b else "—", gain,
                         f"{float(r['codec_dspeed_mbs']):,.0f}".replace(",", " "),
                         f"{float(r['inv_speed_mbs']):,.0f}".replace(",", " ") if r["inv_speed_mbs"] else "—",
                         f"**{float(r['e2e_dspeed_mbs']):,.0f}**".replace(",", " "),
                         "yes" if r["meets_1gbs"] == "yes" else "no"])
        if body:
            out.append((fname, md(
                ["filter", "codec", "ratio", "ratio unfiltered", "gain",
                 "codec decode", "inverse", "end-to-end decode", "≥ 1 GB/s"],
                body, ["---", "---", "--:", "--:", "--:", "--:", "--:", "--:", ":-:"])))
    return out


def t_preprocess(path=RES / "preprocess.csv"):
    """Pre-filters against the strong CLI codecs, as a shell pipeline.

    Reported separately from the in-memory results because it answers a different
    question. Every stage here reads its input and writes its output, which a
    decoder applying an inverse filter to a buffer it already holds does not do,
    so these figures charge the pipeline for I/O the real thing never performs.
    The ratios are unaffected by that and are the highest in the study for the
    corpora it covers.
    """
    if not path.exists():
        return "_(results/preprocess.csv not present)_"
    import collections as _c
    by = _c.defaultdict(dict)
    for r in csv.DictReader(open(path, newline="")):
        by[(r["file"], r["codec_label"])][r["filter"]] = r
    body = []
    for (fname, codec), d in sorted(by.items()):
        base = d.get("-")
        for filt, r in sorted(d.items()):
            if filt == "-" or not base:
                continue
            b = float(base["ratio"]); v = float(r["ratio"])
            body.append([fname, f"`{filt}`", f"`{codec}`", f"{b:.3f}",
                         f"**{v:.3f}**", f"{100*(v/b-1):+.0f}%",
                         f"{float(base['e2e_dspeed_mbs']):,.0f}".replace(",", " "),
                         f"{float(r['e2e_dspeed_mbs']):,.0f}".replace(",", " "),
                         r["roundtrip"]])
    if not body:
        return "_(no filtered/unfiltered pairs in results/preprocess.csv)_"
    return md(["file", "filter", "codec", "ratio unfiltered", "ratio filtered",
               "gain", "pipeline MB/s unfiltered", "pipeline MB/s filtered",
               "round trip"],
              body, ["---", "---", "---", "--:", "--:", "--:", "--:", "--:", ":-:"])


def t_dictionary(path=RES / "dictionary.csv"):
    """Where a trained dictionary starts to earn its keep, by block size."""
    if not path.exists():
        return "_(results/dictionary.csv not present)_"
    rows = list(csv.DictReader(open(path, newline="")))
    out = []
    for fname in sorted({r["file"] for r in rows}):
        body = []
        for bkib in sorted({int(r["block_kib"]) for r in rows if r["file"] == fname},
                           reverse=True):
            for level in sorted({int(r["level"]) for r in rows if r["file"] == fname}):
                sel = [r for r in rows if r["file"] == fname
                       and int(r["block_kib"]) == bkib and int(r["level"]) == level]
                if not sel:
                    continue
                none = next((r for r in sel if r["trainer"] == "none"), None)
                for r in sorted(sel, key=lambda x: (x["trainer"], int(x["dict_target_kib"]))):
                    if r["trainer"] == "none":
                        continue
                    gain = (f"{100*(float(r['ratio_excl_dict'])/float(none['ratio_excl_dict'])-1):+.1f}%"
                            if none else "—")
                    be = r.get("break_even_bytes", "")
                    be = (f"{int(be)/1e6:.2f} MB" if be.isdigit() else (be or "—"))
                    body.append([f"{bkib} KiB", f"-{level}",
                                 f"{r['trainer']} {r['dict_target_kib']}K",
                                 f"{int(r['dict_bytes']):,}".replace(",", " "),
                                 f"{float(none['ratio_excl_dict']):.3f}" if none else "—",
                                 f"**{float(r['ratio_excl_dict']):.3f}**", gain, be,
                                 r["roundtrip"]])
        if body:
            out.append((fname, md(
                ["block", "level", "dictionary", "dict bytes", "ratio without",
                 "ratio with", "gain", "break-even stream", "round trip"],
                body, ["--:", "--:", "---", "--:", "--:", "--:", "--:", "--:", ":-:"])))
    return out


def t_ceiling(all_rows, target=1000.0):
    """How much ratio the speed and memory budgets leave on the table.

    Both sides are read off the SAME 10 MiB sample. Ratio depends on input size,
    so pairing a ceiling measured on 10 MiB with a frontier measured on 100 MiB
    would inflate the apparent gap; `silesia-*` members are excluded explicitly
    rather than by prefix, since they would otherwise be folded into silesia.
    """
    body = []
    for fname in sorted({r["file"] for r in all_rows if r["file"].endswith(".10m")}):
        rs = [r for r in all_rows if r["file"] == fname]
        if not rs:
            continue
        best = max(rs, key=lambda r: r["_ratio"])
        stem = fname[:-4]
        fast = [r for r in rs if r["within_budget"] == "yes" and r["_d"] >= target]
        anyspeed = [r for r in rs if r["within_budget"] == "yes"]
        f1 = max(fast, key=lambda r: r["_ratio"]) if fast else None
        fa = max(anyspeed, key=lambda r: r["_ratio"]) if anyspeed else None
        body.append([
            f"{stem} (10 MiB)",
            f"`{short(best['config'])}`", f"{best['_ratio']:.3f}",
            f"{best['_d']:,.2f}".replace(",", " "),
            f"`{short(f1['config'])}`" if f1 else "—",
            f"{f1['_ratio']:.3f}" if f1 else "—",
            f"**{f1['_ratio']/best['_ratio']*100:.0f}%**" if f1 else "—",
            f"{f1['_d']/best['_d']:,.0f}x".replace(",", " ") if f1 else "—",
        ])
    return md(["corpus", "strongest coder measured", "its ratio", "its decode MB/s",
               "best at ≥ 1 GB/s", "ratio", "% of ceiling", "decode speed-up"],
              body, ["---", "---", "--:", "--:", "---", "--:", "--:", "--:"])


def t_threads(pattern="lzbench_mt_T*.csv"):
    """Aggregate throughput when independent blocks are decoded in parallel."""
    files = sorted(RES.glob(pattern))
    if not files:
        return "_(no results/lzbench_mt_T*.csv present)_"
    data = collections.defaultdict(dict)
    for p in files:
        T = int(re.search(r"_T(\d+)", p.stem).group(1))
        for r in csv.DictReader(open(p, newline="")):
            if not r.get("Compressor name") or r["Compressor name"] == "memcpy":
                continue
            try:
                float(r["Decompression speed"])
            except (TypeError, ValueError):
                continue
            f = pathlib.Path(r["Filename"]).name
            data[(f, r["Compressor name"])][T] = float(r["Decompression speed"])
    Ts = sorted({T for v in data.values() for T in v})
    if len(Ts) < 2:
        return ("_Not enough thread counts measured yet to compare — an empty "
                "table here means the multi-thread stage has not finished, not "
                "that parallel decode does not scale._")
    body = []
    for (f, codec), v in sorted(data.items()):
        if len(v) < len(Ts):
            continue
        row = [f, f"`{codec}`"] + [f"{v[T]:,.0f}".replace(",", " ") for T in Ts]
        row.append(f"{v[Ts[-1]]/v[Ts[0]]:.2f}x")
        body.append(row)
    return md(["file", "codec"] + [f"{T} thread{'s' if T > 1 else ''} MB/s" for T in Ts]
              + [f"scaling {Ts[0]}→{Ts[-1]}"],
              body, ["---", "---"] + ["--:"] * (len(Ts) + 1))


def t_parallel(path=RES / "parallel_decode.csv"):
    """Whole-machine decode throughput with N blocks decoded at once."""
    if not path.exists():
        return ("_(results/parallel_decode.csv not present — run "
                "bench/parallel_decode.sh)_")
    import collections as _c
    data = _c.defaultdict(dict)
    for r in csv.DictReader(open(path, newline="")):
        if r["roundtrip"] != "OK":
            continue
        data[(r["file"], r["level"], r["blocks"])][int(r["threads"])] = \
            (float(r["aggregate_mbs"]), r["speedup_vs_1"])
    Ts = sorted({t for v in data.values() for t in v})
    if len(Ts) < 2:
        return "_(not enough thread counts measured)_"
    body = []
    for (fname, level, blocks), v in sorted(data.items()):
        if len(v) < len(Ts):
            continue
        row = [fname, f"zstd -{level}", blocks]
        row += [f"{v[t][0]:,.0f}".replace(",", " ") for t in Ts]
        row.append(f"**{v[Ts[-1]][1]}x**")
        body.append(row)
    if not body:
        return "_(no complete thread series in results/parallel_decode.csv)_"
    return md(["file", "level", "blocks"]
              + [f"{t} thread{'s' if t > 1 else ''} MB/s" for t in Ts]
              + [f"speed-up at {Ts[-1]}"],
              body, ["---", "---", "--:"] + ["--:"] * (len(Ts) + 1))


def t_blocksize(all_rows, target=1000.0):
    """What cutting the stream into independent blocks costs in ratio.

    Listing every codec against every block size is a data dump, not a finding.
    What a reader has to decide is the block size, so this summarises the cost
    distribution per size and names the worst case -- a median tells you what to
    expect, the worst tells you what you are risking.
    """
    rows = [r for r in all_rows if r["source"] == "lzbench"]
    whole = {(r["file"], r["config"]): r["_ratio"]
             for r in rows if int(r["block_kib"]) == 0}
    blocks = sorted({int(r["block_kib"]) for r in rows if int(r["block_kib"]) > 0},
                    reverse=True)
    if not blocks or not whole:
        return "_(no block-mode runs to compare against the whole stream)_"
    # Compare on the codecs measured at EVERY block size, otherwise the medians
    # are taken over different populations and the sizes cannot be read against
    # each other -- the broad sweep runs far more codecs than the block sweep.
    per_block = {b: {r["config"] for r in rows if int(r["block_kib"]) == b}
                 for b in blocks}
    common = set.intersection(*per_block.values()) if per_block else set()
    common &= {c for (_f, c) in whole}

    body = []
    for fname in sorted({r["file"] for r in rows if r["file"] in FILE_LABEL}):
        for b in blocks:
            # one entry per codec: the same block size is measured in more
            # than one results file, and counting both would double every codec
            seen_here = {}
            for r in rows:
                if (r["file"] != fname or int(r["block_kib"]) != b
                        or r["config"] not in common):
                    continue
                w = whole.get((fname, r["config"]))
                if w:
                    seen_here[r["config"]] = (r["_ratio"] / w - 1, r["config"])
            deltas = list(seen_here.values())
            if not deltas:
                continue
            deltas.sort()
            med = deltas[len(deltas) // 2][0]
            worst, worst_cfg = deltas[0]
            body.append([fname, f"{b} KiB", len(deltas),
                         f"{100*med:+.1f}%", f"{100*worst:+.1f}%",
                         f"`{short(worst_cfg)}`"])
    table = md(["file", "block size", "codecs compared", "median ratio change",
                "worst", "worst codec"],
               body, ["---", "--:", "--:", "--:", "--:", "---"])

    # The rows above are restricted to codecs measured at every block size, so
    # the sizes can be read against each other. Across the full set measured at
    # 16 MiB the worst case is larger and worth naming separately.
    extra = []
    for fname in sorted({r["file"] for r in rows if r["file"] in FILE_LABEL}):
        d = {}
        for r in rows:
            if r["file"] != fname or int(r["block_kib"]) != 16384:
                continue
            w = whole.get((fname, r["config"]))
            if w:
                d[r["config"]] = r["_ratio"] / w - 1
        if not d:
            continue
        cfg = min(d, key=d.get)
        extra.append([fname, len(d), f"{100*d[cfg]:+.1f}%", f"`{short(cfg)}`"])
    if extra:
        table += ("\n\nAcross every codec measured at 16 MiB blocks, not just the "
                  "ones common to all sizes:\n\n") + md(
            ["file", "codecs compared", "worst ratio change", "worst codec"],
            extra, ["---", "--:", "--:", "---"])
    return table


VER_RE = re.compile(r"^(?:\d[\w.]*|\d{4}-\d{2}-\d{2})$")


def short(config):
    parts = [t for t in config.split() if not VER_RE.match(t)]
    return " ".join(parts) if parts else config


def t_failures(all_rows):
    """Configurations excluded for failing verification, listed rather than dropped.

    A benchmark that silently omits what broke is reporting a better result than
    it measured.
    """
    bad = collections.Counter()
    for r in all_rows:
        if r["roundtrip"] != "OK":
            bad[(r["file"], r["config"], r["roundtrip"])] += 1
    lines = []
    logged = RES / "roundtrip_failures.txt"
    if logged.exists():
        seen = set()
        for line in logged.read_text().splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and parts[-1] not in seen:
                seen.add(parts[-1])
                lines.append(parts[-1])
    if not bad and not lines:
        return "_Every measured configuration verified its round trip._"
    out = []
    if bad:
        out.append(md(["file", "configuration", "why excluded"],
                      [[f, f"`{short(c)}`", why] for (f, c, why) in sorted(bad)],
                      ["---", "---", "---"]))
    if lines:
        out.append("\nMessages recorded by the benchmark itself "
                   "(`results/roundtrip_failures.txt`):\n")
        out.append("```\n" + "\n".join(sorted(set(lines))) + "\n```")
    return "\n".join(out)


def t_verification(cli_rows):
    """The end-to-end verification runs: round trip, declared window, peak RSS.

    Kept apart from every ranking table because it is a different measurement --
    whole processes on tmpfs, fork and exec included -- and mixing the two scales
    would let a configuration qualify for a speed floor on whichever number
    suited it. What this table is for is proving the configurations decode back
    to the original bytes and showing what they actually cost in memory.
    """
    if not cli_rows:
        return "_(results/baseline_cli.csv not present)_"
    body = []
    for r in sorted(cli_rows, key=lambda x: (x["file"], x["config"])):
        w = r["dec_window_bytes"]; tm = r.get("dec_total_mem_bytes", "")
        body.append([r["file"], f"`{r['config']}`", f"{r['_ratio']:.3f}",
                     f"{int(w)//1024:,} KiB".replace(",", " ") if w else "?",
                     f"{int(tm)//1024:,} KiB".replace(",", " ") if tm else "—",
                     r["within_budget"], r["roundtrip"]])
    return md(["file", "config", "ratio", "declared window",
               "format's total decoder memory", "within budget", "round trip"],
              body, ["---", "---", "--:", "--:", "--:", ":-:", ":-:"])


def t_march(path=RES / "march_native.csv"):
    """Whether rebuilding with -march=native moves the recommendation.

    Upstream lzbench builds with -O3 and no -march flag, so every primary figure
    in this study comes from a portable-baseline build. If that choice mattered,
    the recommendation would be an artefact of the build rather than of the
    codec, so it is measured rather than waved away.
    """
    if not path.exists():
        return "_(results/march_native.csv not present)_"
    data = collections.defaultdict(dict)
    for r in csv.DictReader(open(path, newline="")):
        if not r.get("Compressor name") or r["Compressor name"] == "memcpy":
            continue
        key = (pathlib.Path(r["Filename"]).name, r["Compressor name"])
        data[key][r["build"]] = float(r["Decompression speed"])
    body = []
    for (f, codec), v in sorted(data.items()):
        if "default" not in v or "native" not in v:
            continue
        body.append([f, f"`{codec}`",
                     f"{v['default']:,.0f}".replace(",", " "),
                     f"{v['native']:,.0f}".replace(",", " "),
                     f"{100*(v['native']/v['default']-1):+.1f}%"])
    if not body:
        return "_(no comparable rows in results/march_native.csv)_"
    return md(["file", "codec", "decode MB/s (-O3)", "decode MB/s (+ -march=native)",
               "change"], body, ["---", "---", "--:", "--:", "--:"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "report/tables.md"))
    args = ap.parse_args()
    all_rows = list(rows())
    all_rows_unfiltered = list(rows(keep_failed=True, source=None))
    cli_rows = list(rows(keep_failed=True, source="cli"))
    parts = ["<!-- generated by bench/tables.py; do not edit by hand -->",
             "\n## What the decode floor costs\n",
             "_source: `results/all_results.csv`, within the 16 MiB decoder budget_\n",
             t_floor_cost(all_rows),
             "\n\n## Best ratio available at each decode-speed floor\n",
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
    parts.append("\n\n## Domain pre-filters, scored on end-to-end decode\n")
    parts.append("_source: `results/prefilter_fast.csv`. End-to-end decode is the "
                 "codec and the inverse filter back to back — the figure the "
                 "throughput target applies to._\n")
    pf = t_prefilter()
    if isinstance(pf, str):
        parts.append(pf)
    else:
        for fname, table in pf:
            parts.append(f"\n### {FILE_LABEL.get(fname, fname)}\n"); parts.append(table)

    parts.append("\n\n## Pre-filters with the strong codecs, as a shell pipeline\n")
    parts.append("_source: `results/preprocess.csv`. The throughput columns here "
                 "are what a shell pipeline delivers: every stage "
                 "reads and writes, which a decoder applying an inverse filter "
                 "to a buffer it already holds does not. Read them as what a "
                 "naive implementation delivers, not as codec capability. The "
                 "ratios do not have that caveat._\n")
    parts.append(t_preprocess())

    parts.append("\n\n## Trained dictionaries, by block size\n")
    parts.append("_source: `results/dictionary.csv`. Trained on a disjoint prefix. "
                 "`break-even stream` is how much data must pass through before the "
                 "dictionary has paid for its own bytes — the figure that decides "
                 "whether to ship one, since an amortised ratio depends on how much "
                 "data happened to be measured._\n")
    dt = t_dictionary()
    if isinstance(dt, str):
        parts.append(dt)
    else:
        for fname, table in dt:
            parts.append(f"\n### {FILE_LABEL.get(fname, fname)}\n"); parts.append(table)

    parts.append("\n\n## Distance to the empirical ceiling\n")
    parts.append("_source: `results/all_results.csv`, ceiling runs on 10 MiB samples_\n")
    parts.append(t_ceiling(all_rows))

    parts.append("\n\n## Parallel decode of independent blocks\n")
    parts.append("_source: `results/parallel_decode.csv`. One process per block, "
                 "N at a time — the arrangement a real implementation would use. "
                 "These are whole-machine figures, not per-core._\n")
    parts.append(t_parallel())
    parts.append("\n\n### Why lzbench's own thread pool is not used here\n")
    parts.append("_source: `results/lzbench_mt_T*.csv`. lzbench's `-T` engages "
                 "only for codecs whose descriptor carries `BENCH_POOL_MT` "
                 "(`lzbench.cpp`: \"No support for lzbench's external thread "
                 "pool\"), and in practice it moved compression only. Its decode "
                 "figures below are flat from one thread to two — for `memcpy` as "
                 "well — which says nothing about parallel decode. They are kept "
                 "so the null result is visible rather than quietly dropped._\n")
    parts.append(t_threads())

    parts.append("\n\n## Ratio cost of independent blocks\n")
    parts.append("_source: `results/all_results.csv`. Independent blocks are what "
                 "bound the decoder's memory and allow parallel decode; this is "
                 "what they cost against compressing the stream whole._\n")
    parts.append(t_blocksize(all_rows))

    parts.append("\n\n## End-to-end verification runs\n")
    parts.append("_source: `results/baseline_cli.csv`. Whole-process wall clock on "
                 "tmpfs with SHA-256 round-trip checking. Deliberately absent from "
                 "every ranking table: these times include fork and exec and are "
                 "not on the same scale as the in-memory figures._\n")
    parts.append(t_verification(cli_rows))

    parts.append("\n\n## Configurations excluded for failing verification\n")
    parts.append(t_failures(all_rows_unfiltered))

    parts.append("\n\n## Effect of -march=native on the build\n")
    parts.append("_source: `results/march_native.csv`. Every primary figure in "
                 "this study comes from the portable `-O3` build that upstream "
                 "lzbench ships._\n")
    parts.append(t_march())

    parts.append("\n\n## Entropy bounds — plug-in / MDL-corrected, bits per byte\n")
    parts.append("_source: `results/entropy.csv`. **These are not lower bounds on "
                 "compressed size.** They are the rate achievable by a finite-order "
                 "Markov model over bytes — a model class that cannot represent a "
                 "repetition further back than k symbols. Several codecs in this "
                 "study beat them by a wide margin, which says the data has "
                 "long-range structure, not that the numbers are wrong. The "
                 "plug-in figure is biased downwards; the MDL figure charges for "
                 "the model._\n")
    parts.append(t_entropy())
    text = "\n".join(parts) + "\n"
    pathlib.Path(args.out).write_text(text)
    print(f"wrote {args.out} ({len(text.splitlines())} lines)")
