"""
401-Bot - Counting: Zahl am Anfang eines Beitrags lesen (Paket 10, Erweiterung 2026-12-13). Ohne Discord-Aufrufe.

Entscheidungen Nutzer 2026-12-13 (Vorlage: altes SCNX-Modul "counter", entworfen und geprüft mit Gemini R20-R24):
- Am Anfang steht die Zahl oder eine Rechnung (+ - * / ^ ( ) × ÷, exakt mit Fraction, nur ganze Ergebnisse 0..999999999).
  Geschützte und andere Unicode-Leerzeichen (Handy) gelten wie " ", das typografische Minus "−" wie "-" (2026-12-13).
- Danach Ende, Leerzeichen, Emoji oder Satzzeichen (! ? . , …) und beliebiger Kommentar (Pings erlaubt).
- "1.000", "1,000", "12abc", "4x4", "12 13" sind ungültig - nie still als Teilzahl gewertet.
- Link, Anhang/Sticker oder mehr als 500 Zeichen: die Zahl bleibt erkannt, violation sagt warum (Kette bleibt dann).
- Schutz gegen Rechen-Bomben (9^9^9, tiefe Klammern, lange Ketten): alles in unter 1 ms.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from fractions import Fraction
from typing import Optional

# ---------- Counting constants ----------
MAX_COUNT_MSG_LEN = 500         # whole message
MAX_COUNT_VALUE = 999_999_999       # matches legacy \d{1,9}
MAX_INTERMEDIATE_ABS = 1_000_000_000  # 10^9 cap on power results before continuing
MAX_EXPONENT = 64
MAX_PAREN_DEPTH = 16
MAX_UNARY_DEPTH = 8
MAX_EXPR_TOKENS = 128
MAX_FRAC_DENOM = 10**12
MAX_ARITH_ABS = 10**12


_CUSTOM_EMOJI_RE = re.compile(r"^<a?:[A-Za-z0-9_]{1,32}:\d{17,20}>")
_URL_RE = re.compile(
    r"(?:https?://\S+|(?:^|[\s<(])www\.\S+|(?:^|[\s<(])discord\.gg/\S+|(?:^|[\s<(])discord\.com/invite/\S+)",
    re.IGNORECASE,
)
_EXCLUDED_MATH_EMOJIS = frozenset({0x2716, 0x2795, 0x2796, 0x2797})  # ✖ ➕ ➖ ➗
_TRAILING_PUNCT = "!?.,…"   # one or more of these may follow the number directly
_SECOND_NUM_RE = re.compile(r"^\d")
_BROKEN_OP_MATH_RE = re.compile(r"^\*\*\s*[+\-\d(]")


def _starts_with_allowed_emoji(s: str) -> bool:
    if not s:
        return False
    if _CUSTOM_EMOJI_RE.match(s):
        return True
    ch = s[0]
    cp = ord(ch)
    if cp in _EXCLUDED_MATH_EMOJIS:
        return False
    if unicodedata.category(ch) != "So":
        return False
    return (
        0x231A <= cp <= 0x23FF
        or 0x2600 <= cp <= 0x27BF
        or 0x2B00 <= cp <= 0x2BFF
        or cp >= 0x1F000
    )


def _is_horiz_space(ch: str) -> bool:
    return ch in (" ", "\t")


def _normalize(text: str) -> str:
    """Unicode-Leerzeichen (NBSP, schmale Leerzeichen ...) -> " ", typografisches Minus -> "-"."""
    return "".join(" " if unicodedata.category(c) == "Zs" else "-" if c == "\u2212" else c for c in text)


# ---------- AST & Tokenizer for arithmetic prefix ----------
class _MathError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class _NumNode:
    value: Fraction
    is_decimal: bool


@dataclass(frozen=True)
class _UnaryNode:
    op: str
    operand: object


@dataclass(frozen=True)
class _BinNode:
    op: str
    left: object
    right: object


class _ExprParser:
    """Recursive-descent parser extracting the longest syntactically valid math prefix.

    Grammar (standard math precedence, right-associative ``^``):
        expr    := term (('+' | '-') term)*
        term    := unary (('*' | '×' | '/' | '÷') unary)*
        unary   := ('+' | '-') unary | power
        power   := primary ('^' unary)?
        primary := NUMBER | '(' expr ')'

    Only horizontal whitespace (space/tab) is skipped inside an expression so
    newlines always end the expression cleanly.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.n = len(text)
        self.pos = 0
        self.tokens_used = 0
        self.paren_depth = 0
        self.has_decimal = False
        self.has_binary_op = False

    def _bump_token(self) -> None:
        self.tokens_used += 1
        if self.tokens_used > MAX_EXPR_TOKENS:
            raise _MathError("expr_too_complex")

    def _skip_hspaces(self) -> None:
        while self.pos < self.n and _is_horiz_space(self.text[self.pos]):
            self.pos += 1

    def _peek_char(self) -> str:
        return self.text[self.pos] if self.pos < self.n else ""

    def parse_prefix(self) -> tuple[object, int]:
        node = self._parse_expr()
        return node, self.pos

    def _parse_expr(self) -> object:
        left = self._parse_term()
        while True:
            saved_pos = self.pos
            saved_tok = self.tokens_used
            saved_dec = self.has_decimal
            saved_bin = self.has_binary_op

            self._skip_hspaces()
            ch = self._peek_char()
            if ch not in ("+", "-"):
                self.pos = saved_pos
                break
            self.pos += 1
            self._bump_token()
            try:
                right = self._parse_term()
            except _MathError as exc:
                if exc.code in ("expr_too_complex", "paren_too_deep", "invalid_operator", "unclosed_paren"):
                    raise
                # Operator is NOT followed by a valid term (e.g. "42 - not always the answer")
                self.pos = saved_pos
                self.tokens_used = saved_tok
                self.has_decimal = saved_dec
                self.has_binary_op = saved_bin
                break
            self.has_binary_op = True
            left = _BinNode(ch, left, right)
        return left

    def _parse_term(self) -> object:
        left = self._parse_unary(0)
        while True:
            saved_pos = self.pos
            saved_tok = self.tokens_used
            saved_dec = self.has_decimal
            saved_bin = self.has_binary_op

            self._skip_hspaces()
            had_space = self.pos > saved_pos
            ch = self._peek_char()
            if ch == "*" and self.pos + 1 < self.n and self.text[self.pos + 1] == "*":
                # Distinguish Python power attempt ("2**3", "2 ** 3") from Discord bold ("42 **finally!**").
                after = self.pos + 2
                while after < self.n and _is_horiz_space(self.text[after]):
                    after += 1
                next_ch = self.text[after] if after < self.n else ""
                if not had_space or (next_ch and (next_ch.isdigit() or next_ch in ("(", "+", "-"))):
                    raise _MathError("invalid_operator")
                self.pos = saved_pos
                break
            if ch not in ("*", "×", "/", "÷"):
                self.pos = saved_pos
                break
            op = "*" if ch in ("*", "×") else "/"
            self.pos += 1
            self._bump_token()
            try:
                right = self._parse_unary(0)
            except _MathError as exc:
                if exc.code in ("expr_too_complex", "paren_too_deep", "invalid_operator", "unclosed_paren"):
                    raise
                self.pos = saved_pos
                self.tokens_used = saved_tok
                self.has_decimal = saved_dec
                self.has_binary_op = saved_bin
                break
            self.has_binary_op = True
            left = _BinNode(op, left, right)
        return left

    def _parse_unary(self, depth: int) -> object:
        self._skip_hspaces()
        ch = self._peek_char()
        if ch in ("+", "-"):
            if depth >= MAX_UNARY_DEPTH:
                raise _MathError("expr_too_complex")
            self.pos += 1
            self._bump_token()
            operand = self._parse_unary(depth + 1)
            return _UnaryNode(ch, operand)
        return self._parse_power()

    def _parse_power(self) -> object:
        base = self._parse_primary()
        saved_pos = self.pos
        saved_tok = self.tokens_used
        saved_dec = self.has_decimal
        saved_bin = self.has_binary_op

        self._skip_hspaces()
        if self._peek_char() == "^":
            self.pos += 1
            self._bump_token()
            try:
                exp = self._parse_unary(0)
            except _MathError as exc:
                if exc.code in ("expr_too_complex", "paren_too_deep", "invalid_operator", "unclosed_paren"):
                    raise
                self.pos = saved_pos
                self.tokens_used = saved_tok
                self.has_decimal = saved_dec
                self.has_binary_op = saved_bin
                return base
            self.has_binary_op = True
            return _BinNode("^", base, exp)
        self.pos = saved_pos
        return base

    def _parse_primary(self) -> object:
        self._skip_hspaces()
        ch = self._peek_char()
        if ch == "(":
            self.paren_depth += 1
            if self.paren_depth > MAX_PAREN_DEPTH:
                raise _MathError("paren_too_deep")
            self.pos += 1
            self._bump_token()
            try:
                node = self._parse_expr()
                self._skip_hspaces()
                if self._peek_char() != ")":
                    raise _MathError("unclosed_paren")
                self.pos += 1
                self._bump_token()
                return node
            finally:
                self.paren_depth -= 1

        if ch.isdigit() and ch.isascii():
            start = self.pos
            while self.pos < self.n and self.text[self.pos].isdigit() and self.text[self.pos].isascii():
                self.pos += 1
            is_decimal = False
            if (
                self.pos + 1 < self.n
                and self.text[self.pos] == "."
                and self.text[self.pos + 1].isdigit()
                and self.text[self.pos + 1].isascii()
            ):
                is_decimal = True
                self.pos += 1
                while self.pos < self.n and self.text[self.pos].isdigit() and self.text[self.pos].isascii():
                    self.pos += 1
            raw_num = self.text[start : self.pos]
            if len(raw_num) > 25:
                raise _MathError("out_of_range")
            self._bump_token()
            if is_decimal:
                self.has_decimal = True
            return _NumNode(Fraction(raw_num), is_decimal=is_decimal)

        raise _MathError("expected_primary")


def _check_fraction_bounds(val: Fraction, *, max_abs: int = MAX_ARITH_ABS) -> Fraction:
    if val.denominator > MAX_FRAC_DENOM:
        raise _MathError("overflow")
    if abs(val) > max_abs:
        raise _MathError("overflow")
    return val


def _eval_pow(base: Fraction, exp: Fraction) -> Fraction:
    if exp.denominator != 1:
        raise _MathError("non_integer_exponent")
    e = exp.numerator
    if abs(e) > MAX_EXPONENT:
        raise _MathError("exponent_too_large")
    if e == 0:
        return Fraction(1)
    p, q = base.numerator, base.denominator
    if e < 0:
        if p == 0:
            raise _MathError("zero_division")
        p, q = q, p
        e = -e
        if q < 0:
            p, q = -p, -q

    # Pre-check bit lengths before exponentiation so huge powers never allocate big ints.
    ap = abs(p)
    if ap > 1 and e * (ap.bit_length() - 1) > 85:
        raise _MathError("overflow")
    if q > 1 and e * (q.bit_length() - 1) > 45:
        raise _MathError("overflow")

    p_pow = p**e
    q_pow = q**e
    res = Fraction(p_pow, q_pow)
    return _check_fraction_bounds(res, max_abs=MAX_INTERMEDIATE_ABS)


def _eval_node(node: object) -> Fraction:
    if isinstance(node, _NumNode):
        return _check_fraction_bounds(node.value)
    if isinstance(node, _UnaryNode):
        val = _eval_node(node.operand)
        return -val if node.op == "-" else val
    if isinstance(node, _BinNode):
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if node.op == "+":
            return _check_fraction_bounds(left + right)
        if node.op == "-":
            return _check_fraction_bounds(left - right)
        if node.op == "*":
            return _check_fraction_bounds(left * right)
        if node.op == "/":
            if right == 0:
                raise _MathError("zero_division")
            return _check_fraction_bounds(left / right)
        if node.op == "^":
            return _eval_pow(left, right)
    raise _MathError("invalid_node")


# ---------- Public Counting API ----------
@dataclass(frozen=True)
class CountParseResult:
    """Result of parsing a counting message.

    - ``number`` is an ``int`` in ``0..999_999_999`` whenever the leading number/math
      expression is valid, EVEN if ``violation`` is set (e.g. valid number + link/media/>500 chars).
      This lets ``count_verdict`` distinguish ``reject`` (right number + forbidden extra)
      from ``break`` (wrong/unparseable number + forbidden extra).
    - ``violation`` is one of ``"media"``, ``"too_long"``, ``"link"`` (or ``None``).
    - ``error`` is set when ``number is None``.
    """

    number: Optional[int]
    violation: Optional[str] = None
    error: Optional[str] = None


def parse_count_message(
    text: str,
    *,
    has_attachments: bool = False,
    has_stickers: bool = False,
) -> CountParseResult:
    """Parse a counting message (rules: module docstring)."""
    original = text or ""
    stripped = _normalize(original).strip()
    if not stripped:
        return CountParseResult(None, error="empty")

    # Phase 1: longest syntactically valid arithmetic prefix
    parser = _ExprParser(stripped)
    try:
        ast_node, end_pos = parser.parse_prefix()
    except _MathError as exc:
        err = "no_number" if exc.code == "expected_primary" else exc.code
        return CountParseResult(None, error=err)

    # Phase 2: check boundary immediately after expression
    rest = stripped[end_pos:]
    had_space_boundary = False
    comment = ""

    if not rest:
        comment = ""
    elif rest[0].isspace():
        had_space_boundary = True
        comment = rest.lstrip()
    elif rest[0] in ("!", "?", ".", ",", "…"):
        after_punct = rest.lstrip(_TRAILING_PUNCT)
        if not after_punct:
            comment = ""
        elif after_punct[0].isspace():
            had_space_boundary = True
            comment = after_punct.lstrip()
        elif _starts_with_allowed_emoji(after_punct):
            comment = after_punct
        else:
            return CountParseResult(None, error="invalid_boundary")
    elif _starts_with_allowed_emoji(rest):
        comment = rest
    else:
        return CountParseResult(None, error="invalid_boundary")

    # Comment-start traps after whitespace
    if had_space_boundary and comment:
        if _SECOND_NUM_RE.match(comment):
            return CountParseResult(None, error="second_number")
        if _BROKEN_OP_MATH_RE.match(comment):
            err = "invalid_operator" if comment.startswith("**") else "invalid_math"
            return CountParseResult(None, error=err)

    # Phase 3: semantic validation & exact Fraction evaluation
    if parser.has_decimal and not parser.has_binary_op:
        return CountParseResult(None, error="standalone_decimal")

    try:
        val = _eval_node(ast_node)
    except _MathError as exc:
        return CountParseResult(None, error=exc.code)

    if val.denominator != 1:
        return CountParseResult(None, error="not_integer")

    num = int(val.numerator)
    if num < 0 or num > MAX_COUNT_VALUE:
        return CountParseResult(None, error="out_of_range")

    # Phase 4: forbidden extras (media, >500 chars, links) — keep parsed number!
    violation: Optional[str] = None
    if has_attachments or has_stickers:
        violation = "media"
    elif len(original) > MAX_COUNT_MSG_LEN:
        violation = "too_long"
    elif comment and _URL_RE.search(comment):
        violation = "link"

    return CountParseResult(num, violation=violation, error=None)
