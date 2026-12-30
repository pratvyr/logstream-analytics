"""Throughput check: parse + validate-free filter + window + EWMA over
generated JSON lines held in memory (so this measures the pipeline, not
disk). Usage: PYTHONPATH=src python3 benchmarks/benchmark.py [lines] [repeats]
Reports the best repeat; numbers in README/REPORT come from actually
running this, on whatever machine I had that day.
"""
import sys
import time

from logstream import Pipeline, PipelineConfig, generate_lines


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 100_000
    repeats = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    lines = list(generate_lines(n, seed=42, fmt="json"))
    config = PipelineConfig(window_seconds=60, group_by="service",
                            query="level!=DEBUG")
    best = None
    for _ in range(repeats):
        start = time.perf_counter()
        result = Pipeline(config).run(lines)
        elapsed = time.perf_counter() - start
        best = elapsed if best is None else min(best, elapsed)
    print(f"lines={n} repeats={repeats} best={best:.3f}s "
          f"throughput={n / best:,.0f} lines/s "
          f"windows={len(result.windows)} anomalies={len(result.anomalies)} "
          f"emitted={result.stats['emitted']}")


if __name__ == "__main__":
    main()
