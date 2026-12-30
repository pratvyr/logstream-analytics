import unittest

from logstream import LogRecord, Schema, parse_query
from logstream.errors import QueryError, SchemaError


def rec(level="ERROR", message="db timeout", **fields):
    return LogRecord(None, level, message, fields)


class TestSchema(unittest.TestCase):
    def setUp(self):
        self.schema = Schema.from_dict({"unknown": "allow", "fields": {
            "service": {"type": "str", "required": True,
                        "choices": ["api", "auth", "worker"]},
            "latency_ms": {"type": "float", "min": 0, "max": 60000},
            "status": {"type": "int"},
            "path": {"type": "str", "pattern": "^/"},
        }})

    def test_coercion_and_input_untouched(self):
        original = rec(service="api", latency_ms="812", status="500", extra=1)
        out, errors = self.schema.validate(original)
        self.assertEqual(errors, [])
        self.assertEqual(out.fields["latency_ms"], 812.0)
        self.assertEqual(out.fields["status"], 500)
        self.assertEqual(original.fields["latency_ms"], "812")  # copy, not mutated

    def test_all_errors_reported_at_once(self):
        out, errors = self.schema.validate(
            rec(service="nope", latency_ms=-5, status=1.5, path="relative"))
        self.assertIsNone(out)
        self.assertEqual(len(errors), 4)

    def test_required_missing_and_bool_is_not_int(self):
        _, errors = self.schema.validate(rec(status=True))
        self.assertTrue(any("required" in e for e in errors))
        self.assertTrue(any("bool" in e for e in errors))

    def test_unknown_policies(self):
        for policy, expect_ok, keep in (("allow", True, True),
                                        ("deny", False, None),
                                        ("strip", True, False)):
            schema = Schema({"service": {"type": "str"}}, unknown=policy)
            out, errors = schema.validate(rec(service="api", extra=1))
            self.assertEqual(not errors, expect_ok, policy)
            if out is not None:
                self.assertEqual("extra" in out.fields, keep, policy)

    def test_bad_schema_definition(self):
        with self.assertRaises(SchemaError):
            Schema({"x": {"type": "date"}})
        with self.assertRaises(SchemaError):
            Schema.from_dict({"nope": {}})


class TestQuery(unittest.TestCase):
    def setUp(self):
        self.r = rec(service="api", latency_ms=812, status=500, path="/orders")

    def match(self, q, record=None):
        return parse_query(q).matches(record or self.r)

    def test_basic_ops(self):
        self.assertTrue(self.match("level=ERROR"))
        self.assertTrue(self.match("latency_ms>500"))
        self.assertTrue(self.match("latency_ms>=812"))
        self.assertFalse(self.match("status!=500"))
        self.assertTrue(self.match('message ~ "TIMEOUT"'))  # contains, case-insens.
        self.assertTrue(self.match("path=/orders"))

    def test_precedence_and_parens(self):
        # AND binds tighter than OR
        self.assertTrue(self.match("level=INFO OR level=ERROR AND service=api"))
        self.assertFalse(self.match("(level=INFO OR level=ERROR) AND service=auth"))
        self.assertTrue(self.match("NOT level=INFO"))
        self.assertTrue(self.match("NOT NOT level=ERROR"))

    def test_in_and_exists(self):
        self.assertTrue(self.match("status IN [200, 500, 503]"))
        self.assertFalse(self.match("service IN [auth, worker]"))
        self.assertTrue(self.match("latency_ms EXISTS"))
        self.assertTrue(self.match("NOT trace_id EXISTS"))

    def test_missing_and_incomparable_are_false(self):
        self.assertFalse(self.match("trace_id=abc"))
        self.assertFalse(self.match("trace_id!=abc"))
        self.assertFalse(self.match("service>5"))
        # numeric string in the log still compares numerically
        self.assertTrue(self.match("latency_ms>500", rec(latency_ms="900")))

    def test_syntax_errors(self):
        for bad in ("", "level=", "level==ERROR", "(level=ERROR",
                    "level=ERROR AND", "AND level=ERROR", "status IN []",
                    "level = ERROR extra"):
            with self.assertRaises(QueryError, msg=bad):
                parse_query(bad)

    def test_str_round_trip_shape(self):
        self.assertIn("AND", str(parse_query("level=ERROR AND service=api")))


if __name__ == "__main__":
    unittest.main()
