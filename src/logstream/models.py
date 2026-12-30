from dataclasses import dataclass, field
from datetime import datetime, timezone

LEVELS = ("DEBUG", "INFO", "WARN", "WARNING", "ERROR", "CRITICAL", "FATAL")


def normalise_level(value, default="INFO"):
    if value is None:
        return default
    level = str(value).strip().upper()
    if level == "WARNING":
        level = "WARN"
    if level == "FATAL":
        level = "CRITICAL"
    return level if level in LEVELS else default


@dataclass
class LogRecord:
    """One parsed line. Everything format-specific lands in `fields` so the
    rest of the pipeline never cares which parser produced the record."""

    timestamp: datetime | None
    level: str
    message: str
    fields: dict = field(default_factory=dict)
    raw: str = ""
    source_format: str = "unknown"
    line_no: int | None = None

    def get(self, name, default=None):
        if name == "level":
            return self.level
        if name == "message":
            return self.message
        if name == "timestamp":
            return self.timestamp
        return self.fields.get(name, default)

    def has(self, name):
        if name in ("level", "message", "timestamp"):
            return self.get(name) is not None
        return name in self.fields

    def to_dict(self):
        out = {
            "timestamp": self.timestamp.astimezone(timezone.utc).isoformat()
            if self.timestamp else None,
            "level": self.level,
            "message": self.message,
        }
        out.update(self.fields)
        return out
