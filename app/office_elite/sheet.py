"""Spreadsheet session: sparse typed cells, dependency tracking, recalculation, structure edits, output."""
import bisect
import datetime as dt
import io
import re

from . import core
from . import formula as fx
from .formula import MAX_COLS, MAX_ROWS, Err
from .numfmt import code_of, is_date_code, show

DEF_W, DEF_H = 66.0, 18.0


class Cell:
    """raw is a number, bool, text or None. f is the formula text including '=', or None."""
    __slots__ = ("raw", "style", "f")

    def __init__(self, raw=None, style=None, f=None):
        self.raw, self.style, self.f = raw, style or {}, f

    def to_json(self):
        d = {}
        if self.f:
            d["f"] = self.f
        elif self.raw is not None:
            d["v"] = self.raw
        if self.style:
            d["s"] = self.style
        return d

    @property
    def empty(self):
        return self.raw is None and not self.f


class Sheet:
    def __init__(self, name):
        self.id, self.name = core.new_id(), name
        self.cells = {}
        self.vals = {}                # computed values of formula cells only
        self.colw, self.rowh = {}, {}
        self.auto = {}                # row heights that follow the content
        self.freeze = (0, 0)
        self.filter = None            # {"box": [r1,c1,r2,c2], "hide": {col: [text, ...]}}
        self.hidden = set()
        self.charts = []
        self._row_pos = self._col_pos = None

    def copy(self):
        s = Sheet.__new__(Sheet)
        s.id, s.name = self.id, self.name
        s.cells, s.vals, s.colw, s.rowh = dict(self.cells), {}, dict(self.colw), dict(self.rowh)
        s.auto, s.freeze, s.filter = dict(self.auto), self.freeze, self.filter
        s.hidden, s.charts = set(self.hidden), [dict(c) for c in self.charts]
        s._row_pos = s._col_pos = None
        return s

    # -- geometry in points. Only sizes that differ from the default are stored.
    def touch_geometry(self):
        self._row_pos = self._col_pos = None

    def _build(self, sizes, default):
        keys = sorted(sizes)
        extra, acc = [0.0], 0.0
        for k in keys:
            acc += sizes[k] - default
            extra.append(acc)
        return keys, extra

    def _rows(self):
        if self._row_pos is None:
            sizes = {**self.auto, **self.rowh}
            for r in self.hidden:
                sizes[r] = 0.0
            self._row_pos = self._build(sizes, DEF_H) + (sizes,)
        return self._row_pos

    def _cols(self):
        if self._col_pos is None:
            self._col_pos = self._build(self.colw, DEF_W) + (self.colw,)
        return self._col_pos

    def row_y(self, r):
        k, e, _ = self._rows()
        return r * DEF_H + e[bisect.bisect_left(k, r)]

    def col_x(self, c):
        k, e, _ = self._cols()
        return c * DEF_W + e[bisect.bisect_left(k, c)]

    def row_h(self, r):
        return self._rows()[2].get(r, DEF_H)

    def col_w(self, c):
        return self.colw.get(c, DEF_W)

    @staticmethod
    def _at(pos, fn, top):
        lo, hi = 0, top - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if fn(mid) <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def row_at(self, y):
        return self._at(max(0, y), self.row_y, MAX_ROWS)

    def col_at(self, x):
        return self._at(max(0, x), self.col_x, MAX_COLS)

    def value(self, r, c):
        cell = self.cells.get((r, c))
        if cell is None:
            return None
        return self.vals.get((r, c)) if cell.f else cell.raw

    def extent(self):
        """(rows, columns) that hold content."""
        rows = cols = 0
        for (r, c), x in self.cells.items():
            if not x.empty:
                rows, cols = max(rows, r + 1), max(cols, c + 1)
        return rows, cols

    def used(self):
        """Like extent, also counting formatted cells and charts, for printing."""
        rows = cols = 0
        for r, c in self.cells:
            rows, cols = max(rows, r + 1), max(cols, c + 1)
        for ch in self.charts:
            rows, cols = max(rows, self.row_at(ch["y"] + ch["h"]) + 1), max(cols, self.col_at(ch["x"] + ch["w"]) + 1)
        return rows, cols


# ---------------------------------------------------------------- typed input

_NUM = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")
_GROUPED = re.compile(r"[+-]?\d{1,3}(,\d{3})+(\.\d*)?")


def _parse_date(t):
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", t)
    if m:
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
        fmt = "datetime" if m[4] else "date"
        hh, mm, ss = int(m[4] or 0), int(m[5] or 0), int(m[6] or 0)
    else:
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})", t)
        if not m:
            return None
        y = int(m[3])
        y += 2000 if y < 50 else (1900 if y < 100 else 0)
        mo, d, fmt, hh, mm, ss = int(m[1]), int(m[2]), "date-us", 0, 0, 0
    try:
        return fx.to_serial(dt.datetime(y, mo, d, hh, mm, ss)), fmt
    except ValueError:
        return None


def parse_input(t, plain=False):
    """Typed text to (value, style changes). plain is for CSV: only unambiguous values convert."""
    if plain:
        if re.fullmatch(r"-?(0|[1-9]\d*)(\.\d+)?", t) and len(re.sub(r"\D", "", t).lstrip("0")) <= 15:
            frac = t.partition(".")[2]
            return float(t), ({"fmt": "0." + "0" * len(frac)} if frac.endswith("0") else {})
        if t in ("TRUE", "FALSE"):
            return t == "TRUE", {}
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
            d = _parse_date(t)
            if d:
                return d[0], {"fmt": d[1]}
        return t, {}
    if t.startswith("'"):
        return t[1:], {}
    s = t.strip()
    if _NUM.fullmatch(s):
        if len(re.sub(r"\D", "", s.lower().partition("e")[0]).lstrip("0")) > 15 or re.match(r"[+-]?0\d", s):
            return t, {}                       # card-like numbers and codes such as 007 stay text
        v = float(s)
        return (v, {}) if v not in (float("inf"), float("-inf")) else (t, {})
    if s.upper() in ("TRUE", "FALSE"):
        return s.upper() == "TRUE", {}
    if s.endswith("%") and (_NUM.fullmatch(s[:-1].strip()) or _GROUPED.fullmatch(s[:-1].strip())):
        return round(float(s[:-1].replace(",", "")) / 100, 14), {"fmt": "percent" if "." in s else "0%"}
    m = re.fullmatch(r"(-?)\$(-?)(.+)", s)
    if m and (_NUM.fullmatch(m[3]) or _GROUPED.fullmatch(m[3])):
        return float(m[3].replace(",", "")) * (-1 if m[1] or m[2] else 1), {"fmt": "currency"}
    if _GROUPED.fullmatch(s):
        return float(s.replace(",", "")), {"fmt": "number" if "." in s else "integer"}
    d = _parse_date(s)
    if d:
        return d[0], {"fmt": d[1]}
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", s)
    if m:
        return (int(m[1]) * 60 + int(m[2])) / 1440, {"fmt": "time"}
    return t, {}


def make_cell(t, old=None):
    """Cell from typed text, keeping the old cell's formatting."""
    style = dict(old.style) if old else {}
    if t == "":
        return Cell(None, style) if style else None
    if style.get("fmt") == "text":
        return Cell(t, style)
    if t.startswith("=") and len(t) > 1:
        return Cell(None, style, t)
    raw, ch = parse_input(t)
    if "fmt" in ch and style.get("fmt", "general") == "general":
        style["fmt"] = ch["fmt"]
    return Cell(raw, style)


def edit_text(cell):
    """What the formula bar shows."""
    if cell is None:
        return ""
    if cell.f:
        return cell.f
    v = cell.raw
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        code = code_of(cell.style.get("fmt"))
        if is_date_code(code) and v >= 0:
            return show(v, cell.style["fmt"]) if cell.style["fmt"] in ("date", "date-us", "time", "datetime") else show(v, "date")
        if "%" in code:
            return fx.general(round(v * 100, 10)) + "%"
        return repr(int(v)) if float(v).is_integer() and abs(v) < 1e15 else repr(v)
    if cell.style.get("fmt") != "text" and (v.startswith(("=", "'")) or not isinstance(parse_input(v)[0], str)):
        return "'" + v
    return v


# ---------------------------------------------------------------- session

class SheetSession(core.Session):
    kind = "spreadsheet"

    def __init__(self):
        super().__init__()
        self.sheets = [Sheet("Sheet1")]
        self.active = 0
        self.setup = {"paper": "Letter", "landscape": False, "grid": True, "fit": False, "headings": False}
        self.on_reset = lambda: None
        self._clear_deps()

    @property
    def sheet(self):
        self.active = max(0, min(self.active, len(self.sheets) - 1))
        return self.sheets[self.active]

    def by_id(self, sid):
        return self._ids[sid]

    # -- storage
    def to_json(self):
        out = []
        for s in self.sheets:
            d = {"id": s.id, "name": s.name, "cells": [[r, c, x.to_json()] for (r, c), x in sorted(s.cells.items())],
                 "colw": {str(k): v for k, v in s.colw.items()}, "rowh": {str(k): v for k, v in s.rowh.items()},
                 "freeze": list(s.freeze), "charts": s.charts}
            if s.filter:
                d["filter"] = {"box": s.filter["box"], "hide": {str(k): v for k, v in s.filter["hide"].items()}}
            out.append(d)
        return {"sheets": out, "active": self.active, "setup": self.setup}

    def load_json(self, d):
        self.sheets = []
        for x in d["sheets"]:
            s = Sheet(x["name"])
            s.id = x["id"]
            s.cells = {(r, c): Cell(float(v["v"]) if type(v.get("v")) is int else v.get("v"), v.get("s"), v.get("f"))
                       for r, c, v in x["cells"]}
            s.colw = {int(k): float(v) for k, v in x["colw"].items()}
            s.rowh = {int(k): float(v) for k, v in x["rowh"].items()}
            s.freeze = tuple(x.get("freeze", (0, 0)))
            s.charts = x.get("charts", [])
            f = x.get("filter")
            s.filter = {"box": f["box"], "hide": {int(k): v for k, v in f["hide"].items()}} if f else None
            self.sheets.append(s)
        if not self.sheets:
            raise core.OfficeError("This spreadsheet has no sheets.")
        self.active = d.get("active", 0)
        self.setup.update(d.get("setup", {}))
        self.rebuild()

    # -- dependency graph. A node is (sheet id, row, column).
    def _clear_deps(self):
        self._ids = {s.id: s for s in self.sheets}
        self._names = {s.name.lower(): s.id for s in self.sheets}
        self.prec = {}          # node: (single nodes, range list)
        self.single = {}        # node: set of formula nodes using it
        self.ranges = {}        # (sheet, col): {formula node: [(r1, r2)]}
        self.wide = {}          # sheet: {formula node: [box]} for ranges over 64 columns
        self.volatile = set()
        self._ext = {}

    def sheet_key(self, name):
        return self._names.get(name.lower())

    def _link(self, node, f):
        try:
            ast = fx.parse(f)
        except (fx.SyntaxProblem, RecursionError):
            return
        singles, boxes = [], []
        for x in fx.refs_of(ast):
            sid = node[0] if x.sheet is None else self.sheet_key(x.sheet)
            if sid is None or not x.valid():
                continue
            if x.single:
                n = (sid, x.r1, x.c1)
                singles.append(n)
                self.single.setdefault(n, set()).add(node)
            else:
                b = (sid,) + x.box()
                boxes.append(b)
                if b[4] - b[2] > 64:
                    self.wide.setdefault(sid, {}).setdefault(node, []).append(b[1:])
                else:
                    for c in range(b[2], b[4] + 1):
                        self.ranges.setdefault((sid, c), {}).setdefault(node, []).append((b[1], b[3]))
        self.prec[node] = (singles, boxes)
        if any(name + "(" in f.upper().replace(" ", "") for name in fx.VOLATILE):
            self.volatile.add(node)

    def _unlink(self, node):
        p = self.prec.pop(node, None)
        self.volatile.discard(node)
        if not p:
            return
        for n in p[0]:
            self.single.get(n, set()).discard(node)
        for b in p[1]:
            if b[4] - b[2] > 64:
                self.wide.get(b[0], {}).pop(node, None)
            else:
                for c in range(b[2], b[4] + 1):
                    self.ranges.get((b[0], c), {}).pop(node, None)

    def dependents(self, node):
        sid, r, c = node
        out = set(self.single.get(node, ()))
        for n, spans in self.ranges.get((sid, c), {}).items():
            if any(a <= r <= b for a, b in spans):
                out.add(n)
        for n, boxes in self.wide.get(sid, {}).items():
            if any(a <= r <= d and b <= c <= e for a, b, d, e in boxes):
                out.add(n)
        return out

    # -- value reader used by formulas
    def value(self, sid, r, c):
        return self._ids[sid].value(r, c)

    def _extent(self, sid):
        e = self._ext.get(sid)
        if e is None:
            cells = self._ids[sid].cells
            e = self._ext[sid] = (max((k[0] for k in cells), default=0), max((k[1] for k in cells), default=0))
        return e

    def last_row(self, sid):
        return self._extent(sid)[0]

    def last_col(self, sid):
        return self._extent(sid)[1]

    def iter_box(self, sid, box):
        s = self._ids[sid]
        r1, c1, r2, c2 = box
        r2, c2 = min(r2, self.last_row(sid)), min(c2, self.last_col(sid))
        cells = s.cells
        if (r2 - r1 + 1) * (c2 - c1 + 1) > len(cells) * 2:
            keys = sorted(k for k in cells if r1 <= k[0] <= r2 and c1 <= k[1] <= c2)
        else:
            keys = ((r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1))
        for k in keys:
            x = cells.get(k)
            if x is not None:
                v = s.vals.get(k) if x.f else x.raw
                if v is not None:
                    yield v

    # -- recalculation
    def rebuild(self):
        """Rebuild all links and values, after loading or a structure change."""
        self._clear_deps()
        nodes = []
        for s in self.sheets:
            s.vals.clear()
            s.touch_geometry()
            for (r, c), x in s.cells.items():
                if x.f:
                    n = (s.id, r, c)
                    nodes.append(n)
                    self._link(n, x.f)
        self._calc(set(nodes))
        for s in self.sheets:
            s.auto.clear()
            self._fit(s, s.cells)
            self.apply_filter(s)

    def recalc(self, changed):
        """Recalculate everything that depends on the changed nodes."""
        dirty, stack = set(), list(changed) + list(self.volatile)
        seen = set()
        while stack:
            n = stack.pop()
            if n in seen:
                continue
            seen.add(n)
            x = self._ids[n[0]].cells.get(n[1:])
            if x is not None and x.f:
                dirty.add(n)
            stack.extend(self.dependents(n))
        self._calc(dirty)
        for s in self.sheets:
            if s.filter:
                self.apply_filter(s)
        return dirty

    def _calc(self, dirty):
        """Topological evaluation. Whatever cannot be ordered is part of, or fed by, a circle."""
        waits, users = {}, {}
        for n in dirty:
            for d in self.dependents(n):
                if d in dirty:
                    users.setdefault(n, []).append(d)
                    waits[d] = waits.get(d, 0) + 1
        ready = [n for n in dirty if not waits.get(n)]
        done = 0
        while ready:
            n = ready.pop()
            done += 1
            sid, r, c = n
            s = self._ids[sid]
            try:
                s.vals[(r, c)] = fx.evaluate(fx.parse(s.cells[(r, c)].f), sid, self, (r, c))
            except (fx.SyntaxProblem, RecursionError):
                s.vals[(r, c)] = Err("#ERROR!")
            for d in users.get(n, ()):
                waits[d] -= 1
                if not waits[d]:
                    ready.append(d)
        if done < len(dirty):
            for n in dirty:
                if waits.get(n):
                    self._ids[n[0]].vals[n[1:]] = fx.CIRC

    # -- edits
    def _put(self, sid, cells):
        s = self._ids[sid]
        for k, x in cells.items():
            n = (sid,) + k
            old = s.cells.get(k)
            if old is not None and old.f:
                self._unlink(n)
                s.vals.pop(k, None)
            if x is None or (x.empty and not x.style):
                s.cells.pop(k, None)
            else:
                s.cells[k] = x
                if x.f:
                    self._link(n, x.f)
        self._ext.pop(sid, None)
        self._fit(s, cells)
        self.recalc([(sid,) + k for k in cells])

    def set_cells(self, sheet, cells, label="Edit cells", merge=None):
        """Reversibly set {(row, col): Cell or None}."""
        sid = sheet.id
        old = {k: sheet.cells.get(k) for k in cells}
        cells = dict(cells)
        self._put(sid, cells)
        self.undo.push(label, lambda: self._put(sid, old), lambda: self._put(sid, cells), merge, cost=200 * len(cells))

    def _restore(self, state):
        """Install a structure snapshot. The live sheets are always private copies of it."""
        self.sheets = [s.copy() for s in state[0]]
        self.active, self.setup = state[1], dict(state[2])
        self.rebuild()
        self.on_reset()

    def change(self, label, fn, light=False):
        """Run fn() that changes sheets, columns, charts or settings, as one reversible step."""
        before = ([s.copy() for s in self.sheets], self.active, dict(self.setup))
        out = fn()
        if light:
            for s in self.sheets:
                s.touch_geometry()
                self.apply_filter(s)
        else:
            self.rebuild()
        after = ([s.copy() for s in self.sheets], self.active, dict(self.setup))
        n = sum(len(s.cells) for s in self.sheets)
        self.undo.push(label, lambda: self._restore(before), lambda: self._restore(after), cost=150 * n + 2000)
        return out

    def structure(self, sheet, axis, at, count):
        """Insert (count > 0) or delete (count < 0) rows or columns, moving every reference to them."""
        def go():
            end = at - count
            i = 0 if axis == "r" else 1

            def where(k):
                p = k[i]
                if count < 0 and at <= p < end:
                    return None
                p += count if p >= at else 0
                if p >= (MAX_ROWS, MAX_COLS)[i]:
                    return None
                return (p, k[1]) if i == 0 else (k[0], p)
            sheet.cells = {q: x for q, x in ((where(k), x) for k, x in sheet.cells.items()) if q}
            sizes = sheet.rowh if axis == "r" else sheet.colw
            moved = {}
            for k, v in sizes.items():
                if not (count < 0 and at <= k < end):
                    moved[k + (count if k >= at else 0)] = v
            if axis == "r":
                sheet.rowh = moved
            else:
                sheet.colw = moved
            for s in self.sheets:
                for k, x in list(s.cells.items()):
                    if x.f:
                        f = fx.shift_structure(x.f, s.name, sheet.name, axis, at, count)
                        if f != x.f:
                            s.cells[k] = Cell(None, x.style, f)
                for ch in s.charts:
                    ch["range"] = fx.shift_structure("=" + ch["range"], s.name, sheet.name, axis, at, count)[1:]
            if sheet.filter:
                b = fx.shift_structure("=" + _box_text(sheet.filter["box"]), sheet.name, sheet.name, axis, at, count)
                hide = sheet.filter["hide"]
                if axis == "c":
                    hide = {k + (count if k >= at else 0): v for k, v in hide.items() if not (count < 0 and at <= k < end)}
                sheet.filter = None if "#REF!" in b else {"box": list(parse_box(b[1:])), "hide": hide}
        self.change(("Insert " if count > 0 else "Delete ") + ("rows" if axis == "r" else "columns"), go)

    # -- row heights that follow font size and wrapped text
    def _fit(self, s, keys):
        rows = set()
        for k in keys:
            x = s.cells.get(k)
            if k[0] in s.auto or (x is not None and (x.style.get("size", 10) > 11 or x.style.get("wrap")
                                                     or isinstance(x.raw, str) and "\n" in x.raw)):
                rows.add(k[0])
        if not rows:
            return
        need = {}
        for (r, c), x in s.cells.items():
            if r in rows and x.style:
                h = x.style.get("size", 10) * 1.55
                if x.style.get("wrap"):
                    from .textlayout import simple_layout, size_of
                    v = s.value(r, c)
                    if v is not None:
                        l = simple_layout(show(v, x.style.get("fmt")), x.style.get("size", 10), x.style.get("font"),
                                          x.style.get("b"), max(8, s.col_w(c) - 6))
                        h = max(h, size_of(l)[1] + 4)
                need[r] = max(need.get(r, 0), h)
        for r in rows:
            if need.get(r, 0) > DEF_H:
                s.auto[r] = need[r]
            else:
                s.auto.pop(r, None)
        s.touch_geometry()

    # -- filter and sort
    def apply_filter(self, s):
        hidden = set()
        if s.filter:
            r1, _, r2, _ = s.filter["box"]
            for c, texts in s.filter["hide"].items():
                off = set(texts)
                for r in range(r1 + 1, min(r2, max((k[0] for k in s.cells), default=0)) + 1):
                    if self.shown(s, r, c) in off:
                        hidden.add(r)
        if hidden != s.hidden:
            s.hidden = hidden
            s.touch_geometry()

    def shown(self, s, r, c):
        x = s.cells.get((r, c))
        return show(s.value(r, c), x.style.get("fmt")) if x else ""

    def sort(self, s, box, col, descending=False, header=False):
        """Sort whole rows of box. Relative references inside moved rows follow their row."""
        r1, c1, r2, c2 = box
        r1 += 1 if header else 0
        rows = list(range(r1, r2 + 1))

        def key(r):
            v = s.value(r, col)
            if isinstance(v, Err):
                return (3, 0)
            if isinstance(v, bool):
                return (2, v)
            if isinstance(v, str):
                return (1, v.casefold())
            return (0, v)
        full = [r for r in rows if s.value(r, col) not in (None, "")]
        blank = [r for r in rows if s.value(r, col) in (None, "")]      # blanks stay last both ways
        order = sorted(full, key=key, reverse=descending) + blank
        new = {}
        for to, frm in zip(rows, order):
            for c in range(c1, c2 + 1):
                x = s.cells.get((frm, c))
                if x is not None and x.f and to != frm:
                    x = Cell(None, x.style, fx.shift_copy(x.f, to - frm, 0))
                if x is not s.cells.get((to, c)):
                    new[(to, c)] = x
        if new:
            self.set_cells(s, new, "Sort")

    # -- charts
    def chart_data(self, home, spec):
        try:
            sid, box = self.resolve(home, spec["range"])
        except (KeyError, ValueError, fx.SyntaxProblem):
            return {"labels": [], "series": []}
        s = self._ids[sid]
        r1, c1, r2, c2 = box
        r2, c2 = min(r2, self.last_row(sid)), min(c2, self.last_col(sid))
        head, first = spec.get("header", True), spec.get("labels", True)
        num = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        rows = [r for r in range(r1 + (1 if head else 0), r2 + 1) if r not in s.hidden]
        labels = [self.shown(s, r, c1) for r in rows] if first else [str(i + 1) for i in range(len(rows))]
        series = [(self.shown(s, r1, c) if head else "Column " + fx.col_name(c), [num(s.value(r, c)) for r in rows])
                  for c in range(c1 + (1 if first else 0), c2 + 1)]
        return {"labels": labels, "series": series, "xs": [num(s.value(r, c1)) for r in rows] if first else None}

    def resolve(self, home, text):
        """'Sheet!A1:B9' to (sheet id, box)."""
        toks = fx.tokenize(text.strip())
        if len(toks) != 1 or toks[0][0] != "ref":
            raise ValueError(text)
        x = toks[0][1]
        sid = home.id if x.sheet is None else self.sheet_key(x.sheet)
        if sid is None or not x.valid():
            raise ValueError(text)
        return sid, x.box()

    # -- sheets
    def unique_name(self, base):
        have = {s.name.lower() for s in self.sheets}
        n, name = 1, base
        while name.lower() in have:
            n += 1
            name = f"{base}{n}" if base == "Sheet" else f"{base} {n}"
        return name

    def add_sheet(self):
        def go():
            n = len(self.sheets) + 1
            while f"sheet{n}" in self._names:
                n += 1
            self.sheets.insert(self.active + 1, Sheet(f"Sheet{n}"))
            self.active += 1
        self.change("New sheet", go)

    def rename(self, sheet, name):
        name = name.strip()
        if not name or len(name) > 31 or re.search(r"[\[\]:*?/\\!]", name) or name.startswith("'") or name.endswith("'"):
            raise core.OfficeError("Sheet names need 1 to 31 characters and cannot use [ ] : * ? / \\ or !")
        if any(s is not sheet and s.name.lower() == name.lower() for s in self.sheets):
            raise core.OfficeError(f"There is already a sheet named \u201c{name}\u201d.")

        def go():
            old, sheet.name = sheet.name, name
            for s in self.sheets:
                for k, x in list(s.cells.items()):
                    if x.f:
                        f = fx.rename_sheet(x.f, old, name)
                        if f != x.f:
                            s.cells[k] = Cell(None, x.style, f)
                for ch in s.charts:
                    ch["range"] = fx.rename_sheet("=" + ch["range"], old, name)[1:]
        self.change("Rename sheet", go)

    # -- output
    def export_text(self, s, r, c):
        """CSV text: full-precision numbers, dates and percents as displayed."""
        v = s.value(r, c)
        if v is None:
            return ""
        x = s.cells[(r, c)]
        fmt = x.style.get("fmt")
        if isinstance(v, float) and not isinstance(v, bool):
            code = code_of(fmt)
            if is_date_code(code):
                return show(v, fmt)
            if re.fullmatch(r"0\.0+", code):
                return show(v, fmt)
            return repr(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)
        return fx.text(v) if not isinstance(v, Err) else v.code

    def print_pages(self):
        from .sheetdraw import sheet_pages
        out = []
        for s in self.sheets:
            out += sheet_pages(self, s)
        return out or sheet_pages(self, self.sheet, force=True)

    def export_pdf(self):
        from .textlayout import write_pdf
        out = io.BytesIO()
        write_pdf(out, self.print_pages(), self.title)
        return out.getvalue()


def _box_text(b):
    return f"{fx.addr(b[0], b[1])}:{fx.addr(b[2], b[3])}"


box_text = _box_text


def parse_box(t):
    return fx.tokenize(t)[0][1].box()
