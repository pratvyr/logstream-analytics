"""Demo: generate 2000 seeded JSON logs (with an injected error burst),
run the full pipeline, print the text report, then show the filter DSL.

Run: PYTHONPATH=src python3 examples/demo.py
"""
from logstream import Pipeline, PipelineConfig, generate_lines, parse_query, render
from logstream.parsers import parse_stream


def main():
    lines = list(generate_lines(2000, seed=42, fmt="json"))
    result = Pipeline(PipelineConfig(window_seconds=120,
                                     group_by="service")).run(lines)
    print(render(result, "text"))

    query = parse_query("level=ERROR AND latency_ms>1000")
    hits = [r for r in parse_stream(lines) if query.matches(r)]
    print(f"DSL check: {query}  ->  {len(hits)} records")
    for r in hits[:3]:
        print(" ", r.timestamp.time(), r.fields["service"],
              r.fields["latency_ms"], r.message)


if __name__ == "__main__":
    main()
