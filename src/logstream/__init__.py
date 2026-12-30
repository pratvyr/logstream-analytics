"""logstream-analytics: streaming log parser + windowed aggregation +
anomaly detection + a small filter DSL. Stdlib only."""

from .aggregate import WindowAggregator, WindowStats, percentile
from .anomaly import Anomaly, EwmaDetector, ZScoreDetector
from .config import PipelineConfig
from .errors import ConfigError, LogstreamError, ParseError, QueryError, SchemaError
from .generator import generate_lines
from .models import LogRecord
from .parsers import parse_line, parse_stream, parse_timestamp, sniff
from .pipeline import Pipeline, PipelineResult
from .query import parse_query
from .report import render
from .schema import Field, Schema

__version__ = "0.1.0"
__all__ = [
    "Anomaly", "ConfigError", "EwmaDetector", "Field", "LogRecord",
    "LogstreamError", "ParseError", "Pipeline", "PipelineConfig",
    "PipelineResult", "QueryError", "Schema", "SchemaError",
    "WindowAggregator", "WindowStats", "ZScoreDetector", "generate_lines",
    "parse_line", "parse_query", "parse_stream", "parse_timestamp",
    "percentile", "render", "sniff",
]
