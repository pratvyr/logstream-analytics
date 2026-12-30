"""Schema validation for parsed records.

A schema is just data (so it can live in a JSON file next to the logs):
field name -> {type, required, choices, min, max, pattern, nullable}.
Validation coerces in place on a copy -- "812" from a kv log becomes the
int 812 if the schema says latency_ms is a number. That coercion is the
whole point; without it every downstream comparison is stringly typed.
"""
import copy
import re

from .errors import SchemaError

_TYPES = {
    "int": int, "float": float, "number": float, "str": str, "bool": bool,
}


class Field:
    def __init__(self, name, type="str", required=False, choices=None,
                 min=None, max=None, pattern=None, nullable=False):
        if type not in _TYPES:
            raise SchemaError(f"field {name!r}: unknown type {type!r}")
        self.name, self.type, self.required = name, type, required
        self.choices, self.min, self.max = choices, min, max
        self.nullable = nullable
        self.pattern = re.compile(pattern) if pattern else None

    def coerce(self, value):
        """Return (ok, coerced_value_or_error_message)."""
        if value is None:
            return (True, None) if self.nullable else (False, "null not allowed")
        # bool is a subclass of int in Python; keep them separate on purpose
        if self.type == "bool":
            if isinstance(value, bool):
                return True, value
            if isinstance(value, str) and value.lower() in ("true", "false"):
                return True, value.lower() == "true"
            return False, f"expected bool, got {value!r}"
        if self.type in ("int", "float", "number"):
            if isinstance(value, bool):
                return False, f"expected {self.type}, got bool"
            try:
                num = float(value) if isinstance(value, str) else value
                if not isinstance(num, (int, float)):
                    raise ValueError
            except (TypeError, ValueError):
                return False, f"expected {self.type}, got {value!r}"
            if self.type == "int":
                if float(num) != int(num):
                    return False, f"expected int, got {value!r}"
                num = int(num)
            else:
                num = float(num)
            value = num
        elif self.type == "str":
            if not isinstance(value, str):
                return False, f"expected str, got {type(value).__name__}"
        if self.choices is not None and value not in self.choices:
            return False, f"{value!r} not in {self.choices}"
        if self.min is not None and value < self.min:
            return False, f"{value!r} < min {self.min}"
        if self.max is not None and value > self.max:
            return False, f"{value!r} > max {self.max}"
        if self.pattern is not None and not self.pattern.search(str(value)):
            return False, f"{value!r} does not match {self.pattern.pattern!r}"
        return True, value


class Schema:
    def __init__(self, fields, unknown="allow"):
        """fields: dict name->spec dict (or Field). unknown: allow|deny|strip."""
        if unknown not in ("allow", "deny", "strip"):
            raise SchemaError(f"unknown policy must be allow/deny/strip, got {unknown!r}")
        self.unknown = unknown
        self.fields = {}
        for name, spec in fields.items():
            self.fields[name] = spec if isinstance(spec, Field) else Field(name, **spec)

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or "fields" not in data:
            raise SchemaError("schema JSON must be {'fields': {...}, 'unknown': ...}")
        return cls(data["fields"], unknown=data.get("unknown", "allow"))

    def validate(self, record):
        """Return (record_or_None, [errors]). On success the returned record
        is a copy with coerced field values; the input is left alone."""
        errors = []
        new_fields = {}
        for name, fld in self.fields.items():
            # level/message are first-class on the record, not in fields
            present = record.has(name)
            value = record.get(name)
            if not present:
                if fld.required:
                    errors.append(f"{name}: required field missing")
                continue
            ok, result = fld.coerce(value)
            if not ok:
                errors.append(f"{name}: {result}")
            elif name not in ("level", "message"):
                new_fields[name] = result
        for name, value in record.fields.items():
            if name in self.fields:
                continue
            if self.unknown == "deny":
                errors.append(f"{name}: unknown field")
            elif self.unknown == "allow":
                new_fields[name] = value
            # strip: just drop it
        if errors:
            return None, errors
        out = copy.copy(record)
        out.fields = new_fields
        return out, []
