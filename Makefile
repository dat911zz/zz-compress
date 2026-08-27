# Extreme-compression lab -- full pipeline.
#
#   make all        corpus -> sweeps -> entropy -> collect -> figures
#   make corpus     download and prepare the benchmark corpora
#   make fast       lzbench sweep, codecs that plausibly clear 1 GB/s decode
#   make effort     lzbench sweep, expensive encoders with quick decoders
#   make ceiling    lzbench sweep, high-ratio references
#   make zpaq       context-mixing empirical ceiling (10 MiB samples)
#   make cli        end-to-end CLI runs with SHA-256 roundtrip + peak RSS
#   make entropy    order-0..3 entropy with model cost
#   make figures    Pareto charts (light + dark PNG)
#
# BUDGET_MB (default 16) is the decoder memory ceiling the study is run under.
# BLOCK=16384 makes every codec respect it by construction.

SHELL      := /bin/bash
BUDGET_MB  ?= 16
TARGET_MBS ?= 1000
AGG        := enwik8 gharchive.ndjson power.csv silesia.tar
MEMBERS    := silesia-dickens silesia-mozilla silesia-nci silesia-osdb \
              silesia-sao silesia-webster silesia-x-ray silesia-xml

.PHONY: all corpus fast fast-block effort ceiling zpaq cli entropy collect \
        figures tables verify hw parallel filters prefilter catchup clean

all: corpus fast fast-block effort ceiling zpaq cli entropy collect figures

corpus:
	bash bench/fetch_corpus.sh

hw:
	bash bench/hardware.sh > results/hardware.txt
	@echo "wrote results/hardware.txt"

fast:
	TIER=fast FILES="$(AGG) $(MEMBERS)" bash bench/bench_lzbench.sh

fast-block:
	TIER=fast BLOCK=16384 OUT=results/lzbench_fast_b16384.csv \
	  FILES="$(AGG)" bash bench/bench_lzbench.sh

effort:
	TIER=effort FILES="$(AGG) $(MEMBERS)" bash bench/bench_lzbench.sh

ceiling:
	TIER=ceiling FILES="$(AGG)" bash bench/bench_lzbench.sh

zpaq:
	CORPUS=data/samples TIER=zpaq bash bench/bench_lzbench.sh

cli:
	FILES="$(AGG)" bash bench/bench_cli.sh

parallel:
	bash bench/parallel_decode.sh $(AGG)

filters:
	bash bench/filter_speed.sh

prefilter:
	bash bench/prefilter_fast.sh

catchup:
	bash bench/catchup.sh

entropy:
	python3 bench/entropy.py --max-order 3 --csv results/entropy.csv \
	  $(addprefix data/corpus/,$(AGG) $(MEMBERS))

collect:
	python3 bench/collect.py

figures: collect
	python3 bench/plot.py --target-mbs $(TARGET_MBS) --budget-mb $(BUDGET_MB)
	python3 bench/correlate.py

tables: collect
	python3 bench/tables.py
	python3 bench/recommend.py

verify: collect tables
	python3 bench/verify.py

clean:
	rm -rf results/*.csv results/*.log report/figs
