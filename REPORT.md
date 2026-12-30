# Report — logstream-analytics (2026-12-30)

Daily software/data/CS project for 2026-12-30. Stdlib-only Python
(developed and tested on Python 3.12.3; `pyproject.toml` requires >=3.10).

## What was built

A streaming log analytics toolkit, one pass over the input:

- **Parsers** (`parsers.py`): JSON lines (with `ts`/`severity`/`msg`
  aliases), Apache/Nginx combined (level inferred from status, optional
  trailing latency), syslog-ish (year supplied by config), `key=value`
  (quoted values, type coercion), plain `timestamp LEVEL [service] msg`.
  `auto` sniffs per line so mixed-format files parse. Malformed lines are
  counted, or fatal with `--strict`.
- **Schema validation** (`schema.py`): JSON-defined fields with type
  coercion, required, choices, min/max, regex pattern, nullable, and an
  unknown-field policy (allow/deny/strip). All errors per record are
  reported at once; the input record is not mutated.
- **Filter DSL** (`query.py`): tokenizer + recursive-descent parser,
  `= != > >= < <= ~ IN EXISTS`, AND/OR/NOT with parentheses. Missing
  fields and incomparable types compare False.
- **Windowed aggregation** (`aggregate.py`): epoch-aligned tumbling
  windows grouped by a field, watermark closing with configurable
  allowed lateness, late records dropped-and-counted, Welford
  mean/variance, exact nearest-rank p50/p95/p99, error rate.
- **Anomaly detection** (`anomaly.py`): EWMA and rolling z-score, per
  series (group), warmup, scores capped at 999 sigma for reporting.
- **Pipeline + reports + CLI** (`pipeline.py`, `report.py`, `cli.py`,
  `config.py`): parse → validate → filter → aggregate/detect with a
  counter per drop reason; text/JSON/CSV reports; `generate` /
  `analyse` / `query` subcommands; exit codes 0/1/2.
- **Sample generator** (`generator.py`): seeded, deterministic per seed
  in 4 formats, injects an error/latency burst so detection has
  something real to find. `examples/sample.log` (300 lines, seed 42) and
  `examples/schema.json` are included.

## Verification (actually run, 2026-12-30)

- `PYTHONPATH=src python3 -m unittest discover -s tests` —
  **46 tests, all passing** (0.169s). One real failure was caught and
  fixed during development: the DSL tokenizer rejected bareword paths
  like `path=/orders`; the word token now allows a leading `/`.
- `examples/demo.py` (2000 seeded JSON lines, 120s windows by service):
  all parsed, burst window at 10:14 shows 38–54% error rate vs ~5%
  baseline and p50 latency ~10x baseline; 56 EWMA anomalies, burst
  scores 13–28+ sigma. DSL check `level=ERROR AND latency_ms>1000`
  matched 97 records.
- CLI exercised end to end: `generate`, `analyse` with
  `examples/schema.json` on `examples/sample.log` (300/300 parsed,
  0 invalid), `query --limit`, plus exit-code tests (missing file → 2,
  bad query → 2, strict malformed → 1).
- Benchmark, measured not estimated:
  `PYTHONPATH=src python3 benchmarks/benchmark.py 100000 3` →
  best **1.428s for 100,000 lines = 70,047 lines/s** (in-memory JSON,
  filter `level!=DEBUG`, 60s windows by service, EWMA; 5,168 windows,
  2,815 anomalies, 91,003 emitted). Pipeline only, no disk I/O.

## Honest limitations

- 3-sigma EWMA over-flags heavy-tailed latency (56 anomalies / 2000
  lines in the demo, mostly normal tail at 3–8 sigma). Higher threshold
  or a log transform needed; documented in README, not yet implemented.
- Exact percentiles store metric values per open window — memory is
  bounded by open windows only if windows are reasonably small.
- No seasonality in anomaly detection; syslog year and naive-timestamp
  UTC are assumptions; Apache custom LogFormats beyond combined +
  trailing latency won't parse; DSL has no aggregation/joins and
  group-by is a single field.

## Next steps I'd actually do

Log-transform option for the detectors, a quantile sketch instead of
exact percentiles, sliding (not just tumbling) windows, and multi-field
group-by.
