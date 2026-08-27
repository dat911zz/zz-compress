#!/usr/bin/env python3
"""Turn the measurements into a configuration a reader can actually run.

A codec name from a benchmark table is not a recommendation. What is needed is
the command, the flags that hold the decoder inside the budget, and an honest
note about whether the thing has a maintained format at all -- several of the
codecs sitting on the frontier are research or pre-1.0 code with no framing
format, and quietly naming them alongside zstd would misrepresent the risk.
"""
import argparse, csv, collections, pathlib, re

ROOT = pathlib.Path(__file__).resolve().parent.parent
RES = ROOT / "results"

# lzbench codec name -> (how to run it, maturity note)
# Only families with a real command line get one; the rest say so.
RUNNABLE = {
    "zstd": ("zstd -{lvl} -T1 {win}-c < in > out   /   zstd -dc < in > out",
             "stable format, widely deployed"),
    "lz4": ("lz4 -c < in > out   /   lz4 -dc < in > out",
            "stable format, widely deployed"),
    "lz4hc": ("lz4 -{lvl} -c < in > out   /   lz4 -dc < in > out",
              "stable format, widely deployed"),
    "lz4fast": ("lz4 --fast={lvl} -c < in > out   /   lz4 -dc < in > out",
                "stable format, widely deployed"),
    "brotli": ("brotli -q {lvl} -w {wlog} -c < in > out   /   brotli -dc < in > out",
               "stable format, shipped in every browser"),
    "xz": ("xz -T1 -c --lzma2=preset={lvl}e,dict={dict} < in > out   /   xz -dc -T1 < in > out",
           "stable format, widely deployed"),
    "libdeflate": ("libdeflate-gzip -{lvl} (or libdeflate's API); output is plain DEFLATE",
                   "output is standard DEFLATE — any gzip/zlib reader decodes it"),
    "zlib": ("gzip -{lvl} -c < in > out   /   gzip -dc < in > out",
             "stable format, universal"),
    "zlib-ng": ("drop-in zlib replacement; output is standard DEFLATE",
                "output is standard DEFLATE — any gzip/zlib reader decodes it"),
    "bzip2": ("bzip2 -{lvl} -c < in > out   /   bzip2 -dc < in > out",
              "stable format"),
}
NO_CLI = {
    "lzsse2": "research code (2019), no framing format, SSE4.1-specific — not deployable as-is",
    "lzsse4": "research code (2019), no framing format, SSE4.1-specific — not deployable as-is",
    "lzsse8": "research code (2019), no framing format, SSE4.1-specific — not deployable as-is",
    "zxc": "pre-1.0 library, no CLI here — promising, but pin a version and re-measure",
    "misa77": "pre-1.0 library, no CLI here; needs blocking before its decoder footprint is bounded",
    "lizard": "library with a CLI upstream, format stable since 2.0 but little deployed",
    "lzav": "pre-1.0 library, no CLI here",
    "density": "library, no CLI here",
    "aceapex": "pre-1.0 library, no CLI here",
    "lzo1x": "widely deployed as a library (kernel, initramfs); no standard container format",
    "snappy": "widely deployed as a library; framing format exists but is uncommon on disk",
    "lzfse": "Apple platform library",
    "quicklz": "unmaintained",
    "yappy": "research code",
    "tamp": "microcontroller codec",
    "openzl": "pre-1.0 (0.2.x); structure-aware, worth watching",
}


def md(headers, body, align):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(align) + "|"]
    out += ["| " + " | ".join(str(x) for x in r) + " |" for r in body]
    return "\n".join(out)


def load(path=RES / "all_results.csv"):
    rows = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            if r["codec"] == "memcpy" or r["roundtrip"] != "OK":
                continue
            if r["source"] != "lzbench":
                continue          # CLI timings are whole-process, a different scale
            if r.get("threads", "1") not in ("1", 1, ""):
                continue          # multi-thread rows are aggregate, not per-core
            try:
                r["_ratio"] = float(r["ratio"]); r["_d"] = float(r["dspeed_mbs"])
                r["_c"] = float(r["cspeed_mbs"])
            except ValueError:
                continue
            rows.append(r)
    return rows


def command_for(row):
    fam = row["codec"]
    lvl = row["level"] or ""
    cfg = row["config"]
    if fam in RUNNABLE:
        tmpl, note = RUNNABLE[fam]
        win = ""
        wlog = 22
        dic = "8MiB"
        m = re.search(r"-d(\d+)", cfg)
        if m:
            wlog = int(m.group(1))
            if fam == "zstd":
                win = f"--zstd=wlog={wlog} "
            if fam == "xz":
                dic = f"{1 << (wlog - 20)}MiB"
        if fam == "zstd" and "--long" in cfg:
            # --long sets the window AND enables long-distance matching; on the
            # event log that is worth more than several encoder levels, so the
            # flag has to survive into the command rather than be flattened to
            # a window size
            win = f"--long={wlog} "
        return tmpl.format(lvl=lvl or "6", win=win, wlog=wlog, dict=dic), note
    return "—", NO_CLI.get(fam, "not established")


def recommend(rows, fname, target, budget_only=True):
    rs = [r for r in rows if r["file"] == fname]
    if budget_only:
        rs = [r for r in rs if r["within_budget"] == "yes"]
    if not rs:
        return None
    fast = [r for r in rs if r["_d"] >= target]
    out = {}
    if fast:
        out["at_target"] = max(fast, key=lambda r: r["_ratio"])
        deployable = [r for r in fast if r["codec"] in RUNNABLE]
        if deployable:
            out["at_target_deployable"] = max(deployable, key=lambda r: r["_ratio"])
    out["any_speed"] = max(rs, key=lambda r: r["_ratio"])
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--target-mbs", type=float, default=1000.0)
    ap.add_argument("--out", default=str(ROOT / "report/recommendations.md"))
    args = ap.parse_args()
    rows = load()
    files = [f for f in ("gharchive.ndjson", "power.csv", "enwik8", "silesia.tar")
             if any(r["file"] == f for r in rows)]
    parts = ["<!-- generated by bench/recommend.py; do not edit by hand -->",
             "\n## Recommended configurations\n",
             f"_Within a 16 MiB decoder window, at a {args.target_mbs:,.0f} MB/s "
             f"per-core decode floor. Source: `results/all_results.csv`._\n".replace(",", " ")]
    for fname in files:
        rec = recommend(rows, fname, args.target_mbs)
        if not rec:
            continue
        parts.append(f"\n### {fname}\n")
        body = []
        for key, label in (("at_target", "best ratio at the target"),
                           ("at_target_deployable",
                            "best ratio at the target, stable format only"),
                           ("any_speed", "best ratio at any speed")):
            r = rec.get(key)
            if not r:
                continue
            cmd, note = command_for(r)
            body.append([label, f"`{r['config']}`", f"{r['_ratio']:.3f}",
                         f"{r['_d']:,.0f}".replace(",", " "), note])
        parts.append(md(["what", "configuration", "ratio", "decode MB/s",
                         "format maturity"], body,
                        ["---", "---", "--:", "--:", "---"]))
        for key in ("at_target_deployable", "at_target", "any_speed"):
            r = rec.get(key)
            if r:
                cmd, _ = command_for(r)
                if cmd != "—":
                    parts.append(f"\n```\n{cmd}\n```\n")
                    break
    text = "\n".join(parts) + "\n"
    pathlib.Path(args.out).write_text(text)
    print(f"wrote {args.out}")
    print(text[:1400])
