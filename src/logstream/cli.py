"""CLI: generate / analyse / query. Exit codes: 0 ok, 1 strict-mode parse
failure, 2 usage/IO/config errors. Reads stdin when the file is '-'
(or omitted for analyse/query)."""
import argparse
import json
import sys

from .config import PipelineConfig
from .errors import LogstreamError, ParseError
from .generator import generate_lines
from .parsers import FORMATS, parse_stream
from .pipeline import Pipeline
from .query import parse_query
from .report import render
from .schema import Schema


def _open_input(path):
    if path in (None, "-"):
        return sys.stdin, False
    return open(path, encoding="utf-8", errors="replace"), True


def _add_common(p):
    p.add_argument("file", nargs="?", default="-", help="log file, or - for stdin")
    p.add_argument("--format", choices=FORMATS, default="auto")
    p.add_argument("--strict", action="store_true",
                   help="fail on first malformed line instead of counting it")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="logstream",
        description="Streaming log analytics: parse, validate, filter, "
                    "window, detect anomalies, report.")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="write seeded sample logs")
    gen.add_argument("--lines", type=int, default=1000)
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--format", choices=("json", "kv", "apache", "plain"),
                     default="json")
    gen.add_argument("--no-burst", action="store_true",
                     help="don't inject the mid-stream error/latency burst")
    gen.add_argument("--out", help="output file (default stdout)")

    ana = sub.add_parser("analyse", help="full pipeline -> report")
    _add_common(ana)
    ana.add_argument("--window", type=int, default=60, help="window seconds")
    ana.add_argument("--group-by", default="service")
    ana.add_argument("--metric", default="latency_ms")
    ana.add_argument("--query", help='filter DSL, e.g. "level=ERROR AND service=api"')
    ana.add_argument("--schema", help="JSON schema file for validation/coercion")
    ana.add_argument("--config", help="JSON pipeline config (flags override it)")
    ana.add_argument("--anomaly", choices=("ewma", "zscore", "none"), default="ewma")
    ana.add_argument("--threshold", type=float, default=3.0)
    ana.add_argument("--allowed-lateness", type=float, default=0)
    ana.add_argument("--report", choices=("text", "json", "csv"), default="text")
    ana.add_argument("--out", help="write report here instead of stdout")

    qry = sub.add_parser("query", help="print records matching a filter as JSON lines")
    _add_common(qry)
    qry.add_argument("--where", required=True, help="filter DSL expression")
    qry.add_argument("--limit", type=int, default=0, help="max records (0 = all)")
    return parser


def _cmd_generate(args):
    lines = generate_lines(args.lines, args.seed, args.format,
                           burst=not args.no_burst)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            for line in lines:
                fh.write(line + "\n")
    else:
        for line in lines:
            print(line)
    return 0


def _cmd_analyse(args):
    config = (PipelineConfig.from_json_file(args.config)
              if args.config else PipelineConfig())
    # flags win over the config file, but only the ones actually settable here
    config.format, config.strict = args.format, args.strict
    config.window_seconds = args.window
    config.group_by = args.group_by or None
    config.metric_field = args.metric or None
    config.query = args.query
    config.anomaly_method = args.anomaly
    config.anomaly_threshold = args.threshold
    config.allowed_lateness = args.allowed_lateness
    schema = None
    if args.schema:
        with open(args.schema, encoding="utf-8") as fh:
            schema = Schema.from_dict(json.load(fh))
    fh, close = _open_input(args.file)
    try:
        result = Pipeline(config, schema).run(fh)
    finally:
        if close:
            fh.close()
    text = render(result, args.report, config.metric_field)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as out:
            out.write(text)
    else:
        sys.stdout.write(text)
    return 0


def _cmd_query(args):
    query = parse_query(args.where)
    fh, close = _open_input(args.file)
    shown = 0
    try:
        for record in parse_stream(fh, args.format, args.strict, {}):
            if query.matches(record):
                print(json.dumps(record.to_dict()))
                shown += 1
                if args.limit and shown >= args.limit:
                    break
    finally:
        if close:
            fh.close()
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "generate":
            return _cmd_generate(args)
        if args.command == "analyse":
            return _cmd_analyse(args)
        return _cmd_query(args)
    except ParseError as exc:
        print(f"parse error (line {exc.line_no}): {exc}", file=sys.stderr)
        return 1
    except (LogstreamError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
