"""A small filter DSL, because grep stops being fun at the third condition.

    level=ERROR AND (service=api OR latency_ms>500)
    NOT status IN [200, 201] AND message ~ "timeout"
    path EXISTS AND bytes>=1024

Grammar (recursive descent, precedence NOT > AND > OR):
    expr  := or
    or    := and (OR and)*
    and   := not (AND not)*
    not   := NOT not | atom
    atom  := '(' expr ')' | field EXISTS
           | field IN '[' value (',' value)* ']'
           | field op value          op in = != > >= < <= ~
Values: numbers, 'quoted'/"quoted" strings, barewords, true/false/null.
`~` is substring-contains (case-insensitive). A comparison against a
missing field, or between incomparable types, is False -- use
``NOT field EXISTS`` if you want the missing ones. Keywords are
case-insensitive; field names and bareword values are not.
"""
import re
from dataclasses import dataclass

from .errors import QueryError

TOKEN_RE = re.compile(r"""
    (?P<ws>\s+)
  | (?P<string>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")
  | (?P<op>>=|<=|!=|=|>|<|~)
  | (?P<punct>[()\[\],])
  | (?P<word>[A-Za-z0-9_/][A-Za-z0-9_.\-/]*)
""", re.VERBOSE)
KEYWORDS = {"AND", "OR", "NOT", "IN", "EXISTS"}


@dataclass
class _Token:
    kind: str
    text: str
    pos: int


def _tokenise(text):
    tokens, i = [], 0
    while i < len(text):
        m = TOKEN_RE.match(text, i)
        if not m:
            raise QueryError(f"unexpected character {text[i]!r}", i)
        i = m.end()
        kind = m.lastgroup
        if kind == "ws":
            continue
        value = m.group()
        if kind == "word" and value.upper() in KEYWORDS:
            kind, value = "keyword", value.upper()
        tokens.append(_Token(kind, value, m.start()))
    tokens.append(_Token("eof", "", len(text)))
    return tokens


def _value(tok):
    if tok.kind == "string":
        return tok.text[1:-1].replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")
    low = tok.text.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low == "null":
        return None
    try:
        return int(tok.text)
    except ValueError:
        pass
    try:
        return float(tok.text)
    except ValueError:
        return tok.text


# --- AST nodes: each is just something with .matches(record) -------------

@dataclass
class Comparison:
    field: str
    op: str
    value: object

    def matches(self, record):
        if not record.has(self.field):
            return False
        actual = record.get(self.field)
        if self.op == "~":
            return str(self.value).lower() in str(actual).lower()
        a, b = actual, self.value
        # let "500" in the log compare against 500 in the query and vice versa
        if isinstance(a, str) and isinstance(b, (int, float)):
            try:
                a = float(a)
            except ValueError:
                return False
        if isinstance(b, str) and isinstance(a, (int, float)) and not isinstance(a, bool):
            try:
                b = float(b)
            except ValueError:
                return False
        try:
            return {"=": a == b, "!=": a != b, ">": a > b, ">=": a >= b,
                    "<": a < b, "<=": a <= b}[self.op]
        except TypeError:
            return False

    def __str__(self):
        return f"{self.field}{self.op}{self.value!r}"


@dataclass
class InList:
    field: str
    values: list

    def matches(self, record):
        return record.has(self.field) and any(
            Comparison(self.field, "=", v).matches(record) for v in self.values)

    def __str__(self):
        return f"{self.field} IN {self.values!r}"


@dataclass
class Exists:
    field: str

    def matches(self, record):
        return record.has(self.field)

    def __str__(self):
        return f"{self.field} EXISTS"


@dataclass
class And:
    left: object
    right: object

    def matches(self, record):
        return self.left.matches(record) and self.right.matches(record)

    def __str__(self):
        return f"({self.left} AND {self.right})"


@dataclass
class Or:
    left: object
    right: object

    def matches(self, record):
        return self.left.matches(record) or self.right.matches(record)

    def __str__(self):
        return f"({self.left} OR {self.right})"


@dataclass
class Not:
    inner: object

    def matches(self, record):
        return not self.inner.matches(record)

    def __str__(self):
        return f"(NOT {self.inner})"


class _Parser:
    def __init__(self, tokens):
        self.tokens, self.i = tokens, 0

    def peek(self):
        return self.tokens[self.i]

    def take(self, kind=None, text=None):
        tok = self.peek()
        if kind and tok.kind != kind or text and tok.text != text:
            want = text or kind
            raise QueryError(f"expected {want}, got {tok.text!r}", tok.pos)
        self.i += 1
        return tok

    def parse(self):
        node = self.parse_or()
        if self.peek().kind != "eof":
            tok = self.peek()
            raise QueryError(f"trailing input {tok.text!r}", tok.pos)
        return node

    def parse_or(self):
        node = self.parse_and()
        while self.peek().kind == "keyword" and self.peek().text == "OR":
            self.take()
            node = Or(node, self.parse_and())
        return node

    def parse_and(self):
        node = self.parse_not()
        while self.peek().kind == "keyword" and self.peek().text == "AND":
            self.take()
            node = And(node, self.parse_not())
        return node

    def parse_not(self):
        if self.peek().kind == "keyword" and self.peek().text == "NOT":
            self.take()
            return Not(self.parse_not())
        return self.parse_atom()

    def parse_atom(self):
        tok = self.peek()
        if tok.kind == "punct" and tok.text == "(":
            self.take()
            node = self.parse_or()
            self.take("punct", ")")
            return node
        if tok.kind != "word":
            raise QueryError(f"expected a field name, got {tok.text!r}", tok.pos)
        field = self.take().text
        nxt = self.peek()
        if nxt.kind == "keyword" and nxt.text == "EXISTS":
            self.take()
            return Exists(field)
        if nxt.kind == "keyword" and nxt.text == "IN":
            self.take()
            self.take("punct", "[")
            values = [self.parse_value()]
            while self.peek().text == ",":
                self.take()
                values.append(self.parse_value())
            self.take("punct", "]")
            return InList(field, values)
        if nxt.kind == "op":
            op = self.take().text
            return Comparison(field, op, self.parse_value())
        raise QueryError(f"expected operator/IN/EXISTS after {field!r}", nxt.pos)

    def parse_value(self):
        tok = self.peek()
        if tok.kind in ("word", "string"):
            return _value(self.take())
        raise QueryError(f"expected a value, got {tok.text!r}", tok.pos)


def parse_query(text):
    if not text or not text.strip():
        raise QueryError("empty query")
    return _Parser(_tokenise(text)).parse()
