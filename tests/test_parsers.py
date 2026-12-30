import unittest
from datetime import timezone

from logstream import parse_line, parse_stream, parse_timestamp, sniff
from logstream.errors import ParseError


class TestTimestamps(unittest.TestCase):
    def test_iso_z(self):
        dt = parse_timestamp("2026-12-30T10:00:00Z")
        self.assertEqual((dt.hour, dt.tzinfo), (10, timezone.utc))

    def test_epoch_seconds_and_millis(self):
        self.assertEqual(parse_timestamp(0).year, 1970)
        self.assertEqual(parse_timestamp(1_700_000_000_000),
                         parse_timestamp(1_700_000_000))

    def test_naive_assumed_utc_and_garbage(self):
        self.assertEqual(parse_timestamp("2026-12-30 10:00:00").tzinfo, timezone.utc)
        self.assertIsNone(parse_timestamp("not a time"))
        self.assertIsNone(parse_timestamp(None))


class TestFormats(unittest.TestCase):
    def test_json_aliases(self):
        r = parse_line('{"ts": "2026-12-30T10:00:00Z", "severity": "warning",'
                       ' "msg": "hi", "service": "api", "latency_ms": 12}')
        self.assertEqual((r.level, r.message, r.source_format), ("WARN", "hi", "json"))
        self.assertEqual(r.fields["latency_ms"], 12)

    def test_json_non_object_rejected(self):
        with self.assertRaises(ParseError):
            parse_line("[1, 2, 3]", "json")

    def test_apache_levels_from_status(self):
        base = ('10.0.0.1 - - [30/Dec/2026:10:00:00 +0000] '
                '"GET /orders HTTP/1.1" {status} 1234 "-" "curl/8" 42.5')
        ok = parse_line(base.format(status=200))
        err = parse_line(base.format(status=503))
        warn = parse_line(base.format(status=404))
        self.assertEqual((ok.level, warn.level, err.level), ("INFO", "WARN", "ERROR"))
        self.assertEqual(ok.fields["latency_ms"], 42.5)
        self.assertEqual(ok.fields["path"], "/orders")
        self.assertEqual(ok.timestamp.day, 30)

    def test_apache_dash_bytes(self):
        r = parse_line('10.0.0.1 - bob [30/Dec/2026:10:00:00 +0000] '
                       '"POST /login HTTP/1.0" 302 -')
        self.assertEqual(r.fields["bytes"], 0)
        self.assertEqual(r.fields["user"], "bob")

    def test_syslog_year_and_level_guess(self):
        r = parse_line("Dec 30 10:01:02 host1 sshd[123]: Failed password for root",
                       default_year=2026)
        self.assertEqual((r.timestamp.year, r.level, r.fields["pid"]),
                         (2026, "ERROR", 123))
        self.assertEqual(r.fields["service"], "sshd")

    def test_kv_quoted_message_and_coercion(self):
        r = parse_line('2026-12-30T10:00:00Z level=ERROR service=api '
                       'latency_ms=812 ok=false msg="db timeout again"')
        self.assertEqual(r.level, "ERROR")
        self.assertEqual(r.message, "db timeout again")
        self.assertEqual(r.fields["latency_ms"], 812)
        self.assertIs(r.fields["ok"], False)
        self.assertIsNotNone(r.timestamp)

    def test_plain_with_service(self):
        r = parse_line("2026-12-30 10:00:00 ERROR [worker] job died")
        self.assertEqual((r.level, r.fields["service"], r.message),
                         ("ERROR", "worker", "job died"))

    def test_sniff_and_unknown(self):
        self.assertEqual(sniff('{"a": 1}'), "json")
        self.assertIsNone(sniff("just some words"))
        with self.assertRaises(ParseError):
            parse_line("just some words")
        with self.assertRaises(ParseError):
            parse_line("x", fmt="yaml")


class TestStream(unittest.TestCase):
    LINES = ['{"timestamp": "2026-12-30T10:00:00Z", "level": "INFO", "msg": "a"}',
             "", "garbage line !!!",
             "2026-12-30 10:00:05 INFO [api] hello"]

    def test_counts_and_skips(self):
        stats = {}
        records = list(parse_stream(self.LINES, stats=stats))
        self.assertEqual(len(records), 2)
        self.assertEqual((stats["lines"], stats["blank"], stats["malformed"],
                          stats["parsed"]), (4, 1, 1, 2))
        self.assertEqual(stats["by_format"], {"json": 1, "plain": 1})
        self.assertEqual(records[1].line_no, 4)

    def test_strict_raises_with_line_no(self):
        with self.assertRaises(ParseError) as ctx:
            list(parse_stream(self.LINES, strict=True))
        self.assertEqual(ctx.exception.line_no, 3)

    def test_mixed_format_file(self):
        lines = ['{"msg": "j", "level": "INFO"}',
                 '10.0.0.1 - - [30/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 10',
                 "level=WARN service=api msg=slow"]
        formats = [r.source_format for r in parse_stream(lines)]
        self.assertEqual(formats, ["json", "apache", "kv"])


if __name__ == "__main__":
    unittest.main()
