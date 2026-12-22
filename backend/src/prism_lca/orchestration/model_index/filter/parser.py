"""Reading a filter expression into a tree — the grammar, and nothing about what the names mean.

```
expr  = or ;            or  = and { "or" and } ;      and = not { "and" not } ;
not   = "not" not | cmp ;
cmp   = "(" expr ")" | term [ op term | "is" [ "not" ] "unknown" ] ;
op    = "=" | "!=" | "<" | "<=" | ">" | ">=" | "in" | "contains" ;
term  = name [ "(" [ arg { "," arg } ] ")" ] | number [ unit ] | string | "[" term { "," term } "]" ;
name  = ident { "." ident } ;      arg = ident op term | term ;
unit  = "g" | "kg" | "t" | "ml" | "l" | "m3" | "mm2" | "cm2" | "m2" | "mm" | "cm" | "m" | "km" | "kWh" | "MJ"
      | "piece" ;
```

Strings are written in double quotes, with ``\\"`` and ``\\\\`` inside. Keywords are lower case. The limits of the
security contract that concern the text itself are checked here: its length, the nesting depth and the length
of a list; a breach is a sentence with the position, never a crash.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from prism_lca.errors import PrismError

#: The security contract's limits on the text (the compiler adds the time limit).
MAX_LENGTH = 2000
MAX_DEPTH = 12
MAX_LIST = 50

KEYWORDS = frozenset({"and", "or", "not", "in", "contains", "is", "unknown"})
OPERATORS = ("=", "!=", "<", "<=", ">", ">=", "in", "contains")
#: Unit → (dimension, factor to the dimension's base unit). Mass in kg, volume in l, area in m², length in m (the
#: bases the product data keep, normalize.py), energy in MJ. Area units are written in ASCII (m2): a filter is typed.
UNITS: dict[str, tuple[str, float]] = {
    "g": ("mass", 1e-3), "kg": ("mass", 1.0), "t": ("mass", 1000.0),
    "ml": ("volume", 1e-3), "l": ("volume", 1.0), "m3": ("volume", 1000.0),
    "mm2": ("area", 1e-6), "cm2": ("area", 1e-4), "m2": ("area", 1.0),
    "mm": ("length", 1e-3), "cm": ("length", 1e-2), "m": ("length", 1.0), "km": ("length", 1000.0),
    "kWh": ("energy", 3.6), "MJ": ("energy", 1.0),
    "piece": ("count", 1.0),
}

_TOKEN = re.compile(
    r"""\s*(?:
      (?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
    | (?P<string>"(?:[^"\\]|\\.)*")
    | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
    | (?P<op>!=|<=|>=|=|<|>)
    | (?P<punct>[()\[\],.])
    )""",
    re.VERBOSE,
)


# -- the tree -----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Node:
    pos: int


@dataclass(frozen=True)
class Number(Node):
    value: float
    unit: str | None = None


@dataclass(frozen=True)
class String(Node):
    value: str


@dataclass(frozen=True)
class ListLit(Node):
    items: tuple[Node, ...]


@dataclass(frozen=True)
class Name(Node):
    path: tuple[str, ...]

    @property
    def dotted(self) -> str:
        return ".".join(self.path)


@dataclass(frozen=True)
class Arg:
    """One argument of a call: ``name op value`` (named) or a bare value."""

    value: Node
    name: str | None = None
    op: str | None = None


@dataclass(frozen=True)
class Call(Node):
    path: tuple[str, ...]
    args: tuple[Arg, ...] = field(default_factory=tuple)

    @property
    def dotted(self) -> str:
        return ".".join(self.path)


@dataclass(frozen=True)
class Compare(Node):
    left: Node
    op: str
    right: Node


@dataclass(frozen=True)
class IsUnknown(Node):
    term: Node
    negated: bool


@dataclass(frozen=True)
class Not(Node):
    item: Node


@dataclass(frozen=True)
class BoolOp(Node):
    op: str  # "and" | "or"
    items: tuple[Node, ...]


# -- errors -------------------------------------------------------------------------------------------
def syntax_error(text: str, pos: int, message: str) -> PrismError:
    """A refusal that says where: the message, then the expression with a caret under the position."""
    near = text[max(0, pos - 30): pos + 30]
    return PrismError(
        f"{message} (at character {pos + 1}).",
        code="filter_syntax",
        hint=f"Near: {near!r}",
        status_code=400,
        details={"position": pos},
    )


# -- tokens -------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Token:
    kind: str  # number | string | ident | op | punct | end
    text: str
    pos: int


def tokenize(text: str) -> list[Token]:
    out: list[Token] = []
    pos = 0
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            out.append(Token("end", "", pos))
            return out
        m = _TOKEN.match(text, pos)
        if m is None or m.end() == pos:
            if text[pos] == '"':
                raise syntax_error(text, pos, "A string is not closed with a double quote")
            raise syntax_error(text, pos, f"Unexpected character {text[pos]!r}")
        kind = m.lastgroup or "punct"
        start = m.start(kind)
        out.append(Token(kind, m.group(kind), start))
        pos = m.end()


def _unquote(raw: str) -> str:
    return re.sub(r"\\(.)", r"\1", raw[1:-1])


# -- the parser ---------------------------------------------------------------------------------------
class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.tokens = tokenize(text)
        self.i = 0
        self.depth = 0

    @property
    def tok(self) -> Token:
        return self.tokens[self.i]

    def _peek(self, n: int = 1) -> Token:
        return self.tokens[min(self.i + n, len(self.tokens) - 1)]

    def _take(self) -> Token:
        t = self.tokens[self.i]
        self.i += 1
        return t

    def _is_word(self, word: str, tok: Token | None = None) -> bool:
        t = tok or self.tok
        return t.kind == "ident" and t.text == word

    def _expect(self, kind: str, text: str, what: str) -> Token:
        if self.tok.kind != kind or self.tok.text != text:
            raise syntax_error(self.text, self.tok.pos, f"Expected {what}")
        return self._take()

    def _enter(self, pos: int) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise syntax_error(self.text, pos, f"The expression nests deeper than {MAX_DEPTH} levels")

    def _leave(self) -> None:
        self.depth -= 1

    def parse(self) -> Node:
        if not self.text.strip():
            raise PrismError("The filter is empty.", code="filter_syntax", status_code=400)
        node = self.or_()
        if self.tok.kind != "end":
            raise syntax_error(self.text, self.tok.pos, f"Unexpected {self.tok.text!r}; expected and, or or the end")
        return node

    def or_(self) -> Node:
        return self._chain("or", self.and_)

    def and_(self) -> Node:
        return self._chain("and", self.not_)

    def _chain(self, word: str, sub) -> Node:  # noqa: ANN001 - one of the two methods above
        pos = self.tok.pos
        items = [sub()]
        while self._is_word(word):
            self._take()
            items.append(sub())
        return items[0] if len(items) == 1 else BoolOp(pos, word, tuple(items))

    def not_(self) -> Node:
        if self._is_word("not"):
            pos = self._take().pos
            self._enter(pos)
            item = self.not_()
            self._leave()
            return Not(pos, item)
        return self.cmp()

    def cmp(self) -> Node:
        if self.tok.kind == "punct" and self.tok.text == "(":
            pos = self._take().pos
            self._enter(pos)
            inner = self.or_()
            self._leave()
            self._expect("punct", ")", "a closing parenthesis")
            return inner
        left = self.term()
        if self._is_word("is"):
            pos = self._take().pos
            negated = False
            if self._is_word("not"):
                self._take()
                negated = True
            if not self._is_word("unknown"):
                raise syntax_error(self.text, self.tok.pos, 'Expected "unknown" after "is"')
            self._take()
            return IsUnknown(pos, left, negated)
        op = self._op()
        if op is None:
            return left
        right = self.term()
        return Compare(left.pos, left, op, right)

    def _op(self) -> str | None:
        t = self.tok
        if t.kind == "op" or (t.kind == "ident" and t.text in ("in", "contains")):
            self._take()
            return t.text
        return None

    def term(self) -> Node:
        t = self.tok
        if t.kind == "number":
            self._take()
            unit = None
            if self.tok.kind == "ident" and self.tok.text in UNITS:
                unit = self._take().text
            elif self.tok.kind == "ident" and self.tok.text.lower() in {u.lower() for u in UNITS} \
                    and self.tok.text not in KEYWORDS:
                raise syntax_error(self.text, self.tok.pos,
                                   f"Write the unit as one of {', '.join(UNITS)} (mind upper and lower case)")
            return Number(t.pos, float(t.text), unit)
        if t.kind == "string":
            self._take()
            return String(t.pos, _unquote(t.text))
        if t.kind == "punct" and t.text == "[":
            return self._list()
        if t.kind == "ident" and t.text not in KEYWORDS:
            return self._name_or_call()
        if t.kind == "end":
            raise syntax_error(self.text, t.pos, "The expression ends too early")
        raise syntax_error(self.text, t.pos, f"Expected a field, a number, a string or a list, not {t.text!r}")

    def _list(self) -> Node:
        pos = self._take().pos
        self._enter(pos)
        items: list[Node] = []
        if not (self.tok.kind == "punct" and self.tok.text == "]"):
            items.append(self.term())
            while self.tok.kind == "punct" and self.tok.text == ",":
                self._take()
                items.append(self.term())
                if len(items) > MAX_LIST:
                    raise syntax_error(self.text, pos, f"A list holds at most {MAX_LIST} values")
        self._expect("punct", "]", "a closing bracket")
        self._leave()
        return ListLit(pos, tuple(items))

    def _name_or_call(self) -> Node:
        pos = self.tok.pos
        path = [self._take().text]
        while self.tok.kind == "punct" and self.tok.text == "." and self._peek().kind == "ident":
            self._take()
            path.append(self._take().text)
        if self.tok.kind == "punct" and self.tok.text == "(":
            self._take()
            self._enter(pos)
            args: list[Arg] = []
            if not (self.tok.kind == "punct" and self.tok.text == ")"):
                args.append(self._arg())
                while self.tok.kind == "punct" and self.tok.text == ",":
                    self._take()
                    args.append(self._arg())
            self._expect("punct", ")", "a closing parenthesis")
            self._leave()
            return Call(pos, tuple(path), tuple(args))
        return Name(pos, tuple(path))

    def _arg(self) -> Arg:
        nxt = self._peek()
        if self.tok.kind == "ident" and self.tok.text not in KEYWORDS and (
            nxt.kind == "op" or (nxt.kind == "ident" and nxt.text in ("in", "contains"))
        ):
            name = self._take().text
            op = self._op()
            return Arg(self.term(), name, op)
        return Arg(self.term())


def parse(text: str) -> Node:
    """The tree of ``text``, or a refusal that says what and where."""
    if len(text) > MAX_LENGTH:
        raise PrismError(f"The filter is longer than {MAX_LENGTH} characters.", code="filter_syntax", status_code=400)
    return _Parser(text).parse()
