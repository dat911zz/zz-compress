# zz-compress — extreme-compression lab

A reproducible study of one question:

> For a given corpus and a hard decode constraint, what is the best compression
> ratio actually reachable, with which configuration, and how far is that from
> the empirical entropy ceiling?

The design is deliberately **asymmetric**: encoder cost is treated as free
(optimal parsing, trained dictionaries, domain preprocessing), and the decoder
is held to a fixed speed and memory budget. The goal is to locate the best point
on the ratio-vs-decode-speed Pareto frontier — not to beat Shannon.

## Constraints this run was executed under

| Parameter | Value | Set by |
|---|---|---|
| Fidelity | lossless only | user |
| Data mode | large stream (no per-record independence needed) | user |
| Decode target | ≥ 1 GB/s on one core | user |
| Decoder memory | ≤ 16 MiB | user |
| Corpus | Silesia, enwik8, real NDJSON event log, real numeric CSV | user |

The 16 MiB decoder budget is the binding constraint: it rules out `xz -9`
(64 MiB dictionary), `zstd --ultra -22` at its default 128 MiB window, and any
long-range matching beyond `--long=24`. Configurations that break the budget are
still measured, but are reported as *reference only* and never recommended.

## Reproducing

```bash
make corpus     # ~145 MB download, prepares data/corpus (100 MiB cap per stream)
make hw         # results/hardware.txt — CPU, memory, versions, compile flags
make all        # everything: sweeps, entropy, collection, figures
```

Individual stages:

```bash
make fast        # in-memory sweep, codecs that plausibly clear 1 GB/s decode
make fast-block  # same, with 16 MiB independent blocks (enforces the RAM budget
                 # for every codec by construction, and allows parallel decode)
make effort      # expensive encoders paired with quick decoders
make ceiling     # high-ratio references — how much is left on the table
make zpaq        # context-mixing empirical ceiling on 10 MiB samples
make cli         # end-to-end CLI runs: SHA-256 roundtrip, peak RSS, real window
make entropy     # order-0..3 entropy with model cost made explicit
make collect     # normalise every raw file into results/all_results.csv
make figures     # Pareto charts, light and dark PNG
```

## Layout

```
bench/     harness: corpus fetch, lzbench sweep, CLI harness, entropy, plots
results/   raw CSV, logs, hardware.txt — every number in the report lives here
report/    REPORT.md and figures
proto/     decoder throughput prototypes (only if the sweeps fall short)
data/      corpora (gitignored; rebuilt by `make corpus`)
third_party/ lzbench build (gitignored)
```

## Ground rules for this repo

- **No number without a file.** Every figure in `report/REPORT.md` traces to a
  row in `results/`.
- **No configuration without a roundtrip.** `bench/bench_cli.sh` compares the
  SHA-256 of the decompressed output against the original; `lzbench` verifies
  internally and logs `ERROR` on mismatch. Failures are excluded from the tables
  and listed as failures.
- **No free lunch on the decoder side.** Dictionaries, models and lookup tables
  count against the budget; their size and amortised cost are always reported.
- **Say so when the target is unreachable.** If the requested ratio does not
  exist at the requested speed, the report says that with evidence and proposes
  the nearest feasible target.

## Two measurement paths, on purpose

`lzbench` measures **in memory**: the input is already in a buffer, and only the
codec is timed. Above roughly 1 GB/s this is the only honest way to measure,
because process startup and page-cache effects would otherwise be a large share
of the total. Those numbers are the primary ones.

`bench/bench_cli.sh` measures **whole-process wall clock** on tmpfs, including
`fork`/`exec`. It is slower by construction and is not used for speed rankings.
Its job is verification: SHA-256 roundtrip, peak RSS, and the decoder window the
container actually declares (`zstd -lv`, `xz -lvv`, `lz4 --list`).
