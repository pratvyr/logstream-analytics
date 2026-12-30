# logstream-analytics

A streaming log analytics toolkit in pure Python (stdlib only): parse
several log formats in one pass, validate against a schema, filter with a
small query DSL, aggregate into tumbling time windows, flag anomalies,
and print a report. No loading the whole file into memory, no pandas.

I'm a 2nd-year ECE student at DTU; most of my projects are embedded
(ESP32/Arduino), and this is the software/data side. I kept hitting log
files in different formats during hackathons and writing one-off grep
chains for each, so this is me building the thing properly once:
parsers, a real (if small) query language with a recursive-descent
parser, watermark-based windows, and EWMA/z-score anomaly detection.

## Quick start

```bash
PYTHONPATH=src python3 examples/demo.py
PYTHONPATH=src python3 -m logstream generate --lines 2000 --out app.log
PYTHONPATH=src python3 -m logstream analyse app.log --window 120 --group-by service
PYTHONPATH=src python3 -m logstream analyse examples/sample.log --schema examples/schema.json --report json
PYTHONPATH=src python3 -m logstream query app.log --where "level=ERROR AND latency_ms>1000" --limit 5
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 benchmarks/benchmark.py 100000 3
```

Formats: JSON lines, Apache/Nginx combined, syslog-ish, `key=value`, and
plain `timestamp LEVEL [service] message`. `--format auto` (the default)
sniffs each line, so a mixed file still parses. Malformed lines are
counted in the report header, not fatal, unless you pass `--strict`.

## What the output looks like

Real output from `examples/demo.py` (2000 seeded generated JSON logs with
an error/latency burst injected around 55-65% through; trimmed):

```
== logstream report ==
lines=2000 parsed=2000 malformed=0 blank=0 invalid=0 filtered_out=0 emitted=2000 late_dropped=0 no_timestamp=0
formats: {'json': 2000}

window (UTC)         group         count   err%      mean       p50       p95       p99   (latency_ms)
2026-12-30 10:00:00  api              31   6.5%     136.6     133.6     296.9     520.9
...
2026-12-30 10:14:00  api              46  54.3%    1383.4    1226.4    2799.2    2841.7
2026-12-30 10:14:00  auth             34  38.2%    1130.7     990.7    2783.4    3401.6
2026-12-30 10:14:00  billing          46  54.3%    1367.3    1147.4    3694.5    4830.3
...
anomalies: 56
  10:14:14 api: value=2151.9 expected~131.2 score=28.1sigma (ewma)
  10:14:19 auth: value=818.5 expected~122.2 score=13.3sigma (ewma)
```

The burst window is obvious (54% errors vs ~5% baseline, p50 latency up
~10x). Honest caveat: 56 anomalies on 2000 lines is a lot — latency is
heavy-tailed, so a 3-sigma EWMA threshold also flags the normal tail
(scores ~3-8 sigma) outside the burst. The burst scores 13-28+ sigma, so
in practice I'd run `--threshold 6` or so for latency; a log transform
before detection would be the cleaner fix and isn't implemented yet.

## The filter DSL

```
level=ERROR AND (service=api OR latency_ms>500)
NOT status IN [200, 201] AND message ~ "timeout"
path EXISTS AND bytes>=1024
```

Operators `= != > >= < <=`, `~` for case-insensitive contains, `IN [...]`,
`EXISTS`, `AND`/`OR`/`NOT` with parentheses (precedence NOT > AND > OR).
A comparison against a missing field is False — `NOT field EXISTS` gets
you the missing ones. Numeric strings in the log compare numerically
against numbers in the query.

## How it works

```
src/logstream/
  parsers.py    json/apache/syslog/kv/plain, sniffing, streaming generator
  schema.py     field types, coercion ("812" -> 812.0), choices/range/pattern
  query.py      tokenizer + recursive-descent parser -> AST, .matches(record)
  aggregate.py  tumbling windows, watermark + allowed lateness, Welford
                mean/variance, exact nearest-rank percentiles
  anomaly.py    EWMA and rolling z-score detectors, per series
  pipeline.py   parse -> validate -> filter -> aggregate + detect, with
                a counter for everything each stage dropped and why
  report.py     text / JSON / CSV (CSV = windows table)
  generator.py  seeded sample logs in 4 formats, optional injected burst
  config.py     PipelineConfig dataclass, JSON config file, validation
  cli.py        generate / analyse / query; exit 0 ok, 1 strict parse
                failure, 2 usage/IO/config errors
```

Complexity, roughly: parsing and filtering are O(line length) and
O(query nodes) per record, so the whole pipeline is one O(n) pass.
Aggregation is O(1) amortised per record plus sorting each window's
metric values once when it closes — O(k log k) for k values in that
window. Memory is bounded by open windows (watermark closes old ones),
*except* exact percentiles keep the metric values of each open window;
with a huge window that's effectively storing the metric column. A
quantile sketch would fix that. EWMA is O(1) per point; z-score is
O(window) per point because I recompute mean/std instead of maintaining
running sums (simpler, and window is small).

Measured throughput (2026-12-30, `benchmarks/benchmark.py 100000 3`,
in-memory generated JSON lines, filter + 60s windows by service + EWMA,
best of 3): **70,047 lines/s** (100k lines in 1.428s). That's pipeline
only, no disk; your machine will differ.

## Limitations

- Percentiles are exact, so open windows store metric values (above).
- Anomaly detection is univariate, no seasonality: a daily traffic peak
  looks anomalous, and heavy-tailed metrics need a high threshold.
- Syslog lines have no year; `--config`/`default_year` supplies one
  (default 2026) and naive timestamps are assumed UTC. Both can be
  wrong for real files; they're documented defaults, not magic.
- Apache parsing covers combined format plus an optional trailing
  latency field, not every custom `LogFormat` people invent.
- The DSL filters records; it has no aggregation/joins (`GROUP BY` is
  the `--group-by` flag, one field only).
- Late records past the watermark are dropped and counted
  (`late_dropped`), not merged into closed windows.

## Tests

46 unittest tests across parsers, schema, DSL, windows, anomaly
detectors, pipeline, generator determinism, and the CLI (including exit
codes). `PYTHONPATH=src python3 -m unittest discover -s tests -v`
