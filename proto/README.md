# proto/ — intentionally empty

The plan reserved this directory for an interleaved rANS decoder prototype, to be
built **only if the existing codecs could not reach the throughput target**.

They can. Several configurations decode two to four times the 1 GB/s target on
every corpus, and the binding constraint turned out to be ratio at that speed,
not speed itself — see `report/REPORT.md` §8. A new entropy decoder would have
addressed a problem this study did not find.

Where hand-written code *would* pay is the columnar filter's inverse: it is
measured at 751 MB/s in `results/filter_speed.csv` and is the single thing holding
the highest-ratio numeric-CSV pipeline below the target. That is a bounded,
well-understood vectorisation task rather than a new codec, and it is step 2 of
§9. `bench/filters.c` is where it would go.
