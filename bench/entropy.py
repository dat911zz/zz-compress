#!/usr/bin/env python3
"""Empirical order-k byte entropy, with the model cost made explicit.

READ THIS BEFORE QUOTING ANY NUMBER THIS PRODUCES.

Order-k byte entropy is NOT a lower bound on compressed size. It is the rate
achievable by one particular, rather weak, model class: a finite-order Markov
model over bytes. Real compressors are not restricted to that class -- an LZ
coder can point at a repetition a hundred megabytes back, and no order-3 context
model can represent that at all. So a codec beating these figures is not an
error, and in this study several do, by a wide margin: on the GitHub event log
zstd reaches 14.5 against an order-3 MDL figure of 5.1.

What these numbers are good for is the opposite reading. When a codec sits far
BELOW the order-k figure, it is leaving local, short-range structure on the
table. When it sits far ABOVE, the data has long-range structure that no
small-context model would find -- which is itself worth knowing, because it says
window size and match reach matter more than a stronger symbol model would.

The actual ceiling in this study comes from running strong context-mixing coders
(bench/bench_lzbench.sh TIER=ceiling / TIER=zpaq), not from anything here.

Plug-in conditional entropy is biased *downwards*: with 100 MB of data and a
4.3-billion-cell order-3 table, most contexts are seen a handful of times and
the estimate flatters itself. Reporting it alone would invent headroom that no
decoder can reach. So for every order we also report

  * the number of contexts actually observed,
  * the free-parameter count of the model,
  * an MDL/BIC-corrected bound  H_k + (params/2)*log2(N)/N  bits per byte,

which is what a coder would pay if it had to transmit the model too. Both are
still only *estimates of a bound*, not achievable rates -- the real empirical
ceiling in this study comes from running strong context-mixing coders
(bench/bench_lzbench.sh TIER=ceiling / TIER=zpaq).
"""
import sys, json, math, pathlib
import numpy as np


def order0(d):
    c = np.bincount(d, minlength=256).astype(np.float64)
    n = c.sum()
    p = c[c > 0] / n
    return float(-(p * np.log2(p)).sum()), int((c > 0).sum()), 1


def order_k(d, k):
    """H(X_i | X_{i-k..i-1}) in bits/byte, plus observed-context count."""
    n = len(d)
    if n <= k:
        return float("nan"), 0, 0
    # joint = ctx bytes (most significant) followed by the symbol
    joint = np.zeros(n - k, dtype=np.uint64)
    for j in range(k + 1):
        joint = (joint << np.uint64(8)) | d[j: n - k + j].astype(np.uint64)
    ctx = joint >> np.uint64(8)

    if k <= 2:  # joint fits in <= 24 bits -> direct histogram is fastest
        jc = np.bincount(joint.astype(np.int64), minlength=1 << (8 * (k + 1)))
        cc = np.bincount(ctx.astype(np.int64), minlength=1 << (8 * k))
        jc = jc[jc > 0].astype(np.float64)
        ctx_seen = int((cc > 0).sum())
        cc_pos = cc[cc > 0].astype(np.float64)
    else:       # fall back to sorting; the table would be too sparse to allocate
        _, jc = np.unique(joint, return_counts=True)
        _, cc = np.unique(ctx, return_counts=True)
        jc = jc.astype(np.float64)
        cc_pos = cc.astype(np.float64)
        ctx_seen = len(cc)

    joint_seen = len(jc)
    tot = jc.sum()
    # H = (sum n_joint*log2 n_joint  is not needed directly; use the identity
    #      H(X|C) = H(joint) - H(ctx) computed from raw counts)
    h_joint = math.log2(tot) - float((jc * np.log2(jc)).sum()) / tot
    h_ctx = math.log2(tot) - float((cc_pos * np.log2(cc_pos)).sum()) / tot
    return h_joint - h_ctx, ctx_seen, joint_seen


def analyse(path, max_order=3, cap=None):
    raw = pathlib.Path(path).read_bytes()
    if cap:
        raw = raw[:cap]
    d = np.frombuffer(raw, dtype=np.uint8)
    n = len(d)
    del raw
    rows = []
    h0, alphabet, _ = order0(d)
    rows.append(dict(order=0, entropy_bpb=h0, contexts_seen=1,
                     params_obs=alphabet - 1, params_full=alphabet - 1))
    for k in range(1, max_order + 1):
        hk, seen, joint_seen = order_k(d, k)
        rows.append(dict(order=k, entropy_bpb=hk, contexts_seen=seen,
                         # only transitions actually observed need describing ...
                         params_obs=max(joint_seen - seen, 0),
                         # ... while the full model class would charge this much
                         params_full=seen * (alphabet - 1)))
    for r in rows:
        r["model_cost_bpb"] = r["params_obs"] / 2 * math.log2(n) / n
        r["model_cost_full_bpb"] = r["params_full"] / 2 * math.log2(n) / n
        r["mdl_bound_bpb"] = r["entropy_bpb"] + r["model_cost_bpb"]
        r["naive_ratio"] = 8.0 / r["entropy_bpb"] if r["entropy_bpb"] > 0 else float("inf")
        r["mdl_ratio"] = 8.0 / r["mdl_bound_bpb"] if r["mdl_bound_bpb"] > 0 else float("inf")
    return dict(file=pathlib.Path(path).name, bytes=n,
                alphabet_used=alphabet, orders=rows)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--max-order", type=int, default=3)
    ap.add_argument("--cap-mb", type=int, default=0,
                    help="analyse only the first N MiB of each file")
    ap.add_argument("--csv", default="")
    args = ap.parse_args()

    cap = args.cap_mb * 1024 * 1024 if args.cap_mb else None
    out, lines = [], ["file,bytes,order,entropy_bpb,contexts_seen,params_obs,"
                      "params_full,model_cost_bpb,model_cost_full_bpb,"
                      "mdl_bound_bpb,naive_ratio,mdl_ratio"]
    for f in args.files:
        res = analyse(f, args.max_order, cap)
        out.append(res)
        print(f"\n{res['file']}  ({res['bytes']:,} bytes, "
              f"{res['alphabet_used']} distinct byte values)")
        print(f"  {'order':>5} {'H_k bpb':>9} {'contexts':>12} {'model bpb':>10} "
              f"{'MDL bpb':>9} {'naive x':>8} {'MDL x':>7}")
        for r in res["orders"]:
            print(f"  {r['order']:>5} {r['entropy_bpb']:>9.4f} "
                  f"{r['contexts_seen']:>12,} {r['model_cost_bpb']:>10.4f} "
                  f"{r['mdl_bound_bpb']:>9.4f} {r['naive_ratio']:>8.3f} "
                  f"{r['mdl_ratio']:>7.3f}")
            lines.append(",".join(str(x) for x in [
                res["file"], res["bytes"], r["order"], f"{r['entropy_bpb']:.6f}",
                r["contexts_seen"], r["params_obs"], r["params_full"],
                f"{r['model_cost_bpb']:.6f}", f"{r['model_cost_full_bpb']:.6f}",
                f"{r['mdl_bound_bpb']:.6f}", f"{r['naive_ratio']:.4f}",
                f"{r['mdl_ratio']:.4f}"]))
    if args.csv:
        pathlib.Path(args.csv).write_text("\n".join(lines) + "\n")
        print(f"\nwrote {args.csv}")
