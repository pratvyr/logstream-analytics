"""Tumbling-window aggregation over a stream.

Windows are aligned to the epoch (a 60s window starts at :00), keyed by
(window_start, group). A watermark (newest timestamp seen minus allowed
lateness) closes windows as the stream advances, so memory is bounded by
open windows, not by file size -- except percentiles, which are exact and
therefore keep the metric values of each open window. That trade-off is
deliberate and documented in the README; a sketch (t-digest etc.) is the
obvious next step.

Mean/variance use Welford's online algorithm: one pass, numerically
stable, no storing values just for the mean.
"""
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

ERROR_LEVELS = {"ERROR", "CRITICAL"}


def percentile(sorted_values, pct):
    """Nearest-rank percentile of an already-sorted list."""
    if not sorted_values:
        return None
    rank = max(1, math.ceil(pct / 100.0 * len(sorted_values)))
    return sorted_values[min(rank, len(sorted_values)) - 1]


@dataclass
class WindowStats:
    start: datetime
    end: datetime
    group: str
    count: int = 0
    error_count: int = 0
    metric_count: int = 0
    metric_mean: float | None = None
    metric_std: float | None = None
    metric_min: float | None = None
    metric_max: float | None = None
    p50: float | None = None
    p95: float | None = None
    p99: float | None = None

    @property
    def error_rate(self):
        return self.error_count / self.count if self.count else 0.0

    def to_dict(self):
        def r(x):
            return round(x, 4) if isinstance(x, float) else x
        return {
            "window_start": self.start.astimezone(timezone.utc).isoformat(),
            "window_end": self.end.astimezone(timezone.utc).isoformat(),
            "group": self.group, "count": self.count,
            "error_count": self.error_count,
            "error_rate": round(self.error_rate, 4),
            "metric_count": self.metric_count,
            "metric_mean": r(self.metric_mean), "metric_std": r(self.metric_std),
            "metric_min": r(self.metric_min), "metric_max": r(self.metric_max),
            "p50": r(self.p50), "p95": r(self.p95), "p99": r(self.p99),
        }


@dataclass
class _Bucket:
    start_epoch: float
    group: str
    count: int = 0
    error_count: int = 0
    n: int = 0
    mean: float = 0.0
    m2: float = 0.0
    lo: float | None = None
    hi: float | None = None
    values: list = field(default_factory=list)

    def add(self, record, metric_field):
        self.count += 1
        if record.level in ERROR_LEVELS:
            self.error_count += 1
        value = record.get(metric_field) if metric_field else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            x = float(value)
            self.n += 1
            delta = x - self.mean
            self.mean += delta / self.n
            self.m2 += delta * (x - self.mean)  # Welford
            self.lo = x if self.lo is None else min(self.lo, x)
            self.hi = x if self.hi is None else max(self.hi, x)
            self.values.append(x)

    def finish(self, window_seconds):
        start = datetime.fromtimestamp(self.start_epoch, tz=timezone.utc)
        stats = WindowStats(start, start + timedelta(seconds=window_seconds),
                            self.group, self.count, self.error_count,
                            metric_count=self.n)
        if self.n:
            vals = sorted(self.values)
            stats.metric_mean = self.mean
            stats.metric_std = math.sqrt(self.m2 / self.n)
            stats.metric_min, stats.metric_max = self.lo, self.hi
            stats.p50 = percentile(vals, 50)
            stats.p95 = percentile(vals, 95)
            stats.p99 = percentile(vals, 99)
        return stats


class WindowAggregator:
    def __init__(self, window_seconds=60, group_by=None,
                 metric_field="latency_ms", allowed_lateness=0):
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if allowed_lateness < 0:
            raise ValueError("allowed_lateness must be >= 0")
        self.window_seconds = window_seconds
        self.group_by = group_by
        self.metric_field = metric_field
        self.allowed_lateness = allowed_lateness
        self._buckets = {}          # (start_epoch, group) -> _Bucket
        self._watermark = None      # epoch seconds; windows ending <= it are closed
        self.late_dropped = 0
        self.no_timestamp = 0

    def _group_of(self, record):
        if not self.group_by:
            return "all"
        value = record.get(self.group_by)
        return "-" if value is None else str(value)

    def add(self, record):
        """Add one record; return list of WindowStats closed by this record."""
        if record.timestamp is None:
            self.no_timestamp += 1
            return []
        epoch = record.timestamp.timestamp()
        start = math.floor(epoch / self.window_seconds) * self.window_seconds
        if self._watermark is not None and start + self.window_seconds <= self._watermark:
            self.late_dropped += 1
            return []
        key = (start, self._group_of(record))
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = self._buckets[key] = _Bucket(start, key[1])
        bucket.add(record, self.metric_field)
        newest = epoch - self.allowed_lateness
        if self._watermark is None or newest > self._watermark:
            self._watermark = newest
        return self._close_ready()

    def _close_ready(self):
        ready = [k for k in self._buckets
                 if k[0] + self.window_seconds <= self._watermark]
        return [self._buckets.pop(k).finish(self.window_seconds)
                for k in sorted(ready)]

    def flush(self):
        """Close everything still open (end of stream)."""
        out = [self._buckets[k].finish(self.window_seconds)
               for k in sorted(self._buckets)]
        self._buckets.clear()
        return out

    @property
    def open_windows(self):
        return len(self._buckets)
