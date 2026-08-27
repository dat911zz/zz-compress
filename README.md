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

`make all` runs `bench/run_all.sh`, which executes every stage strictly serially
— these are timing measurements on a 4-core box, and a stage running alongside
another would contend for memory bandwidth and invalidate the >1 GB/s figures.
Stages are ordered by how much each changes a conclusion, and the collector runs
at two mid-run checkpoints, so an interrupted run still leaves a coherent report.

Individual pieces:

```bash
bash bench/bench_lzbench.sh   # TIER=fast|fastblock|effort|ceiling|zpaq|block
                              # BLOCK=<KiB> bounds every decoder window by
                              # construction; THREADS=<n> decodes blocks in parallel
bash bench/bench_cli.sh       # SHA-256 roundtrip, peak RSS, declared window
bash bench/windows.sh         # resolve zstd's per-level window without compressing
bash bench/prefilter_fast.sh  # pre-filters paired with codecs that clear the target
bash bench/preprocess.sh      # pre-filters against the CLI codecs
bash bench/dict.sh <files>    # trained dictionaries, swept over block size
bash bench/parallel_decode.sh # whole-machine throughput, N blocks decoded at once
bash bench/filter_speed.sh    # in-memory forward/inverse rate of every pre-filter
bash bench/catchup.sh         # re-runs stages that produced no usable data
bash bench/march_native.sh    # does -march=native move the recommendation?
python3 bench/entropy.py      # order-0..3 entropy with model cost made explicit
python3 bench/collect.py      # normalise every raw file into all_results.csv
python3 bench/plot.py         # Pareto, paired-speed and pre-filter figures
python3 bench/tables.py       # every report table, straight from results/
```

`bench/filters.c` builds to `bench/filters`, which both applies a transform
(stdin to stdout) and times one in memory:

```bash
bench/filters shuffle 4 < in > out          # byte-lane transpose of 4-byte records
bench/filters bench unshuffle out 4         # median MB/s over an in-memory buffer
```

The in-memory mode exists because timing a filter through a pipe charges it for
two copies through the kernel, while a decoder applies the inverse to a buffer it
already holds — so a pipe-timed transform is charged for I/O the real thing never
performs.

## Layout

```
bench/     harness: corpus fetch, lzbench sweep, CLI harness, entropy, plots
results/   raw CSV, logs, hardware.txt — every number in the report lives here
report/    REPORT.md and figures
proto/     decoder throughput prototypes (only if the sweeps fall short)
data/      corpora (gitignored; rebuilt by `make corpus`)
third_party/ lzbench build (gitignored)
```

## Two things that bit, and are now guarded

**Timing measurements must not overlap.** Every stage in `bench/run_all.sh` and
`bench/catchup.sh` runs strictly serially, and `catchup.sh` refuses to start
while another measurement is live. A single stray process running alongside a
benchmark is enough to move its numbers.

**Editing a script while it runs does one of two bad things.** Rewriting it in
place moves the byte offset bash is reading from and it resumes mid-token;
replacing it by rename leaves the running instance on the old inode, so the edit
silently does nothing. Both happened here. To change a run in flight, stop it.

## Ground rules for this repo

- **No number without a file.** Every figure in `report/REPORT.md` traces to a
  row in `results/`. `make verify` enforces it rather than asserting it: it
  fails if any tabled configuration did not verify its round trip, if anything
  is claimed within budget on an unestablished window, or if `report/tables.md`
  is not byte-identical to what `bench/tables.py` regenerates from `results/`.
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
