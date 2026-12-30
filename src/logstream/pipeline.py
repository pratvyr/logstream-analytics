"""The pipeline: parse -> validate -> filter -> aggregate + detect.

One pass, records flow through and are dropped (unless collect_records).
Every stage counts what it dropped and why, because "the numbers look
low" is unanswerable without knowing whether lines were malformed,
invalid, filtered, or late.
"""
from dataclasses import dataclass, field

from .aggregate import WindowAggregator
from .anomaly import make_detector
from .config import PipelineConfig
from .parsers import parse_stream
from .query import parse_query


@dataclass
class PipelineResult:
    stats: dict
    windows: list
    anomalies: list
    records: list = field(default_factory=list)   # only if collect_records
    validation_errors: list = field(default_factory=list)  # first few, capped


class Pipeline:
    def __init__(self, config=None, schema=None):
        self.config = (config or PipelineConfig()).validate()
        self.schema = schema
        self.query = parse_query(self.config.query) if self.config.query else None

    def run(self, lines):
        cfg = self.config
        parse_stats = {}
        stats = {"invalid": 0, "filtered_out": 0, "emitted": 0}
        aggregator = WindowAggregator(cfg.window_seconds, cfg.group_by,
                                      cfg.metric_field, cfg.allowed_lateness)
        detector = make_detector(cfg.anomaly_method,
                                 threshold=cfg.anomaly_threshold)
        windows, anomalies, records, val_errors = [], [], [], []

        for record in parse_stream(lines, cfg.format, cfg.strict,
                                   parse_stats, cfg.default_year):
            if self.schema is not None:
                record, errors = self.schema.validate(record)
                if errors:
                    stats["invalid"] += 1
                    if len(val_errors) < 20:  # sample, not a second copy of the file
                        val_errors.append({"line": record.line_no if record else None,
                                           "errors": errors})
                    continue
            if self.query is not None and not self.query.matches(record):
                stats["filtered_out"] += 1
                continue
            stats["emitted"] += 1
            if cfg.collect_records:
                records.append(record)
            windows.extend(aggregator.add(record))
            if detector is not None and cfg.metric_field:
                value = record.get(cfg.metric_field)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    series = str(record.get(cfg.group_by) or "all") \
                        if cfg.group_by else "all"
                    hit = detector.update(series, value, record.timestamp)
                    if hit is not None:
                        anomalies.append(hit)
        windows.extend(aggregator.flush())
        windows.sort(key=lambda w: (w.start, w.group))
        stats.update(parse_stats)
        stats["late_dropped"] = aggregator.late_dropped
        stats["no_timestamp"] = aggregator.no_timestamp
        return PipelineResult(stats, windows, anomalies, records, val_errors)
