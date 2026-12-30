"""Streaming parsers for the log formats I actually run into.

Formats: json (one object per line), apache/nginx combined, syslog-ish,
key=value, and a plain ``timestamp LEVEL service message`` fallback.
``auto`` sniffs each line, so a file that mixes JSON app logs with access
logs still parses -- that happens more often than it should.

parse_stream is a generator: it never holds the whole file. Malformed
lines are counted in the stats dict you pass in (or raised with
strict=True) instead of killing a 2 GB run at line 900k.
"""
import json
import re
import shlex
from datetime import datetime, timezone

from .errors import ParseError
from .models import LogRecord, normalise_level

APACHE_RE = re.compile(
    r'^(?P<ip>\S+) \S+ (?P<user>\S+) \[(?P<ts>[^\]]+)\] '
    r'"(?P<method>[A-Z]+) (?P<path>\S+)(?: (?P<protocol>[^"]*))?" '
    r'(?P<status>\d{3}) (?P<bytes>\d+|-)(?: "(?P<referer>[^"]*)" "(?P<agent>[^"]*)")?'
    r'(?: (?P<latency_ms>\d+(?:\.\d+)?))?\s*$'
)
SYSLOG_RE = re.compile(
    r"^(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2}) (?P<time>\d{2}:\d{2}:\d{2}) "
    r"(?P<host>\S+) (?P<service>[^\[\s:]+)(?:\[(?P<pid>\d+)\])?: (?P<msg>.*)$"
)
PLAIN_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)\s+"
    r"(?P<level>DEBUG|INFO|WARN|WARNING|ERROR|CRITICAL|FATAL)\b\s*"
    r"(?:\[(?P<service>[^\]]+)\]\s*)?(?P<msg>.*)$",
    re.IGNORECASE,
)
KV_HINT_RE = re.compile(r"(?:^|\s)[A-Za-z_][\w.]*=")
MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}

FORMATS = ("auto", "json", "apache", "syslog", "kv", "plain")


def parse_timestamp(value, default_year=2026):
    """Best-effort timestamp -> aware datetime (UTC assumed if naive)."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # epoch seconds, or milliseconds if it's clearly too big for seconds
        seconds = value / 1000.0 if value > 10_000_000_000 else float(value)
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return parse_timestamp(float(text), default_year)
    iso = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in ("%d/%b/%Y:%H:%M:%S %z", "%Y-%m-%d %H:%M:%S",
                "%Y/%m/%d %H:%M:%S", "%b %d %H:%M:%S"):
        try:
            dt = datetime.strptime(text, fmt)
            if dt.year == 1900:  # syslog has no year; caller supplies one
                dt = dt.replace(year=default_year)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _coerce(value):
    if isinstance(value, str):
        low = value.lower()
        if low in ("true", "false"):
            return low == "true"
        try:
            return int(value)
        except ValueError:
            pass
        try:
            return float(value)
        except ValueError:
            return value
    return value


def parse_json(line, line_no=None, default_year=2026):
    try:
        obj = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ParseError(f"invalid JSON: {exc.msg}", line_no, line) from exc
    if not isinstance(obj, dict):
        raise ParseError("JSON line is not an object", line_no, line)
    fields = dict(obj)
    ts = None
    for key in ("timestamp", "ts", "time", "@timestamp"):
        if key in fields:
            ts = parse_timestamp(fields.pop(key), default_year)
            break
    level = normalise_level(fields.pop("level", fields.pop("severity", None)))
    message = str(fields.pop("message", fields.pop("msg", "")))
    return LogRecord(ts, level, message, fields, line, "json", line_no)


def parse_apache(line, line_no=None, default_year=2026):
    m = APACHE_RE.match(line)
    if not m:
        raise ParseError("not an apache combined line", line_no, line)
    g = m.groupdict()
    status = int(g["status"])
    level = "ERROR" if status >= 500 else "WARN" if status >= 400 else "INFO"
    fields = {
        "client_ip": g["ip"], "method": g["method"], "path": g["path"],
        "status": status,
        "bytes": 0 if g["bytes"] == "-" else int(g["bytes"]),
        "service": "http",
    }
    if g.get("user") and g["user"] != "-":
        fields["user"] = g["user"]
    if g.get("latency_ms"):
        fields["latency_ms"] = float(g["latency_ms"])
    if g.get("agent"):
        fields["user_agent"] = g["agent"]
    return LogRecord(parse_timestamp(g["ts"], default_year), level,
                     f'{g["method"]} {g["path"]} {status}', fields,
                     line, "apache", line_no)


def parse_syslog(line, line_no=None, default_year=2026):
    m = SYSLOG_RE.match(line)
    if not m or m.group("mon") not in MONTHS:
        raise ParseError("not a syslog line", line_no, line)
    g = m.groupdict()
    hh, mm, ss = (int(p) for p in g["time"].split(":"))
    ts = datetime(default_year, MONTHS[g["mon"]], int(g["day"]),
                  hh, mm, ss, tzinfo=timezone.utc)
    msg = g["msg"]
    low = msg.lower()
    level = ("ERROR" if any(w in low for w in ("error", "failed", "fatal"))
             else "WARN" if "warn" in low else "INFO")
    fields = {"host": g["host"], "service": g["service"]}
    if g.get("pid"):
        fields["pid"] = int(g["pid"])
    return LogRecord(ts, level, msg, fields, line, "syslog", line_no)


def parse_kv(line, line_no=None, default_year=2026):
    try:
        tokens = shlex.split(line)
    except ValueError as exc:
        raise ParseError(f"bad quoting: {exc}", line_no, line) from exc
    fields, leftover = {}, []
    for tok in tokens:
        if "=" in tok and not tok.startswith("="):
            key, _, val = tok.partition("=")
            fields[key] = _coerce(val)
        else:
            leftover.append(tok)
    if not fields:
        raise ParseError("no key=value pairs", line_no, line)
    ts = None
    for key in ("timestamp", "ts", "time"):
        if key in fields:
            ts = parse_timestamp(fields.pop(key), default_year)
            break
    # a leading bare token is usually the timestamp in kv logs
    if ts is None and leftover:
        ts = parse_timestamp(leftover[0], default_year)
        if ts is not None:
            leftover = leftover[1:]
    level = normalise_level(fields.pop("level", None))
    message = str(fields.pop("msg", fields.pop("message", " ".join(leftover))))
    return LogRecord(ts, level, message, fields, line, "kv", line_no)


def parse_plain(line, line_no=None, default_year=2026):
    m = PLAIN_RE.match(line)
    if not m:
        raise ParseError("not a plain timestamp/level line", line_no, line)
    fields = {}
    if m.group("service"):
        fields["service"] = m.group("service")
    return LogRecord(parse_timestamp(m.group("ts"), default_year),
                     normalise_level(m.group("level")), m.group("msg"),
                     fields, line, "plain", line_no)


_PARSERS = {"json": parse_json, "apache": parse_apache, "syslog": parse_syslog,
            "kv": parse_kv, "plain": parse_plain}


def sniff(line):
    s = line.lstrip()
    if s.startswith("{"):
        return "json"
    if APACHE_RE.match(line):
        return "apache"
    if SYSLOG_RE.match(line):
        return "syslog"
    if PLAIN_RE.match(line):
        return "plain"
    if KV_HINT_RE.search(line):
        return "kv"
    return None


def parse_line(line, fmt="auto", line_no=None, default_year=2026):
    if fmt not in FORMATS:
        raise ParseError(f"unknown format {fmt!r} (want one of {FORMATS})", line_no, line)
    chosen = sniff(line) if fmt == "auto" else fmt
    if chosen is None:
        raise ParseError("could not detect log format", line_no, line)
    return _PARSERS[chosen](line, line_no, default_year)


def parse_stream(lines, fmt="auto", strict=False, stats=None, default_year=2026):
    """Yield LogRecords one at a time. `stats`, if given, is updated in
    place with lines/parsed/malformed/blank counts and per-format counts."""
    if stats is None:
        stats = {}
    for key in ("lines", "parsed", "malformed", "blank"):
        stats.setdefault(key, 0)
    stats.setdefault("by_format", {})
    for i, raw in enumerate(lines, start=1):
        line = raw.rstrip("\n").rstrip("\r")
        stats["lines"] += 1
        if not line.strip():
            stats["blank"] += 1
            continue
        try:
            record = parse_line(line, fmt, i, default_year)
        except ParseError:
            stats["malformed"] += 1
            if strict:
                raise
            continue
        stats["parsed"] += 1
        stats["by_format"][record.source_format] = \
            stats["by_format"].get(record.source_format, 0) + 1
        yield record
