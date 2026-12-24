"""Formula language: tokenizer, parser, reference rewriting and evaluation. No GTK."""
import datetime as dt
import math
import re
from functools import lru_cache

MAX_ROWS, MAX_COLS = 1048576, 16384


class Err(Exception):
    """A cell error value such as #DIV/0!. Compared by code."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code

    def __eq__(self, o):
        return isinstance(o, Err) and o.code == self.code

    def __hash__(self):
        return hash(self.code)

    def __repr__(self):
        return self.code


DIV0, NAME, REF, VALUE, NA, NUM, CIRC = (Err(c) for c in (
    "#DIV/0!", "#NAME?", "#REF!", "#VALUE!", "#N/A", "#NUM!", "#CIRC!"))
ERRORS = {e.code: e for e in (DIV0, NAME, REF, VALUE, NA, NUM, CIRC)}
ERROR_HELP = {"#DIV/0!": "The formula divides by zero or by an empty cell.",
              "#NAME?": "The formula uses a function or name that is not recognised.",
              "#REF!": "The formula points to a cell or sheet that no longer exists.",
              "#VALUE!": "The formula uses text where it needs a number.",
              "#N/A": "The value looked for was not found.", "#NUM!": "The result is not a number that can be shown.",
              "#CIRC!": "This formula depends on its own result (circular reference).",
              "#ERROR!": "The formula could not be understood."}


class SyntaxProblem(Exception):
    pass


# ---------------------------------------------------------------- addresses

def col_name(c):
    s = ""
    c += 1
    while c:
        c, r = divmod(c - 1, 26)
        s = chr(65 + r) + s
    return s


def col_index(s):
    n = 0
    for ch in s.upper():
        n = n * 26 + ord(ch) - 64
    return n - 1


def addr(r, c):
    return f"{col_name(c)}{r + 1}"


TOKEN = re.compile(r"""
 (?P<ws>\s+)
|(?P<str>"(?:[^"]|"")*")
|(?P<err>\#(?:DIV/0!|NAME\?|REF!|VALUE!|N/A|NUM!|CIRC!))
|(?P<ref>(?P<sheet>'(?:[^']|'')+'!|[A-Za-z_\u0080-\uffff][\w.\u0080-\uffff]*!)?
   (?:(?P<a1>\$?[A-Za-z]{1,3}\$?[0-9]{1,7})(?::(?P<b1>\$?[A-Za-z]{1,3}\$?[0-9]{1,7}))?(?![\w(.])
     |(?P<ca>\$?[A-Za-z]{1,3}):(?P<cb>\$?[A-Za-z]{1,3})(?![\w(])
     |(?P<ra>\$?[0-9]{1,7}):(?P<rb>\$?[0-9]{1,7})(?![\w(])))
|(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
|(?P<name>[A-Za-z_][\w.]*)
|(?P<op><=|>=|<>|[-+*/^&=<>(),;%])
""", re.X)
PART = re.compile(r"(\$?)([A-Za-z]{0,3})(\$?)([0-9]*)$")


class Ref:
    """A cell or range reference with absolute flags. r2/c2 equal r1/c1 for a single cell."""
    __slots__ = ("sheet", "r1", "c1", "r2", "c2", "ar1", "ac1", "ar2", "ac2", "single", "full")

    def __init__(self, sheet, r1, c1, r2, c2, ar1, ac1, ar2, ac2, single, full=None):
        self.sheet, self.r1, self.c1, self.r2, self.c2 = sheet, r1, c1, r2, c2
        self.ar1, self.ac1, self.ar2, self.ac2, self.single, self.full = ar1, ac1, ar2, ac2, single, full

    @staticmethod
    def parse(m):
        sheet = m.group("sheet")
        if sheet:
            sheet = sheet[:-1]
            if sheet[0] == "'":
                sheet = sheet[1:-1].replace("''", "'")
        if m.group("ca"):
            a, b = m.group("ca"), m.group("cb")
            return Ref(sheet, 0, col_index(a.strip("$")), MAX_ROWS - 1, col_index(b.strip("$")), True, a[0] == "$",
                       True, b[0] == "$", False, "col")
        if m.group("ra"):
            a, b = m.group("ra"), m.group("rb")
            return Ref(sheet, int(a.strip("$")) - 1, 0, int(b.strip("$")) - 1, MAX_COLS - 1, a[0] == "$", True,
                       b[0] == "$", True, False, "row")
        x = PART.match(m.group("a1"))
        y = PART.match(m.group("b1")) if m.group("b1") else x
        return Ref(sheet, int(x[4]) - 1, col_index(x[2]), int(y[4]) - 1, col_index(y[2]), bool(x[3]), bool(x[1]),
                   bool(y[3]), bool(y[1]), not m.group("b1"))

    def valid(self):
        return (0 <= self.r1 < MAX_ROWS and 0 <= self.r2 < MAX_ROWS and 0 <= self.c1 < MAX_COLS and 0 <= self.c2 < MAX_COLS)

    def box(self):
        return min(self.r1, self.r2), min(self.c1, self.c2), max(self.r1, self.r2), max(self.c1, self.c2)

    def text(self):
        if not self.valid():
            return "#REF!"
        pre = sheet_prefix(self.sheet) if self.sheet is not None else ""
        d = lambda f: "$" if f else ""
        if self.full == "col":
            return f"{pre}{d(self.ac1)}{col_name(self.c1)}:{d(self.ac2)}{col_name(self.c2)}"
        if self.full == "row":
            return f"{pre}{d(self.ar1)}{self.r1 + 1}:{d(self.ar2)}{self.r2 + 1}"
        a = f"{d(self.ac1)}{col_name(self.c1)}{d(self.ar1)}{self.r1 + 1}"
        if self.single:
            return pre + a
        return f"{pre}{a}:{d(self.ac2)}{col_name(self.c2)}{d(self.ar2)}{self.r2 + 1}"

    def copy(self):
        return Ref(*(getattr(self, s) for s in self.__slots__))


def sheet_prefix(name):
    if re.fullmatch(r"[A-Za-z_\u0080-\uffff][\w\u0080-\uffff]*", name) and not re.fullmatch(r"[A-Za-z]{1,3}\d+", name):
        return name + "!"
    return "'" + name.replace("'", "''") + "'!"


@lru_cache(maxsize=20000)
def tokenize(src):
    """src without the leading '='. Returns a tuple of (kind, value)."""
    out, i = [], 0
    while i < len(src):
        m = TOKEN.match(src, i)
        if not m:
            raise SyntaxProblem(f"Unexpected character {src[i]!r}")
        k = m.lastgroup
        if m.group("ref"):
            out.append(("ref", Ref.parse(m)))
        else:
            for k in ("ws", "str", "err", "num", "name", "op"):
                if m.group(k) is not None:
                    out.append((k, m.group(k)))
                    break
        i = m.end()
    return tuple(out)


def rewrite(formula, fn):
    """Apply fn(Ref) -> Ref or None (gone) to every reference in '=...' text."""
    if not formula.startswith("="):
        return formula
    try:
        toks = tokenize(formula[1:])
    except SyntaxProblem:
        return formula
    out = ["="]
    for k, v in toks:
        if k == "ref":
            n = fn(v.copy())
            out.append(n.text() if n is not None else "#REF!")
        else:
            out.append(v)
    return "".join(out)


def shift_copy(formula, dr, dc):
    """Relative references move with a copied cell; absolute parts stay."""
    def f(x):
        if not x.ar1:
            x.r1 += dr
        if not x.ac1:
            x.c1 += dc
        if not x.ar2:
            x.r2 += dr
        if not x.ac2:
            x.c2 += dc
        return x
    return rewrite(formula, f) if dr or dc else formula


def shift_structure(formula, home, target, axis, at, count):
    """Rows (axis 'r') or columns ('c') inserted at `at` (count > 0) or deleted (count < 0) on sheet target.
    home is the sheet the formula is on, used for references with no sheet name."""
    def move(lo, hi):
        if count > 0:
            return (lo + count if lo >= at else lo), (hi + count if hi >= at else hi)
        n, end = -count, at - count          # deleted span is [at, end)
        if lo >= at and hi < end:
            return None
        new_lo = lo if lo < at else (at if lo < end else lo - n)
        new_hi = hi if hi < at else (at - 1 if hi < end else hi - n)
        return new_lo, new_hi

    def f(x):
        if (x.sheet if x.sheet is not None else home).lower() != target.lower():
            return x
        if axis == "r":
            if x.full == "col":
                return x
            flip = x.r1 > x.r2
            got = move(min(x.r1, x.r2), max(x.r1, x.r2))
            if got is None:
                return None
            x.r1, x.r2 = got[::-1] if flip else got
        else:
            if x.full == "row":
                return x
            flip = x.c1 > x.c2
            got = move(min(x.c1, x.c2), max(x.c1, x.c2))
            if got is None:
                return None
            x.c1, x.c2 = got[::-1] if flip else got
        return x
    return rewrite(formula, f)


def rename_sheet(formula, old, new):
    def f(x):
        if x.sheet is not None and x.sheet.lower() == old.lower():
            x.sheet = new
        return x
    return rewrite(formula, f)


# ---------------------------------------------------------------- parser (precedence climbing)

BINARY = {"=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "&": 2, "+": 3, "-": 3, "*": 4, "/": 4, "^": 6}


@lru_cache(maxsize=20000)
def parse(formula):
    """'=...' to a nested tuple AST."""
    toks = [t for t in tokenize(formula[1:]) if t[0] != "ws"]
    pos = 0
    depth = 0

    def peek():
        return toks[pos] if pos < len(toks) else ("end", "")

    def take(v=None):
        nonlocal pos
        t = peek()
        if v is not None and t != ("op", v):
            raise SyntaxProblem(f"Expected {v}")
        pos += 1
        return t

    def expr(minp):
        nonlocal depth
        depth += 1
        if depth > 120:
            raise SyntaxProblem("Too deeply nested")
        left = unary()
        while True:
            k, v = peek()
            if k != "op" or v not in BINARY or BINARY[v] < minp:
                break
            take()
            left = ("bin", v, left, expr(BINARY[v] + 1))
        depth -= 1
        return left

    def unary():
        k, v = peek()
        if k == "op" and v in "+-":
            take()
            x = unary()                  # -2^2 is 4, as in other spreadsheets
            return ("neg", x) if v == "-" else x
        x = primary()
        while peek() == ("op", "%"):
            take()
            x = ("pct", x)
        return x

    def primary():
        k, v = take()
        if k == "num":
            return ("num", float(v))
        if k == "str":
            return ("str", v[1:-1].replace('""', '"'))
        if k == "err":
            return ("err", v)
        if k == "ref":
            return ("ref", v)
        if k == "op" and v == "(":
            x = expr(0)
            take(")")
            return x
        if k == "name":
            u = v.upper()
            if peek() == ("op", "("):
                take()
                args = []
                if peek() != ("op", ")"):
                    while True:
                        args.append(("empty",) if peek() in (("op", ","), ("op", ";"), ("op", ")")) else expr(0))
                        if peek() in (("op", ","), ("op", ";")):
                            take()
                            continue
                        break
                take(")")
                return ("call", u.replace("_XLFN.", ""), args)
            if u in ("TRUE", "FALSE"):
                return ("bool", u == "TRUE")
            return ("name", v)
        raise SyntaxProblem("The formula is incomplete" if k == "end" else f"Unexpected {v}")
    x = expr(0)
    if pos != len(toks):
        raise SyntaxProblem(f"Unexpected {peek()[1]}")
    return x


def refs_of(ast):
    out, stack = [], [ast]
    while stack:
        n = stack.pop()
        if n[0] == "ref":
            out.append(n[1])
        elif n[0] == "call":
            stack.extend(n[2])
        elif n[0] in ("bin",):
            stack.extend(n[2:])
        elif n[0] in ("neg", "pct"):
            stack.append(n[1])
    return out


# ---------------------------------------------------------------- values

EPOCH = dt.datetime(1899, 12, 30)


def to_serial(d):
    if isinstance(d, dt.datetime):
        x = d - EPOCH
        return x.days + x.seconds / 86400
    return float((d - EPOCH.date()).days)


def from_serial(n):
    try:
        return EPOCH + dt.timedelta(days=n)
    except (OverflowError, ValueError):
        raise NUM from None


def number(v):
    if isinstance(v, Err):
        raise v
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return v
    if v is None:
        return 0.0
    try:
        t = v.strip().replace(",", "")
        return float(t[:-1]) / 100 if t.endswith("%") else float(t)
    except ValueError:
        raise VALUE from None


def text(v):
    if isinstance(v, Err):
        raise v
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return general(v)
    return v


def truth(v):
    if isinstance(v, Err):
        raise v
    if isinstance(v, str):
        if v.upper() in ("TRUE", "FALSE"):
            return v.upper() == "TRUE"
        raise VALUE
    return bool(v)


def general(v):
    if v == 0:
        return "0"
    if float(v).is_integer() and abs(v) < 1e15:
        return str(int(v))
    s = f"{v:.10g}" if abs(v) < 1e15 else f"{v:.6g}"
    return s.replace("e+", "E+").replace("e-", "E-")


class Range:
    """Lazy rectangular values."""

    def __init__(self, sheet, box, reader):
        self.sheet, self.box, self.reader = sheet, box, reader

    @property
    def shape(self):
        r1, c1, r2, c2 = self.box
        return r2 - r1 + 1, c2 - c1 + 1

    def cells(self):
        """Non-empty values, in row order."""
        return self.reader.iter_box(self.sheet, self.box)

    def at(self, r, c):
        r1, c1, r2, c2 = self.box
        if not (0 <= r <= r2 - r1 and 0 <= c <= c2 - c1):
            raise REF
        return self.reader.value(self.sheet, r1 + r, c1 + c)

    def column(self, c):
        r1, c1, r2, _ = self.box
        last = min(r2, self.reader.last_row(self.sheet))
        return [self.reader.value(self.sheet, r, c1 + c) for r in range(r1, last + 1)]

    def row(self, r):
        r1, c1, _, c2 = self.box
        last = min(c2, self.reader.last_col(self.sheet))
        return [self.reader.value(self.sheet, r1 + r, c) for c in range(c1, last + 1)]


def scalar(v):
    if isinstance(v, Range):
        if v.shape != (1, 1):
            raise VALUE
        return v.at(0, 0)
    return v


def compare(a, b):
    """-1, 0 or 1. Numbers sort before text, text before logicals."""
    if isinstance(a, Err):
        raise a
    if isinstance(b, Err):
        raise b
    if a is None:
        a = "" if isinstance(b, str) else (False if isinstance(b, bool) else 0)
    if b is None:
        b = "" if isinstance(a, str) else (False if isinstance(a, bool) else 0)
    rank = lambda v: 2 if isinstance(v, bool) else (1 if isinstance(v, str) else 0)
    if rank(a) != rank(b):
        return -1 if rank(a) < rank(b) else 1
    if isinstance(a, str):
        a, b = a.casefold(), b.casefold()
    return (a > b) - (a < b)


# ---------------------------------------------------------------- functions

def _nums(args):
    """Numbers from arguments: cells contribute numbers only; typed values are converted."""
    for a in args:
        if isinstance(a, Range):
            for v in a.cells():
                if isinstance(v, Err):
                    raise v
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    yield v
        elif a is not None:
            yield number(a)


def _flat(args):
    for a in args:
        if isinstance(a, Range):
            yield from a.cells()
        elif a is not None:
            yield a


def _round(x, n, mode):
    n = int(number(n))
    x = number(x)
    if abs(n) > 300:
        return x
    f = 10.0 ** n
    y = abs(x) * f
    if math.isinf(y):
        return x
    y = float(repr(y)) if y < 1e15 else y
    near = round(y)
    if abs(y - near) < 1e-9 * max(1, y):
        y = float(near)                       # 2.675 * 100 is 267.49999..., meant as 267.5
    elif abs(y * 2 - round(y * 2)) < 1e-9 * max(1, y):
        y = round(y * 2) / 2
    y = math.floor(y + .5) if mode == 0 else (math.ceil(y) if mode > 0 else math.floor(y))
    return math.copysign(y / f if n >= 0 else y * 10.0 ** -n, x) if y else 0.0


def _criterion(c):
    c = scalar(c)
    if isinstance(c, Err):
        raise c
    if not isinstance(c, str):
        return lambda v: v is not None and type(v) not in (str, Err) and compare(v, c) == 0
    m = re.match(r"(<=|>=|<>|=|<|>)?(.*)$", c, re.S)
    op, rhs = m[1] or "=", m[2]
    try:
        n = number(rhs) if rhs.strip() else None
    except Err:
        n = None
    if n is not None:
        def test(v):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return op == "<>"
            return {"=": v == n, "<>": v != n, "<": v < n, ">": v > n, "<=": v <= n, ">=": v >= n}[op]
        return test
    if op in ("=", "<>"):
        rx = re.compile("".join({"*": ".*", "?": "."}.get(ch, re.escape(ch)) for ch in rhs) + r"\Z", re.I | re.S)
        return lambda v: (isinstance(v, str) and bool(rx.match(v)) or (rhs == "" and v is None)) == (op == "=")
    return lambda v: isinstance(v, str) and {"<": compare(v, rhs) < 0, ">": compare(v, rhs) > 0,
                                             "<=": compare(v, rhs) <= 0, ">=": compare(v, rhs) >= 0}[op]


def _multi_if(pairs, shape_of):
    tests = [(r, _criterion(c)) for r, c in pairs]
    for r, _ in tests:
        if not isinstance(r, Range) or r.shape != shape_of.shape:
            raise VALUE
    rd = shape_of.reader
    r1, c1, r2, c2 = shape_of.box
    rows = min(r2 - r1, max(rd.last_row(x.sheet) - x.box[0] for x, _ in tests + [(shape_of, None)]))
    cols = min(c2 - c1, max(rd.last_col(x.sheet) - x.box[1] for x, _ in tests + [(shape_of, None)]))
    for r in range(rows + 1):
        for c in range(cols + 1):
            if all(t(x.at(r, c)) for x, t in tests):
                yield r, c


def _lookup(table, key, exact, vertical):
    vals = table.column(0) if vertical else table.row(0)
    key = scalar(key)
    if isinstance(key, Err):
        raise key
    if exact:
        t = _criterion(key) if isinstance(key, str) and re.search(r"[*?]", key) else None
        for i, v in enumerate(vals):
            if not isinstance(v, Err) and v is not None and (t(v) if t else compare(v, key) == 0):
                return i
        raise NA
    best = None
    for i, v in enumerate(vals):
        if v is None or isinstance(v, Err):
            continue
        if compare(v, key) <= 0:
            best = i
        else:
            break
    if best is None:
        raise NA
    return best


def _vlookup(k, t, c, approx=True):
    i = int(number(scalar(c))) - 1
    if i < 0:
        raise VALUE
    return t.at(_lookup(t, k, not truth(scalar(approx)), True), i)


def _hlookup(k, t, r, approx=True):
    i = int(number(scalar(r))) - 1
    if i < 0:
        raise VALUE
    return t.at(i, _lookup(t, k, not truth(scalar(approx)), False))


def _match(k, t, mode=1.0):
    vert = t.shape[1] == 1
    mode = number(scalar(mode))
    if mode < 0:
        best = None
        for i, v in enumerate(t.column(0) if vert else t.row(0)):
            if v is not None and compare(v, scalar(k)) >= 0:
                best = i
            else:
                break
        if best is None:
            raise NA
        return best + 1.0
    return _lookup(t, k, mode == 0, vert) + 1.0


def _index(t, r, c=None):
    r = int(number(scalar(r)))
    c = int(number(scalar(c))) if c is not None else None
    if c is None:
        if t.shape[0] == 1 and t.shape[1] > 1:
            r, c = 1, r
        else:
            c = 1
    if r < 1 or c < 1:
        raise VALUE
    return t.at(r - 1, c - 1)


def _xlookup(k, look, ret, missing=None):
    vert = look.shape[1] == 1
    try:
        i = _lookup(look, k, True, vert)
    except Err:
        if missing is not None:
            return scalar(missing)
        raise
    return ret.at(i, 0) if vert else ret.at(0, i)


def _stat(args, need, fn):
    v = list(_nums(args))
    if len(v) < need:
        raise DIV0
    return fn(v)


def _var(v, d):
    m = math.fsum(v) / len(v)
    return math.fsum((x - m) ** 2 for x in v) / (len(v) - d)


def _median(v):
    v = sorted(v)
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def _rank(x, rng, asc=0.0):
    x = number(scalar(x))
    v = list(_nums([rng]))
    if x not in v:
        raise NA
    return 1.0 + sum(1 for y in v if (y < x if number(scalar(asc)) else y > x))


def _date(y, m, d):
    y, m, d = (int(number(scalar(x))) for x in (y, m, d))
    if y < 1900:
        y += 1900
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    try:
        return to_serial(dt.date(y, m, 1)) + d - 1
    except ValueError:
        raise NUM from None


def _pmt(rate, n, pv, fv=0.0, kind=0.0):
    rate, n, pv, fv, kind = (number(scalar(x)) for x in (rate, n, pv, fv, kind))
    if rate == 0:
        return -(pv + fv) / n
    k = (1 + rate) ** n
    return -(pv * k + fv) * rate / ((k - 1) * (1 + rate * (1 if kind else 0)))


def _fv(rate, n, pmt, pv=0.0, kind=0.0):
    rate, n, pmt, pv, kind = (number(scalar(x)) for x in (rate, n, pmt, pv, kind))
    if rate == 0:
        return -(pv + pmt * n)
    k = (1 + rate) ** n
    return -(pv * k + pmt * (1 + rate * (1 if kind else 0)) * (k - 1) / rate)


def _find(a, b, start=1.0, fold=False):
    a, b, s = text(scalar(a)), text(scalar(b)), int(number(scalar(start))) - 1
    i = (b.casefold().find(a.casefold(), s) if fold else b.find(a, s)) if s >= 0 else -1
    if i < 0:
        raise VALUE
    return i + 1.0


def _substitute(s, old, new, nth=None):
    s, old, new = (text(scalar(x)) for x in (s, old, new))
    if not old:
        return s
    if nth is None:
        return s.replace(old, new)
    n, i = int(number(scalar(nth))), -1
    for _ in range(n):
        i = s.find(old, i + 1)
        if i < 0:
            return s
    return s[:i] + new + s[i + len(old):]


def _safe_div(a, b):
    if b == 0:
        raise DIV0
    return a / b


def _edate(d, m, end=False):
    x = from_serial(number(scalar(d)))
    k = x.year * 12 + x.month - 1 + int(number(scalar(m)))
    y, mo = divmod(k, 12)
    last = to_serial(dt.date(y + (mo == 11), (mo + 1) % 12 + 1, 1)) - 1
    return last if end else min(last, to_serial(dt.date(y, mo + 1, 1)) + x.day - 1)


def _n1(f):
    return lambda x: float(f(number(scalar(x))))


def _t1(f):
    return lambda x: f(text(scalar(x)))


def _countblank(r):
    rows, cols = r.shape
    return float(rows * cols - sum(1 for v in r.cells() if v is not None and v != ""))


FUNCS = {
    "SUM": lambda *a: math.fsum(_nums(a)), "AVERAGE": lambda *a: _stat(a, 1, lambda v: math.fsum(v) / len(v)),
    "MIN": lambda *a: min(_nums(a), default=0.0), "MAX": lambda *a: max(_nums(a), default=0.0),
    "COUNT": lambda *a: float(sum(1 for v in _flat(a) if isinstance(v, (int, float)) and not isinstance(v, bool))),
    "COUNTA": lambda *a: float(sum(1 for _ in _flat(a))), "COUNTBLANK": _countblank,
    "PRODUCT": lambda *a: math.prod(_nums(a)), "MEDIAN": lambda *a: _stat(a, 1, _median),
    "STDEV": lambda *a: _stat(a, 2, lambda v: math.sqrt(_var(v, 1))), "STDEV.S": lambda *a: _stat(a, 2, lambda v: math.sqrt(_var(v, 1))),
    "STDEVP": lambda *a: _stat(a, 1, lambda v: math.sqrt(_var(v, 0))), "STDEV.P": lambda *a: _stat(a, 1, lambda v: math.sqrt(_var(v, 0))),
    "VAR": lambda *a: _stat(a, 2, lambda v: _var(v, 1)), "VAR.S": lambda *a: _stat(a, 2, lambda v: _var(v, 1)),
    "LARGE": lambda r, k: sorted(_nums([r]), reverse=True)[int(number(scalar(k))) - 1],
    "SMALL": lambda r, k: sorted(_nums([r]))[int(number(scalar(k))) - 1], "RANK": _rank,
    "SUMIF": lambda r, c, s=None: math.fsum(v for i in _multi_if([(r, c)], r) for v in [_sum_at(s or r, i)] if v is not None),
    "COUNTIF": lambda r, c: float(sum(1 for _ in _multi_if([(r, c)], r))),
    "AVERAGEIF": lambda r, c, s=None: _stat([v for i in _multi_if([(r, c)], r) for v in [_sum_at(s or r, i)] if v is not None], 1,
                                            lambda v: math.fsum(v) / len(v)),
    "SUMIFS": lambda s, *p: math.fsum(v for i in _multi_if(list(zip(p[::2], p[1::2])), s) for v in [_sum_at(s, i)] if v is not None),
    "COUNTIFS": lambda *p: float(sum(1 for _ in _multi_if(list(zip(p[::2], p[1::2])), p[0]))),
    "SUMPRODUCT": lambda *a: _sumproduct(a),
    "ROUND": lambda x, n=0.0: _round(scalar(x), scalar(n), 0), "ROUNDUP": lambda x, n=0.0: _round(scalar(x), scalar(n), 1),
    "ROUNDDOWN": lambda x, n=0.0: _round(scalar(x), scalar(n), -1), "TRUNC": lambda x, n=0.0: _round(scalar(x), scalar(n), -1),
    "INT": _n1(math.floor), "ABS": _n1(abs), "SQRT": _n1(math.sqrt), "EXP": _n1(math.exp), "LN": _n1(math.log),
    "LOG10": _n1(math.log10), "LOG": lambda x, b=10.0: math.log(number(scalar(x))) / math.log(number(scalar(b))),
    "SIN": _n1(math.sin), "COS": _n1(math.cos), "TAN": _n1(math.tan), "ATAN": _n1(math.atan), "ASIN": _n1(math.asin),
    "ACOS": _n1(math.acos), "RADIANS": _n1(math.radians), "DEGREES": _n1(math.degrees), "PI": lambda: math.pi,
    "SIGN": _n1(lambda x: (x > 0) - (x < 0)), "EVEN": _n1(lambda x: math.copysign(math.ceil(abs(x) / 2) * 2, x)),
    "POWER": lambda a, b: _power(number(scalar(a)), number(scalar(b))),
    "MOD": lambda a, b: _mod(number(scalar(a)), number(scalar(b))),
    "CEILING": lambda x, s=1.0: _safe_div(number(scalar(x)), number(scalar(s))) and math.ceil(
        round(number(scalar(x)) / number(scalar(s)), 10)) * number(scalar(s)),
    "FLOOR": lambda x, s=1.0: _safe_div(number(scalar(x)), number(scalar(s))) and math.floor(
        round(number(scalar(x)) / number(scalar(s)), 10)) * number(scalar(s)),
    "AND": lambda *a: all([truth(v) for v in _flat(a) if not isinstance(v, str)]),
    "OR": lambda *a: any([truth(v) for v in _flat(a) if not isinstance(v, str)]),
    "XOR": lambda *a: sum(truth(v) for v in _flat(a)) % 2 == 1, "NOT": lambda x: not truth(scalar(x)),
    "TRUE": lambda: True, "FALSE": lambda: False, "NA": lambda: NA,
    "CONCATENATE": lambda *a: "".join(text(scalar(v)) for v in a), "CONCAT": lambda *a: "".join(text(v) for v in _flat(a)),
    "TEXTJOIN": lambda d, skip, *a: text(scalar(d)).join(text(v) for v in _flat(a) if v != "" or not truth(scalar(skip))),
    "LEN": lambda x: float(len(text(scalar(x)))), "UPPER": _t1(str.upper), "LOWER": _t1(str.lower), "PROPER": _t1(str.title),
    "TRIM": _t1(lambda s: " ".join(s.split())), "LEFT": lambda s, n=1.0: text(scalar(s))[:max(0, int(number(scalar(n))))],
    "RIGHT": lambda s, n=1.0: text(scalar(s))[-int(number(scalar(n))):] if int(number(scalar(n))) > 0 else "",
    "MID": lambda s, a, n: text(scalar(s))[max(0, int(number(scalar(a))) - 1):][:max(0, int(number(scalar(n))))],
    "FIND": lambda a, b, s=1.0: _find(a, b, s), "SEARCH": lambda a, b, s=1.0: _find(a, b, s, True),
    "SUBSTITUTE": _substitute, "REPT": lambda s, n: text(scalar(s)) * min(32767, max(0, int(number(scalar(n))))),
    "VALUE": lambda x: number(scalar(x)), "TEXT": lambda x, f: _text_fn(scalar(x), text(scalar(f))),
    "EXACT": lambda a, b: text(scalar(a)) == text(scalar(b)), "CHAR": lambda n: chr(int(number(scalar(n)))),
    "VLOOKUP": _vlookup, "HLOOKUP": _hlookup, "MATCH": _match, "INDEX": _index, "XLOOKUP": _xlookup,
    "ROWS": lambda r: float(r.shape[0]), "COLUMNS": lambda r: float(r.shape[1]),
    "ISNUMBER": lambda x: isinstance(scalar(x), (int, float)) and not isinstance(scalar(x), bool),
    "ISTEXT": lambda x: isinstance(scalar(x), str), "ISBLANK": lambda x: scalar(x) is None,
    "ISERROR": lambda x: isinstance(scalar(x), Err), "ISNA": lambda x: scalar(x) == NA,
    "TODAY": lambda: to_serial(dt.date.today()), "NOW": lambda: to_serial(dt.datetime.now()), "DATE": _date,
    "YEAR": _n1(lambda n: from_serial(n).year), "MONTH": _n1(lambda n: from_serial(n).month),
    "DAY": _n1(lambda n: from_serial(n).day), "HOUR": _n1(lambda n: from_serial(n).hour),
    "MINUTE": _n1(lambda n: from_serial(n).minute),
    "WEEKDAY": lambda d, k=1.0: float((from_serial(number(scalar(d))).weekday() + (1 if number(scalar(k)) == 1 else 0)) % 7
                                      + 1) if number(scalar(k)) in (1, 2) else VALUE,
    "EDATE": lambda d, m: _edate(d, m), "EOMONTH": lambda d, m: _edate(d, m, True),
    "DAYS": lambda a, b: number(scalar(a)) - number(scalar(b)), "PMT": _pmt, "FV": _fv,
}
LAZY = {"IF", "IFERROR", "IFNA", "CHOOSE", "IFS", "ROW", "COLUMN"}
VOLATILE = {"TODAY", "NOW"}
RAW_ERROR_OK = {"ISERROR", "ISNA", "ISNUMBER", "ISTEXT", "ISBLANK", "COUNT", "COUNTA", "NA"}


def _sum_at(rng, i):
    v = rng.reader.value(rng.sheet, rng.box[0] + i[0], rng.box[1] + i[1])
    if isinstance(v, Err):
        raise v
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _power(a, b):
    try:
        v = a ** b
    except ZeroDivisionError:
        raise DIV0 from None
    except OverflowError:
        raise NUM from None
    if isinstance(v, complex):
        raise NUM
    return v


def _mod(a, b):
    if b == 0:
        raise DIV0
    return a - b * math.floor(a / b)


def _sumproduct(a):
    if any(not isinstance(x, Range) or x.shape != a[0].shape for x in a):
        raise VALUE
    rd = a[0].reader
    rows = min(a[0].shape[0], max(rd.last_row(x.sheet) - x.box[0] + 1 for x in a))
    cols = min(a[0].shape[1], max(rd.last_col(x.sheet) - x.box[1] + 1 for x in a))
    return math.fsum(math.prod((_sum_at(x, (r, c)) or 0.0) for x in a) for r in range(rows) for c in range(cols))


def _text_fn(v, fmt):
    from .numfmt import format_code
    return format_code(v, fmt)


# ---------------------------------------------------------------- evaluation

def evaluate(ast, home, reader, at=(0, 0)):
    """home: sheet key the formula lives on. reader supplies values. Returns a value, never raises Err."""
    def ev(n):
        k = n[0]
        if k in ("num", "str", "bool"):
            return n[1]
        if k == "ref":
            x = n[1]
            if not x.valid():
                raise REF
            sheet = home if x.sheet is None else reader.sheet_key(x.sheet)
            if sheet is None:
                raise REF
            if x.single:
                v = reader.value(sheet, x.r1, x.c1)
                if isinstance(v, Err):
                    raise v
                return v
            return Range(sheet, x.box(), reader)
        if k == "bin":
            op, a, b = n[1], scalar(ev(n[2])), scalar(ev(n[3]))
            if op == "&":
                return text(a) + text(b)
            if op in ("=", "<>", "<", ">", "<=", ">="):
                c = compare(a, b)
                return {"=": c == 0, "<>": c != 0, "<": c < 0, ">": c > 0, "<=": c <= 0, ">=": c >= 0}[op]
            a, b = number(a), number(b)
            if op == "+":
                v = a + b
                return 0.0 if abs(v) < 1e-15 * max(abs(a), abs(b), 1e-300) else v
            if op == "-":
                v = a - b
                return 0.0 if abs(v) < 4e-16 * max(abs(a), abs(b), 1e-300) else v
            if op == "*":
                return a * b
            if op == "/":
                return _safe_div(a, b)
            return _power(a, b)
        if k == "neg":
            return -number(scalar(ev(n[1])))
        if k == "pct":
            return number(scalar(ev(n[1]))) / 100
        if k == "err":
            raise ERRORS[n[1]]
        if k == "empty":
            return None
        if k == "name":
            raise NAME
        return call(n[1], n[2])

    def soft(n):
        try:
            return ev(n)
        except Err as e:
            return e

    def call(f, args):
        if f == "IF":
            if not 2 <= len(args) <= 3:
                raise VALUE
            if truth(scalar(ev(args[0]))):
                v = scalar(ev(args[1]))
            else:
                v = scalar(ev(args[2])) if len(args) == 3 else False
            return 0.0 if v is None else v
        if f in ("IFERROR", "IFNA"):
            v = soft(args[0])
            v = _soft_scalar(v)
            bad = isinstance(v, Err) and (f == "IFERROR" or v == NA)
            return scalar(ev(args[1])) if bad else v
        if f == "IFS":
            for c, v in zip(args[::2], args[1::2]):
                if truth(scalar(ev(c))):
                    return scalar(ev(v))
            raise NA
        if f == "CHOOSE":
            i = int(number(scalar(ev(args[0]))))
            if not 1 <= i < len(args):
                raise VALUE
            return ev(args[i])
        if f in ("ROW", "COLUMN"):
            if args and args[0][0] == "ref":
                b = args[0][1].box()
                return float((b[0] if f == "ROW" else b[1]) + 1)
            return float(at[0 if f == "ROW" else 1] + 1)
        fn = FUNCS.get(f)
        if fn is None:
            raise NAME
        return fn(*[(soft if f in RAW_ERROR_OK else ev)(a) for a in args])
    try:
        v = _soft_scalar(ev(ast))
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return NUM
        if isinstance(v, int) and not isinstance(v, bool):
            return float(v)
        return 0.0 if v is None else v
    except Err as e:
        return ERRORS.get(e.code, e)
    except ZeroDivisionError:
        return DIV0
    except OverflowError:
        return NUM
    except (TypeError, AttributeError, IndexError):
        return VALUE                      # wrong number or kind of arguments
    except ValueError:
        return NUM


def _soft_scalar(v):
    try:
        return scalar(v)
    except Err as e:
        return e
