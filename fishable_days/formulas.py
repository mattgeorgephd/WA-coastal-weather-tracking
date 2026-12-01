"""A small evaluator for the plain formulas found in the fishable-days table.

openpyxl saves a formula without its result, so a viewer that does not
recalculate (a file preview, a phone app, pandas) shows an empty cell. The
table uses only simple formulas (``=F15+G15``, ``=IF(C15="YES",1,0)``,
``=SUM(W15:W76)``, ``=B77+1``), so their results can be worked out here and
stored next to the formula. Excel and LibreOffice still recalculate when they
open the file; this only fills in what they would show.

Supported: numbers, text, TRUE/FALSE, cell and range references (also to
another sheet), ``+ - * / ^ &``, comparisons, percent, and the functions in
``FUNCTIONS``. Anything else raises ``Unsupported`` and the caller leaves that
cell without a stored result.
"""

import re

__all__ = ["Evaluator", "ExcelError", "Unsupported", "number_text"]


class Unsupported(Exception):
    """The formula uses something this evaluator does not handle."""


class ExcelError:
    """An Excel error value such as ``#VALUE!`` or ``#DIV/0!``."""

    def __init__(self, code):
        self.code = code

    def __eq__(self, other):
        return isinstance(other, ExcelError) and other.code == self.code

    def __hash__(self):
        return hash(self.code)

    def __repr__(self):
        return "ExcelError(%r)" % self.code


VALUE = ExcelError("#VALUE!")
DIV0 = ExcelError("#DIV/0!")

_TOKEN = re.compile(r"""
    \s*(?:
      (?P<num>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)
    | (?P<str>"(?:[^"]|"")*")
    | (?P<ref>(?:(?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)?\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?)(?![A-Za-z0-9_(])
    | (?P<name>[A-Za-z_][A-Za-z0-9_.]*)
    | (?P<op><=|>=|<>|[-+*/^&=<>(),%])
    )""", re.X)
_REF = re.compile(r"(?:(?P<sheet>'(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)?\$?(?P<c1>[A-Za-z]{1,3})\$?(?P<r1>\d+)"
                  r"(?::\$?(?P<c2>[A-Za-z]{1,3})\$?(?P<r2>\d+))?$")
MAX_RANGE_CELLS = 200000


def _col_number(letters):
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n


def number_text(x):
    """A number as Excel stores it: 15 significant digits, no trailing '.0'."""
    if isinstance(x, bool):
        return "1" if x else "0"
    if isinstance(x, int):
        return str(x)
    if x != x or x in (float("inf"), float("-inf")):
        raise Unsupported("not a finite number")
    y = float("%.15g" % x)
    if y == int(y) and abs(y) < 1e15:
        return str(int(y))
    return repr(y)


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _to_number(v):
    """Operand of an arithmetic operator."""
    if isinstance(v, ExcelError):
        return v
    if v is None or v == "":
        return 0
    if isinstance(v, bool):
        return 1 if v else 0
    if _is_number(v):
        return v
    if isinstance(v, str):
        try:
            return float(v.strip())
        except ValueError:
            return VALUE
    raise Unsupported("value of type %s" % type(v).__name__)


def _to_text(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if _is_number(v):
        return number_text(v)
    return str(v)


def _to_bool(v):
    if isinstance(v, ExcelError):
        return v
    if v is None or v == "":
        return False
    if isinstance(v, bool):
        return v
    if _is_number(v):
        return v != 0
    if isinstance(v, str):
        if v.strip().upper() in ("TRUE", "FALSE"):
            return v.strip().upper() == "TRUE"
        return VALUE
    raise Unsupported("value of type %s" % type(v).__name__)


def _rank(v):
    """Excel's ordering across types: numbers, then text, then booleans."""
    if isinstance(v, bool):
        return 2
    if isinstance(v, str):
        return 1
    return 0


def _compare(op, a, b):
    for v in (a, b):
        if isinstance(v, ExcelError):
            return v
    # a blank takes the type of what it is compared with
    if a is None:
        a = "" if isinstance(b, str) else False if isinstance(b, bool) else 0
    if b is None:
        b = "" if isinstance(a, str) else False if isinstance(a, bool) else 0
    ra, rb = _rank(a), _rank(b)
    if ra != rb:
        c = -1 if ra < rb else 1
    else:
        if isinstance(a, str):
            a, b = a.upper(), b.upper()
        c = (a > b) - (a < b)
    return {"=": c == 0, "<>": c != 0, "<": c < 0, ">": c > 0, "<=": c <= 0, ">=": c >= 0}[op]


class _Range:
    """A rectangle of cells, resolved lazily."""

    def __init__(self, evaluator, sheet, r1, c1, r2, c2):
        self.ev, self.sheet = evaluator, sheet
        self.r1, self.r2 = min(r1, r2), max(r1, r2)
        self.c1, self.c2 = min(c1, c2), max(c1, c2)
        if (self.r2 - self.r1 + 1) * (self.c2 - self.c1 + 1) > MAX_RANGE_CELLS:
            raise Unsupported("range too large")

    @property
    def single(self):
        return self.r1 == self.r2 and self.c1 == self.c2

    def values(self):
        for r in range(self.r1, self.r2 + 1):
            for c in range(self.c1, self.c2 + 1):
                yield self.ev.cell(self.sheet, r, c)


class Evaluator:
    """Evaluate formulas against a grid.

    ``get_value(sheet, row, col)`` returns what is stored in a cell: a number,
    text, a bool, None, or a formula string starting with ``=``. ``sheet`` is
    None for the sheet the formula lives on.
    """

    def __init__(self, get_value, default_sheet=None):
        self.get_value = get_value
        self.default_sheet = default_sheet
        self._memo = {}
        self._busy = set()

    # ---- cells -------------------------------------------------------------
    def cell(self, sheet, row, col):
        sheet = sheet or self.default_sheet
        key = (sheet, row, col)
        if key in self._memo:
            return self._memo[key]
        raw = self.get_value(sheet, row, col)
        if isinstance(raw, str) and raw.startswith("=") and len(raw) > 1:
            if key in self._busy:
                raise Unsupported("circular reference")
            self._busy.add(key)
            try:
                value = self.formula(raw, sheet)
            finally:
                self._busy.discard(key)
        elif raw is None or isinstance(raw, (bool, int, float, str)):
            value = raw
        elif hasattr(raw, "__iter__") and not isinstance(raw, (bytes, dict)):
            value = "".join(str(part) for part in raw)  # rich text
        else:
            raise Unsupported("cell value of type %s" % type(raw).__name__)
        self._memo[key] = value
        return value

    # ---- formulas ----------------------------------------------------------
    def formula(self, text, sheet=None):
        """Value of a formula (with or without its leading '=')."""
        src = text[1:] if text.startswith("=") else text
        tokens, pos = [], 0
        while pos < len(src):
            if src[pos:].strip() == "":
                break
            m = _TOKEN.match(src, pos)
            if not m:
                raise Unsupported("cannot read formula near %r" % src[pos:pos + 12])
            tokens.append((m.lastgroup, m.group(m.lastgroup)))
            pos = m.end()
        # a referenced cell may hold a formula of its own, so keep the outer parse state
        saved = (getattr(self, "_tokens", None), getattr(self, "_i", 0), getattr(self, "_sheet", None))
        self._tokens, self._i, self._sheet = tokens, 0, sheet or self.default_sheet
        try:
            value = self._scalar(self._comparison())
            if self._i != len(tokens):
                raise Unsupported("unexpected %r" % (tokens[self._i][1],))
        finally:
            self._tokens, self._i, self._sheet = saved
        return value

    def _peek(self):
        return self._tokens[self._i] if self._i < len(self._tokens) else (None, None)

    def _take(self, kind=None, text=None):
        k, t = self._peek()
        if k is None or (kind and k != kind) or (text and t != text):
            raise Unsupported("expected %s" % (text or kind))
        self._i += 1
        return t

    def _scalar(self, v):
        """A single value where one is needed; a one-cell range gives its cell."""
        if isinstance(v, _Range):
            if not v.single:
                raise Unsupported("a range used as a single value")
            return self.cell(v.sheet, v.r1, v.c1)
        return v

    def _comparison(self):
        left = self._concat()
        while self._peek() in (("op", "="), ("op", "<>"), ("op", "<"), ("op", ">"), ("op", "<="), ("op", ">=")):
            op = self._take()
            right = self._concat()
            left = _compare(op, self._scalar(left), self._scalar(right))
        return left

    def _concat(self):
        left = self._additive()
        while self._peek() == ("op", "&"):
            self._take()
            right = self._scalar(self._additive())
            left = self._scalar(left)
            for v in (left, right):
                if isinstance(v, ExcelError):
                    left = v
                    break
            else:
                left = _to_text(left) + _to_text(right)
        return left

    def _binary(self, op, a, b):
        a, b = _to_number(self._scalar(a)), _to_number(self._scalar(b))
        if isinstance(a, ExcelError):
            return a
        if isinstance(b, ExcelError):
            return b
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            return DIV0 if b == 0 else a / b
        try:
            return a ** b
        except (OverflowError, ZeroDivisionError, ValueError):
            return ExcelError("#NUM!")

    def _additive(self):
        left = self._multiplicative()
        while self._peek() in (("op", "+"), ("op", "-")):
            op = self._take()
            left = self._binary(op, left, self._multiplicative())
        return left

    def _multiplicative(self):
        left = self._power()
        while self._peek() in (("op", "*"), ("op", "/")):
            op = self._take()
            left = self._binary(op, left, self._power())
        return left

    def _power(self):
        left = self._unary()
        while self._peek() == ("op", "^"):
            self._take()
            left = self._binary("^", left, self._unary())
        return left

    def _unary(self):
        if self._peek() in (("op", "-"), ("op", "+")):
            op = self._take()
            v = _to_number(self._scalar(self._unary()))
            if isinstance(v, ExcelError):
                return v
            return -v if op == "-" else v
        v = self._primary()
        while self._peek() == ("op", "%"):
            self._take()
            v = _to_number(self._scalar(v))
            if not isinstance(v, ExcelError):
                v = v / 100.0
        return v

    def _primary(self):
        kind, text = self._peek()
        if kind == "num":
            self._take()
            f = float(text)
            return int(f) if f == int(f) and "." not in text and "e" not in text.lower() else f
        if kind == "str":
            self._take()
            return text[1:-1].replace('""', '"')
        if kind == "ref":
            self._take()
            m = _REF.match(text)
            sheet = m.group("sheet")
            if sheet and sheet.startswith("'"):
                sheet = sheet[1:-1].replace("''", "'")
            r1, c1 = int(m.group("r1")), _col_number(m.group("c1"))
            r2 = int(m.group("r2")) if m.group("r2") else r1
            c2 = _col_number(m.group("c2")) if m.group("c2") else c1
            return _Range(self, sheet or self._sheet, r1, c1, r2, c2)
        if kind == "name":
            self._take()
            upper = text.upper()
            if self._peek() == ("op", "("):
                return self._call(upper)
            if upper in ("TRUE", "FALSE"):
                return upper == "TRUE"
            raise Unsupported("name %r" % text)
        if (kind, text) == ("op", "("):
            self._take()
            v = self._comparison()
            self._take("op", ")")
            return v
        raise Unsupported("unexpected %r" % (text,))

    # ---- functions ---------------------------------------------------------
    def _skip_argument(self):
        """Step over one argument without evaluating it (the untaken branch of IF)."""
        depth = 0
        while True:
            kind, text = self._peek()
            if kind is None:
                raise Unsupported("unbalanced brackets")
            if kind == "op" and text == "(":
                depth += 1
            elif kind == "op" and text == ")":
                if depth == 0:
                    return
                depth -= 1
            elif kind == "op" and text == "," and depth == 0:
                return
            self._i += 1

    def _call(self, name):
        self._take("op", "(")
        if name in ("IF", "IFERROR"):
            return self._lazy(name)
        if name not in FUNCTIONS:
            raise Unsupported("function %s" % name)
        args = []
        if self._peek() != ("op", ")"):
            while True:
                args.append(self._comparison())
                if self._peek() == ("op", ","):
                    self._take()
                    continue
                break
        self._take("op", ")")
        return FUNCTIONS[name](self, args)

    def _lazy(self, name):
        first = self._scalar(self._comparison())
        if name == "IFERROR":
            self._take("op", ",")
            if isinstance(first, ExcelError):
                result = self._scalar(self._comparison())
            else:
                self._skip_argument()
                result = first
            self._take("op", ")")
            return result
        cond = _to_bool(first)
        branches = []
        while self._peek() == ("op", ","):
            self._take()
            index = len(branches)
            wanted = (not isinstance(cond, ExcelError)) and ((index == 0 and cond) or (index == 1 and not cond))
            if self._peek() in (("op", ","), ("op", ")")):
                branches.append(0 if wanted else None)  # an omitted argument counts as 0
            elif wanted:
                branches.append(self._scalar(self._comparison()))
            else:
                self._skip_argument()
                branches.append(None)
        self._take("op", ")")
        if not branches or len(branches) > 2:
            raise Unsupported("IF needs two or three arguments")
        if isinstance(cond, ExcelError):
            return cond
        if cond:
            return branches[0]
        return branches[1] if len(branches) > 1 else False


def _numbers(ev, args, name):
    """Numbers for SUM-like functions; an ExcelError if one turns up."""
    out = []
    for a in args:
        if isinstance(a, _Range):
            for v in a.values():
                if isinstance(v, ExcelError):
                    return v
                if _is_number(v):
                    out.append(v)
        else:
            v = _to_number(a)
            if isinstance(v, ExcelError):
                return v
            out.append(v)
    return out


def _f_sum(ev, args):
    nums = _numbers(ev, args, "SUM")
    return nums if isinstance(nums, ExcelError) else sum(nums)


def _f_min(ev, args):
    nums = _numbers(ev, args, "MIN")
    return nums if isinstance(nums, ExcelError) else (min(nums) if nums else 0)


def _f_max(ev, args):
    nums = _numbers(ev, args, "MAX")
    return nums if isinstance(nums, ExcelError) else (max(nums) if nums else 0)


def _f_average(ev, args):
    nums = _numbers(ev, args, "AVERAGE")
    if isinstance(nums, ExcelError):
        return nums
    return sum(nums) / len(nums) if nums else DIV0


def _flat(args):
    for a in args:
        if isinstance(a, _Range):
            yield from a.values()
        else:
            yield a


def _f_count(ev, args):
    return sum(1 for v in _flat(args) if _is_number(v))


def _f_counta(ev, args):
    return sum(1 for v in _flat(args) if v is not None and v != "")


def _f_and(ev, args):
    seen = [_to_bool(v) for v in _flat(args) if v is not None and not isinstance(v, str)]
    for v in seen:
        if isinstance(v, ExcelError):
            return v
    return all(seen) if seen else VALUE


def _f_or(ev, args):
    seen = [_to_bool(v) for v in _flat(args) if v is not None and not isinstance(v, str)]
    for v in seen:
        if isinstance(v, ExcelError):
            return v
    return any(seen) if seen else VALUE


def _one(ev, args, n=1):
    if len(args) != n:
        raise Unsupported("wrong number of arguments")
    return [ev._scalar(a) for a in args]


def _f_not(ev, args):
    v = _to_bool(_one(ev, args)[0])
    return v if isinstance(v, ExcelError) else not v


def _f_abs(ev, args):
    v = _to_number(_one(ev, args)[0])
    return v if isinstance(v, ExcelError) else abs(v)


def _f_round(ev, args):
    x, n = (_to_number(v) for v in _one(ev, args, 2))
    for v in (x, n):
        if isinstance(v, ExcelError):
            return v
    scale = 10 ** int(n)
    y = abs(x) * scale
    r = int(y + 0.5 + 1e-9)  # Excel rounds halves away from zero
    out = (r / scale) * (1 if x >= 0 else -1)
    return int(out) if int(n) <= 0 else out


def _f_isblank(ev, args):
    return _one(ev, args)[0] is None


def _f_isnumber(ev, args):
    return _is_number(_one(ev, args)[0])


def _f_istext(ev, args):
    return isinstance(_one(ev, args)[0], str)


def _f_countif(ev, args):
    if len(args) != 2 or not isinstance(args[0], _Range):
        raise Unsupported("COUNTIF arguments")
    crit = ev._scalar(args[1])
    op, target = "=", crit
    if isinstance(crit, str):
        m = re.match(r"(<=|>=|<>|=|<|>)(.*)$", crit)
        if m:
            op, target = m.group(1), m.group(2)
        if isinstance(target, str):
            if "*" in target or "?" in target:
                raise Unsupported("COUNTIF wildcard")
            try:
                target = float(target)
            except ValueError:
                pass
    n = 0
    for v in args[0].values():
        if isinstance(v, ExcelError):
            continue
        if v is None:
            if op == "=" and target == "":
                n += 1
            continue
        if isinstance(target, str) != isinstance(v, str):
            if op == "<>":
                n += 1
            continue
        if _compare(op, v, target) is True:
            n += 1
    return n


FUNCTIONS = {"SUM": _f_sum, "MIN": _f_min, "MAX": _f_max, "AVERAGE": _f_average, "COUNT": _f_count,
             "COUNTA": _f_counta, "AND": _f_and, "OR": _f_or, "NOT": _f_not, "ABS": _f_abs,
             "ROUND": _f_round, "ISBLANK": _f_isblank, "ISNUMBER": _f_isnumber, "ISTEXT": _f_istext,
             "COUNTIF": _f_countif}
