"""Render a PipelineResult as text, JSON, or CSV (windows only for CSV --
that's the tabular part; stats/anomalies don't flatten honestly)."""
import csv
import io
import json


def result_to_dict(result):
    return {
        "stats": result.stats,
        "windows": [w.to_dict() for w in result.windows],
        "anomalies": [a.to_dict() for a in result.anomalies],
        "validation_errors": result.validation_errors,
    }


def render_json(result):
    return json.dumps(result_to_dict(result), indent=2)


def render_csv(result):
    buf = io.StringIO()
    rows = [w.to_dict() for w in result.windows]
    fieldnames = list(rows[0]) if rows else [
        "window_start", "window_end", "group", "count", "error_count",
        "error_rate", "metric_count", "metric_mean", "metric_std",
        "metric_min", "metric_max", "p50", "p95", "p99"]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def _fmt(x, suffix=""):
    return "-" if x is None else f"{x:.1f}{suffix}"


def render_text(result, metric_field="latency_ms"):
    s = result.stats
    lines = [
        "== logstream report ==",
        f"lines={s.get('lines', 0)} parsed={s.get('parsed', 0)} "
        f"malformed={s.get('malformed', 0)} blank={s.get('blank', 0)} "
        f"invalid={s.get('invalid', 0)} filtered_out={s.get('filtered_out', 0)} "
        f"emitted={s.get('emitted', 0)} late_dropped={s.get('late_dropped', 0)} "
        f"no_timestamp={s.get('no_timestamp', 0)}",
        f"formats: {s.get('by_format', {})}",
        "",
        f"{'window (UTC)':<20} {'group':<12} {'count':>6} {'err%':>6} "
        f"{'mean':>9} {'p50':>9} {'p95':>9} {'p99':>9}   ({metric_field or 'no metric'})",
    ]
    for w in result.windows:
        lines.append(
            f"{w.start.strftime('%Y-%m-%d %H:%M:%S'):<20} {w.group:<12} "
            f"{w.count:>6} {w.error_rate * 100:>5.1f}% "
            f"{_fmt(w.metric_mean):>9} {_fmt(w.p50):>9} "
            f"{_fmt(w.p95):>9} {_fmt(w.p99):>9}")
    if not result.windows:
        lines.append("(no windows -- nothing with a timestamp survived)")
    lines.append("")
    lines.append(f"anomalies: {len(result.anomalies)}")
    for a in result.anomalies[:50]:
        when = a.timestamp.strftime("%H:%M:%S") if a.timestamp else "?"
        lines.append(f"  {when} {a.series}: value={a.value:.1f} "
                     f"expected~{a.expected:.1f} score={a.score:.1f}sigma ({a.method})")
    if len(result.anomalies) > 50:
        lines.append(f"  ... and {len(result.anomalies) - 50} more (use --report json)")
    if result.validation_errors:
        lines.append(f"validation error samples: {result.validation_errors[:5]}")
    return "\n".join(lines) + "\n"


def render(result, fmt, metric_field="latency_ms"):
    if fmt == "json":
        return render_json(result) + "\n"
    if fmt == "csv":
        return render_csv(result)
    if fmt == "text":
        return render_text(result, metric_field)
    raise ValueError(f"unknown report format {fmt!r} (text|json|csv)")
