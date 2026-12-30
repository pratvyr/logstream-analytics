"""Univariate anomaly detection on a metric stream, per series key.

Two detectors, both O(1) or O(window) per point and honest about what
they are: EWMA (exponentially weighted mean/variance, good when the
baseline drifts) and rolling z-score (plain mean/std of the last N
points, easier to explain to whoever is on call). Neither knows about
seasonality -- a daily traffic peak will look anomalous, that's a known
limitation, not a bug I haven't noticed.
"""
import math
from collections import deque
from dataclasses import dataclass


@dataclass
class Anomaly:
    series: str
    value: float
    expected: float
    score: float          # sigmas away from expected (capped, see below)
    method: str
    timestamp: object = None

    def to_dict(self):
        return {
            "series": self.series, "value": round(self.value, 4),
            "expected": round(self.expected, 4),
            "score": round(self.score, 3), "method": self.method,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
        }


def _score(value, mean, std):
    if std == 0:
        return 0.0 if value == mean else float("inf")
    return abs(value - mean) / std


class EwmaDetector:
    """score = |x - ewma_mean| / ewma_std, checked before updating with x
    so a spike doesn't inflate its own baseline. First `warmup` points
    only train."""

    def __init__(self, alpha=0.2, threshold=3.0, warmup=10):
        if not 0 < alpha <= 1:
            raise ValueError("alpha must be in (0, 1]")
        self.alpha, self.threshold, self.warmup = alpha, threshold, warmup
        self._state = {}  # series -> [count, mean, var]

    def update(self, series, value, timestamp=None):
        x = float(value)
        state = self._state.get(series)
        if state is None:
            self._state[series] = [1, x, 0.0]
            return None
        count, mean, var = state
        anomaly = None
        if count >= self.warmup:
            score = _score(x, mean, math.sqrt(var))
            if score >= self.threshold:
                anomaly = Anomaly(series, x, mean, min(score, 999.0),
                                  "ewma", timestamp)
        delta = x - mean
        mean += self.alpha * delta
        var = (1 - self.alpha) * (var + self.alpha * delta * delta)
        self._state[series] = [count + 1, mean, var]
        return anomaly


class ZScoreDetector:
    """Rolling mean/std over the previous `window` points of the series."""

    def __init__(self, window=50, threshold=3.0, min_samples=10):
        if window < 2 or min_samples < 2:
            raise ValueError("window and min_samples must be >= 2")
        self.window, self.threshold = window, threshold
        self.min_samples = min_samples
        self._history = {}

    def update(self, series, value, timestamp=None):
        x = float(value)
        hist = self._history.setdefault(series, deque(maxlen=self.window))
        anomaly = None
        if len(hist) >= self.min_samples:
            mean = sum(hist) / len(hist)
            var = sum((v - mean) ** 2 for v in hist) / len(hist)
            score = _score(x, mean, math.sqrt(var))
            if score >= self.threshold:
                anomaly = Anomaly(series, x, mean, min(score, 999.0),
                                  "zscore", timestamp)
        hist.append(x)
        return anomaly


def make_detector(method, **kwargs):
    if method in (None, "none"):
        return None
    if method == "ewma":
        return EwmaDetector(**{k: v for k, v in kwargs.items()
                               if k in ("alpha", "threshold", "warmup")})
    if method == "zscore":
        return ZScoreDetector(**{k: v for k, v in kwargs.items()
                                 if k in ("window", "threshold", "min_samples")})
    raise ValueError(f"unknown anomaly method {method!r} (ewma|zscore|none)")
