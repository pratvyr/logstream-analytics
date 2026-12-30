import json
from dataclasses import dataclass, fields

from .errors import ConfigError
from .parsers import FORMATS


@dataclass
class PipelineConfig:
    format: str = "auto"
    strict: bool = False
    default_year: int = 2026      # syslog lines carry no year
    window_seconds: int = 60
    group_by: str | None = "service"
    metric_field: str | None = "latency_ms"
    allowed_lateness: float = 0
    query: str | None = None
    anomaly_method: str = "ewma"  # ewma | zscore | none
    anomaly_threshold: float = 3.0
    collect_records: bool = False  # keep filtered records in memory (off = streaming)

    def validate(self):
        if self.format not in FORMATS:
            raise ConfigError(f"format must be one of {FORMATS}")
        if self.window_seconds <= 0:
            raise ConfigError("window_seconds must be positive")
        if self.anomaly_method not in ("ewma", "zscore", "none"):
            raise ConfigError("anomaly_method must be ewma/zscore/none")
        if self.anomaly_threshold <= 0:
            raise ConfigError("anomaly_threshold must be positive")
        if self.allowed_lateness < 0:
            raise ConfigError("allowed_lateness must be >= 0")
        return self

    @classmethod
    def from_dict(cls, data):
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ConfigError(f"unknown config keys: {sorted(unknown)}")
        return cls(**data).validate()

    @classmethod
    def from_json_file(cls, path):
        try:
            with open(path, encoding="utf-8") as fh:
                return cls.from_dict(json.load(fh))
        except OSError as exc:
            raise ConfigError(f"cannot read config {path}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise ConfigError(f"config {path} is not valid JSON: {exc}") from exc
