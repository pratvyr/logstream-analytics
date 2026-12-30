"""Errors raised by logstream. Parse problems on single lines are usually
counted, not raised -- see parsers.parse_stream(strict=...)."""


class LogstreamError(Exception):
    """Base class so the CLI can catch one type."""


class ParseError(LogstreamError):
    def __init__(self, message, line_no=None, raw=None):
        super().__init__(message)
        self.line_no = line_no
        self.raw = raw


class SchemaError(LogstreamError):
    """Bad schema definition (as opposed to a record failing a schema)."""


class QueryError(LogstreamError):
    def __init__(self, message, position=None):
        super().__init__(message)
        self.position = position


class ConfigError(LogstreamError):
    pass
