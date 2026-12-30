import unittest
from datetime import datetime, timedelta, timezone

from logstream import EwmaDetector, LogRecord, WindowAggregator, ZScoreDetector
from logstream.aggregate import percentile

T0 = datetime(2026, 12, 30, 10, 0, 0, tzinfo=timezone.utc)


def rec(seconds, level="INFO", service="api", latency=100.0):
    return LogRecord(T0 + timedelta(seconds=seconds), level, "m",
                     {"service": service, "latency_ms": latency})


class TestPercentile(unittest.TestCase):
    def test_nearest_rank(self):
        vals = list(range(1, 101))
        self.assertEqual((percentile(vals, 50), percentile(vals, 95),
                          percentile(vals, 99)), (50, 95, 99))
        self.assertIsNone(percentile([], 50))
        self.assertEqual(percentile([7], 99), 7)


class TestWindows(unittest.TestCase):
    def test_tumbling_grouped_stats(self):
        agg = WindowAggregator(60, group_by="service")
        closed = []
        for i in range(10):
            closed += agg.add(rec(i * 5, "ERROR" if i < 2 else "INFO",
                                  latency=100 + i * 10))
        closed += agg.add(rec(30, service="auth", latency=50))
        closed += agg.flush()
        api = [w for w in closed if w.group == "api"][0]
        self.assertEqual((api.count, api.error_count), (10, 2))
        self.assertAlmostEqual(api.error_rate, 0.2)
        self.assertAlmostEqual(api.metric_mean, 145.0)
        self.assertEqual((api.metric_min, api.metric_max, api.p50), (100, 190, 140))
        self.assertEqual(len(closed), 2)

    def test_watermark_closes_and_late_dropped(self):
        agg = WindowAggregator(60, group_by=None)
        self.assertEqual(agg.add(rec(10)), [])
        closed = agg.add(rec(130))          # watermark passes first window
        self.assertEqual(len(closed), 1)
        self.assertEqual(agg.open_windows, 1)
        agg.add(rec(20))                    # belongs to the closed window
        self.assertEqual(agg.late_dropped, 1)

    def test_allowed_lateness_keeps_window_open(self):
        agg = WindowAggregator(60, group_by=None, allowed_lateness=120)
        agg.add(rec(10))
        self.assertEqual(agg.add(rec(130)), [])
        agg.add(rec(20))                    # late but within allowance
        windows = agg.flush()
        self.assertEqual(windows[0].count, 2)
        self.assertEqual(agg.late_dropped, 0)

    def test_no_timestamp_and_no_metric(self):
        agg = WindowAggregator(60)
        agg.add(LogRecord(None, "INFO", "m", {}))
        agg.add(LogRecord(T0, "INFO", "m", {"service": "api"}))  # no latency
        (w,) = agg.flush()
        self.assertEqual(agg.no_timestamp, 1)
        self.assertEqual((w.count, w.metric_count, w.p95), (1, 0, None))

    def test_bad_config(self):
        with self.assertRaises(ValueError):
            WindowAggregator(0)


class TestAnomaly(unittest.TestCase):
    def test_ewma_flags_spike_not_baseline(self):
        det = EwmaDetector(alpha=0.3, threshold=3.0, warmup=10)
        hits = [det.update("api", 100 + (i % 3)) for i in range(30)]
        self.assertTrue(all(h is None for h in hits))
        spike = det.update("api", 2000)
        self.assertIsNotNone(spike)
        self.assertGreater(spike.score, 3.0)
        self.assertEqual(spike.method, "ewma")

    def test_ewma_warmup_and_per_series(self):
        det = EwmaDetector(warmup=5)
        for _ in range(5):
            self.assertIsNone(det.update("a", 10))
        # series b has no history, so its first huge value only trains
        self.assertIsNone(det.update("b", 99999))

    def test_zscore_flags_spike_and_zero_variance(self):
        det = ZScoreDetector(window=20, threshold=3.0, min_samples=10)
        for i in range(20):
            self.assertIsNone(det.update("s", 50 + (i % 2)))
        self.assertIsNotNone(det.update("s", 500))
        flat = ZScoreDetector(window=20, threshold=3.0, min_samples=5)
        for _ in range(10):
            flat.update("s", 10)
        hit = flat.update("s", 11)   # any move off a flat line is infinite sigma
        self.assertIsNotNone(hit)
        self.assertEqual(hit.score, 999.0)  # capped for reporting


if __name__ == "__main__":
    unittest.main()
