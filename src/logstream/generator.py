"""Seeded sample-data generator. Deterministic for a given seed so tests
and the demo show the same numbers every run. Injects an error/latency
burst in the middle so anomaly detection has something real to find --
without that, demo output is just "anomalies: 0", which proves nothing.
"""
import json
import random
from datetime import datetime, timedelta, timezone

SERVICES = ("api", "auth", "worker", "billing")
PATHS = ("/login", "/orders", "/search", "/health", "/checkout", "/profile")
MESSAGES = {
    "INFO": ("request ok", "cache hit", "job finished", "connection pooled"),
    "WARN": ("slow query", "retrying upstream", "cache miss storm"),
    "ERROR": ("db timeout", "upstream 502", "payment declined", "null config"),
    "DEBUG": ("entering handler", "token refreshed"),
}


def _events(n, seed, start, burst):
    rng = random.Random(seed)
    ts = start
    burst_lo, burst_hi = int(n * 0.55), int(n * 0.65)
    for i in range(n):
        ts += timedelta(seconds=rng.uniform(0.05, 1.5))
        in_burst = burst and burst_lo <= i < burst_hi
        roll = rng.random()
        if in_burst:
            level = "ERROR" if roll < 0.55 else "WARN" if roll < 0.8 else "INFO"
        else:
            level = ("ERROR" if roll < 0.04 else "WARN" if roll < 0.14
                     else "DEBUG" if roll < 0.24 else "INFO")
        base = 900 if in_burst else 120
        latency = max(1.0, rng.gauss(base, base * 0.45))
        if level == "ERROR":
            latency *= rng.uniform(1.5, 3.0)
        yield {
            "timestamp": ts, "level": level,
            "service": rng.choice(SERVICES),
            "message": rng.choice(MESSAGES[level]),
            "latency_ms": round(latency, 1),
            "status": 500 if level == "ERROR" else 429 if level == "WARN" else 200,
            "path": rng.choice(PATHS),
            "bytes": rng.randint(120, 9000),
        }


def generate_lines(n=1000, seed=42, fmt="json", start=None, burst=True):
    if n < 0:
        raise ValueError("n must be >= 0")
    if fmt not in ("json", "kv", "apache", "plain"):
        raise ValueError(f"generator format must be json/kv/apache/plain, got {fmt!r}")
    start = start or datetime(2026, 12, 30, 10, 0, 0, tzinfo=timezone.utc)
    for ev in _events(n, seed, start, burst):
        ts = ev["timestamp"]
        if fmt == "json":
            yield json.dumps({**ev, "timestamp": ts.isoformat().replace("+00:00", "Z")})
        elif fmt == "kv":
            yield (f"{ts.isoformat().replace('+00:00', 'Z')} level={ev['level']} "
                   f"service={ev['service']} latency_ms={ev['latency_ms']} "
                   f"status={ev['status']} path={ev['path']} msg=\"{ev['message']}\"")
        elif fmt == "apache":
            stamp = ts.strftime("%d/%b/%Y:%H:%M:%S +0000")
            octet = sum(ev["path"].encode()) % 250 + 1  # not hash(): that's salted
            yield (f"10.0.0.{octet} - - [{stamp}] "
                   f"\"GET {ev['path']} HTTP/1.1\" {ev['status']} {ev['bytes']} "
                   f"\"-\" \"logstream-gen/1.0\" {ev['latency_ms']}")
        else:
            yield (f"{ts.strftime('%Y-%m-%d %H:%M:%S')} {ev['level']} "
                   f"[{ev['service']}] {ev['message']}")
