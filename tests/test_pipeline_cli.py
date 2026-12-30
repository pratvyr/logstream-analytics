import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from logstream import Pipeline, PipelineConfig, Schema, generate_lines, render
from logstream.cli import main
from logstream.errors import ConfigError


class TestGenerator(unittest.TestCase):
    def test_deterministic_per_seed_and_format(self):
        for fmt in ("json", "kv", "apache", "plain"):
            a = list(generate_lines(50, seed=7, fmt=fmt))
            b = list(generate_lines(50, seed=7, fmt=fmt))
            self.assertEqual(a, b, fmt)
            self.assertEqual(len(a), 50)

    def test_generated_lines_all_parse(self):
        for fmt in ("json", "kv", "apache", "plain"):
            result = Pipeline(PipelineConfig(anomaly_method="none")).run(
                generate_lines(200, seed=3, fmt=fmt))
            self.assertEqual(result.stats["malformed"], 0, fmt)
            self.assertEqual(result.stats["parsed"], 200, fmt)


class TestPipeline(unittest.TestCase):
    def test_end_to_end_burst_shows_up(self):
        result = Pipeline(PipelineConfig(window_seconds=60)).run(
            generate_lines(2000, seed=42))
        s = result.stats
        self.assertEqual((s["parsed"], s["malformed"], s["emitted"]), (2000, 0, 2000))
        self.assertTrue(result.windows)
        self.assertTrue(result.anomalies)  # the injected burst
        worst = max(w.error_rate for w in result.windows)
        self.assertGreater(worst, 0.25)
        total = sum(w.count for w in result.windows)
        self.assertEqual(total, 2000)

    def test_query_filter_and_schema_counts(self):
        schema = Schema.from_dict({"fields": {
            "service": {"type": "str", "required": True,
                        "choices": ["api", "auth", "worker", "billing"]},
            "latency_ms": {"type": "float", "min": 0}}})
        lines = list(generate_lines(300, seed=1)) + [
            '{"level": "INFO", "service": "nope", "latency_ms": 5}']
        result = Pipeline(PipelineConfig(query="level=ERROR"), schema).run(lines)
        self.assertEqual(result.stats["invalid"], 1)
        self.assertEqual(result.stats["emitted"] + result.stats["filtered_out"], 300)
        self.assertTrue(result.validation_errors)

    def test_collect_records_off_by_default(self):
        result = Pipeline(PipelineConfig()).run(generate_lines(10, seed=1))
        self.assertEqual(result.records, [])
        result = Pipeline(PipelineConfig(collect_records=True)).run(
            generate_lines(10, seed=1))
        self.assertEqual(len(result.records), 10)

    def test_reports_render(self):
        result = Pipeline(PipelineConfig()).run(generate_lines(500, seed=2))
        as_json = json.loads(render(result, "json"))
        self.assertEqual(as_json["stats"]["parsed"], 500)
        self.assertTrue(as_json["windows"])
        csv_text = render(result, "csv")
        self.assertTrue(csv_text.startswith("window_start,window_end,group"))
        self.assertIn("logstream report", render(result, "text"))
        with self.assertRaises(ValueError):
            render(result, "xml")

    def test_empty_input(self):
        result = Pipeline(PipelineConfig()).run([])
        self.assertEqual((result.windows, result.stats["lines"]), ([], 0))
        self.assertIn("no windows", render(result, "text"))

    def test_config_validation(self):
        with self.assertRaises(ConfigError):
            PipelineConfig.from_dict({"window_seconds": -1})
        with self.assertRaises(ConfigError):
            PipelineConfig.from_dict({"bogus_key": 1})


class TestCli(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_generate_then_analyse_json_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.log")
            code, _, _ = self.run_cli(["generate", "--lines", "400",
                                       "--seed", "5", "--out", path])
            self.assertEqual(code, 0)
            code, out, _ = self.run_cli(["analyse", path, "--report", "json",
                                         "--window", "60"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["stats"]["parsed"], 400)

    def test_query_subcommand_with_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.log")
            self.run_cli(["generate", "--lines", "500", "--out", path])
            code, out, _ = self.run_cli(
                ["query", path, "--where", "level=ERROR", "--limit", "3"])
            self.assertEqual(code, 0)
            rows = [json.loads(line) for line in out.splitlines()]
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(r["level"] == "ERROR" for r in rows))

    def test_missing_file_and_bad_query_exit_2(self):
        code, _, err = self.run_cli(["analyse", "/nonexistent/nope.log"])
        self.assertEqual(code, 2)
        self.assertIn("error", err)
        code, _, _ = self.run_cli(["query", "-", "--where", "level=="])
        self.assertEqual(code, 2)

    def test_strict_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.log")
            with open(path, "w") as fh:
                fh.write("garbage !!!\n")
            code, _, _ = self.run_cli(["analyse", path, "--strict"])
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
