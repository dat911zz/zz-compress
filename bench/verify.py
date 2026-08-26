#!/usr/bin/env python3
"""Check the report against results/ — the "no number without a file" rule,
enforced rather than promised.

Three things are checked:

  1. every configuration that reached a table verified its round trip;
  2. no configuration is presented as within budget on an unestablished window;
  3. report/tables.md is exactly what bench/tables.py produces from results/,
     so nothing in it was edited by hand after the fact.

Exit status is non-zero if any check fails, so `make verify` can gate a commit.
"""
import csv, pathlib, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
RES = ROOT / "results"
problems, notes = [], []


def check_roundtrips():
    p = RES / "all_results.csv"
    if not p.exists():
        problems.append("results/all_results.csv is missing — run bench/collect.py")
        return
    rows = list(csv.DictReader(open(p, newline="")))
    bad = [r for r in rows if r["roundtrip"] != "OK"]
    notes.append(f"{len(rows)} measured configurations collected")
    if not bad:
        notes.append("every collected configuration verified its round trip")
        return
    # A failure is not itself a problem — codecs do break. The problem would be a
    # failure that still reached a table, so that is what is checked, and the
    # failures are required to be listed rather than quietly dropped.
    notes.append(f"{len(bad)} configuration(s) failed verification and are excluded")
    tables = ROOT / "report/tables.md"
    if tables.exists():
        text = tables.read_text()
        listed = "Configurations excluded for failing verification" in text
        if not listed:
            problems.append("failed configurations are not listed in "
                            "report/tables.md — they must be reported, not dropped")
        for r in bad:
            cfg = r["config"]
            # a failed row may only appear under the exclusions heading
            before = text.split("Configurations excluded")[0]
            if cfg in before:
                problems.append(f"failed configuration appears in a results table: "
                                f"{r['file']} {cfg}")
        if listed and not problems:
            notes.append("every failure is listed under the exclusions heading")


def check_budget_claims():
    p = RES / "all_results.csv"
    if not p.exists():
        return
    rows = list(csv.DictReader(open(p, newline="")))
    unjustified = [r for r in rows
                   if r["within_budget"] == "yes"
                   and r["window_source"] in ("not established", "")]
    if unjustified:
        problems.append(f"{len(unjustified)} configurations are marked within "
                        f"budget without an established window:")
        for r in unjustified[:20]:
            problems.append(f"    {r['file']:<24} {r['config']}")
    else:
        unknown = sum(1 for r in rows if r["within_budget"] == "unknown")
        notes.append(f"every in-budget claim cites a window source "
                     f"({unknown} configurations left as unknown)")


def check_tables_are_generated():
    committed = ROOT / "report/tables.md"
    if not committed.exists():
        problems.append("report/tables.md is missing — run bench/tables.py")
        return
    with tempfile.NamedTemporaryFile(suffix=".md", delete=False) as fh:
        tmp = fh.name
    r = subprocess.run([sys.executable, str(ROOT / "bench/tables.py"), "--out", tmp],
                       capture_output=True, text=True)
    if r.returncode != 0:
        problems.append(f"bench/tables.py failed: {r.stderr.strip()[:300]}")
        return
    if pathlib.Path(tmp).read_text() != committed.read_text():
        problems.append("report/tables.md differs from what bench/tables.py "
                        "produces — it was edited by hand, or results/ changed "
                        "without regenerating it")
    else:
        notes.append("report/tables.md matches what results/ generates")
    pathlib.Path(tmp).unlink(missing_ok=True)


if __name__ == "__main__":
    check_roundtrips()
    check_budget_claims()
    check_tables_are_generated()
    for n in notes:
        print(f"  ok    {n}")
    for p in problems:
        print(f"  FAIL  {p}" if not p.startswith("    ") else p)
    print()
    if problems:
        print(f"verify: {len([p for p in problems if not p.startswith('    ')])} "
              f"problem(s)")
        sys.exit(1)
    print("verify: all checks passed")
