"""Rich-text model shared by Documents and slide text.

Paragraphs, table cells and tables are immutable. An edit builds replacements and shares
everything else, so undo is a small splice and layouts can be cached per paragraph.

A position is (path, offset). path is (block,) for a paragraph or
(block, row, column, paragraph) for a paragraph inside a table cell. Offsets count characters.
"""
import re
import unicodedata

OBJ = "\ufffc"          # stands for one inline picture; its run style carries the picture record

STYLE_NAMES = [("body", "Body"), ("title", "Title"), ("subtitle", "Subtitle"), ("h1", "Heading 1"),
               ("h2", "Heading 2"), ("h3", "Heading 3"), ("quote", "Quote"), ("code", "Code")]
DEFAULT_STYLES = {
    "body": {"size": 11, "sa": 6, "ls": 1.15},
    "title": {"size": 26, "b": True, "sa": 4, "keep": True, "color": "#1f2a36"},
    "subtitle": {"size": 14, "color": "#5b6775", "sa": 12, "keep": True},
    "h1": {"size": 18, "b": True, "sb": 14, "sa": 6, "keep": True, "color": "#24456b"},
    "h2": {"size": 14, "b": True, "sb": 12, "sa": 4, "keep": True, "color": "#24456b"},
    "h3": {"size": 12, "b": True, "sb": 10, "sa": 4, "keep": True, "color": "#3b4754"},
    "quote": {"size": 11, "i": True, "left": 28, "sa": 8, "color": "#4a5561", "ls": 1.15},
    "code": {"size": 10, "font": "DejaVu Sans Mono", "sa": 4},
}


class Para:
    __slots__ = ("runs", "attrs", "text", "cache")

    def __init__(self, runs=(), attrs=None):
        out = []
        for text, style in runs:
            if not text:
                continue
            if out and out[-1][1] == style:
                out[-1] = (out[-1][0] + text, style)
            else:
                out.append((text, style))
        self.runs = tuple(out)
        self.attrs = attrs or {}
        self.text = "".join(t for t, _ in out)
        self.cache = None

    def __len__(self):
        return len(self.text)

    def slice(self, a, b):
        out, pos = [], 0
        for text, style in self.runs:
            s, e = max(a, pos), min(b, pos + len(text))
            if s < e:
                out.append((text[s - pos:e - pos], style))
            pos += len(text)
        return out

    def style_at(self, off):
        """Style that text typed at off should take (that of the character before it)."""
        pos = 0
        for text, style in self.runs:
            pos += len(text)
            if off <= pos:
                if "cite" in style:                         # words after a citation are ordinary words
                    return {}
                if "img" in style or ("link" in style and off == pos):
                    return {k: v for k, v in style.items() if k not in ("img", "link")}
                return style
        return {}

    def with_attrs(self, changes):
        a = dict(self.attrs)
        for k, v in changes.items():
            if v is None:
                a.pop(k, None)
            else:
                a[k] = v
        return Para(self.runs, a)

    def restyle(self, a, b, changes):
        mid = []
        for text, style in self.slice(a, b):
            s = dict(style)
            for k, v in changes.items():
                if v is None or v is False:
                    s.pop(k, None)
                    if v is False:
                        s[k] = False        # explicit "off" beats a bold paragraph style
                else:
                    s[k] = v
            mid.append((text, s))
        return Para(self.slice(0, a) + mid + self.slice(b, len(self)), self.attrs)

    def to_json(self):
        d = {"t": "p", "r": [[t, s] if s else [t] for t, s in self.runs]}
        if self.attrs:
            d["a"] = self.attrs
        return d

    @staticmethod
    def from_json(d):
        return Para([(r[0], r[1] if len(r) > 1 else {}) for r in d["r"]], dict(d.get("a", {})))


class Cell:
    __slots__ = ("paras", "attrs")

    def __init__(self, paras=None, attrs=None):
        self.paras = tuple(paras) if paras else (Para(),)
        self.attrs = attrs or {}


# table looks: attrs of the table for each choice in the menus
TABLE_LOOKS = [("Header", {"header": True}), ("Grid", {}), ("Banded", {"header": True, "band": True}),
               ("Lines", {"rules": True}), ("Plain", {"plain": True})]


class Table:
    __slots__ = ("rows", "widths", "attrs")

    def __init__(self, rows, widths, attrs=None):
        self.rows = tuple(tuple(r) for r in rows)
        total = sum(widths) or 1
        self.widths = tuple(w / total for w in widths)
        self.attrs = attrs or {}

    @staticmethod
    def blank(rows, cols, attrs=None):
        return Table([[Cell() for _ in range(cols)] for _ in range(rows)], [1] * cols, dict(attrs or {"header": True}))

    def with_cell(self, r, c, cell):
        rows = list(self.rows)
        row = list(rows[r])
        row[c] = cell
        rows[r] = tuple(row)
        return Table(rows, self.widths, self.attrs)

    def to_json(self):
        return {"t": "table", "w": list(self.widths), "a": self.attrs,
                "rows": [[{"p": [p.to_json() for p in c.paras], "a": c.attrs} for c in r] for r in self.rows]}

    @staticmethod
    def from_json(d):
        return Table([[Cell([Para.from_json(p) for p in c["p"]], c.get("a", {})) for c in r]
                      for r in d["rows"]], d["w"], d.get("a", {}))


def blocks_to_json(blocks):
    return [b.to_json() for b in blocks]


def blocks_from_json(data):
    return normalise(tuple(Table.from_json(d) if d.get("t") == "table" else Para.from_json(d) for d in data))


def normalise(blocks):
    """A caret must always have somewhere to go after a table."""
    if not blocks or isinstance(blocks[-1], Table):
        blocks = tuple(blocks) + (Para(),)
    return tuple(blocks)


# ---------------------------------------------------------------- addressing

def get(blocks, path):
    b = blocks[path[0]]
    return b if len(path) == 1 else b.rows[path[1]][path[2]].paras[path[3]]


def paths(blocks):
    for i, b in enumerate(blocks):
        if isinstance(b, Table):
            for r, row in enumerate(b.rows):
                for c, cell in enumerate(row):
                    for p in range(len(cell.paras)):
                        yield (i, r, c, p)
        else:
            yield (i,)


def _first_in(blocks, i):
    return (i, 0, 0, 0) if isinstance(blocks[i], Table) else (i,)


def _last_in(blocks, i):
    b = blocks[i]
    if isinstance(b, Table):
        r, c = len(b.rows) - 1, len(b.rows[-1]) - 1
        return (i, r, c, len(b.rows[r][c].paras) - 1)
    return (i,)


def next_path(blocks, path):
    if len(path) == 4:
        i, r, c, p = path
        t = blocks[i]
        if p + 1 < len(t.rows[r][c].paras):
            return (i, r, c, p + 1)
        if c + 1 < len(t.rows[r]):
            return (i, r, c + 1, 0)
        if r + 1 < len(t.rows):
            return (i, r + 1, 0, 0)
    i = path[0] + 1
    return _first_in(blocks, i) if i < len(blocks) else None


def prev_path(blocks, path):
    if len(path) == 4:
        i, r, c, p = path
        t = blocks[i]
        if p:
            return (i, r, c, p - 1)
        if c:
            return (i, r, c - 1, len(t.rows[r][c - 1].paras) - 1)
        if r:
            c = len(t.rows[r - 1]) - 1
            return (i, r - 1, c, len(t.rows[r - 1][c].paras) - 1)
    i = path[0] - 1
    return _last_in(blocks, i) if i >= 0 else None


def start_pos(blocks):
    return (_first_in(blocks, 0), 0)


def end_pos(blocks):
    p = _last_in(blocks, len(blocks) - 1)
    return (p, len(get(blocks, p)))


def clamp(blocks, pos):
    path, off = pos
    try:
        return (path, max(0, min(off, len(get(blocks, path)))))
    except (IndexError, AttributeError, TypeError):
        i = max(0, min(path[0], len(blocks) - 1))
        p = _first_in(blocks, i)
        return (p, 0)


def _joins(text, i):
    """True if there must be no caret stop between text[i-1] and text[i]."""
    ch, prev = text[i], text[i - 1]
    if unicodedata.combining(ch) or ch in "\u200d\ufe0f\ufe0e" or prev == "\u200d":
        return True
    if "\U0001f3fb" <= ch <= "\U0001f3ff":
        return True
    if "\U0001f1e6" <= ch <= "\U0001f1ff" and "\U0001f1e6" <= prev <= "\U0001f1ff":
        n = 0
        while i - 1 - n >= 0 and "\U0001f1e6" <= text[i - 1 - n] <= "\U0001f1ff":
            n += 1
        return n % 2 == 1
    return False


def step(blocks, pos, direction, word=False):
    path, off = pos
    text = get(blocks, path).text
    if direction > 0:
        if off >= len(text):
            n = next_path(blocks, path)
            return (n, 0) if n else pos
        if word:
            m = re.compile(r"\w+\s*|[^\w\s]+\s*|\s+").match(text, off)
            return (path, m.end())
        off += 1
        while off < len(text) and _joins(text, off):
            off += 1
    else:
        if off <= 0:
            n = prev_path(blocks, path)
            return (n, len(get(blocks, n))) if n else pos
        if word:
            m = re.search(r"(\w+|[^\w\s]+)?\s*$", text[:off])
            return (path, m.start() if m.start() < off else off - 1)
        off -= 1
        while off > 0 and _joins(text, off):
            off -= 1
    return (path, off)


def word_at(blocks, pos):
    path, off = pos
    text = get(blocks, path).text
    for m in re.finditer(r"\w+|\s+|[^\w\s]", text):
        if m.start() <= off < m.end():
            return (path, m.start()), (path, m.end())
    m = re.search(r"\w+$", text[:off])
    return ((path, m.start()), pos) if m else (pos, pos)


# ---------------------------------------------------------------- edits (pure functions)

def splice(blocks, path, count, paras):
    """Replace count paragraphs starting at path, inside the same container."""
    if len(path) == 1:
        i = path[0]
        return normalise(blocks[:i] + tuple(paras) + blocks[i + count:])
    i, r, c, p = path
    t = blocks[i]
    cell = t.rows[r][c]
    # tables do not nest: flatten anything that is not a paragraph
    flat = []
    for b in paras:
        if isinstance(b, Table):
            for row in b.rows:
                flat += [q for x in row for q in x.paras]
        else:
            flat.append(b)
    new = cell.paras[:p] + tuple(flat) + cell.paras[p + count:]
    return blocks[:i] + (t.with_cell(r, c, Cell(new, cell.attrs)),) + blocks[i + 1:]


def _shift(path, n):
    return path[:-1] + (path[-1] + n,)


def order(a, b):
    return (a, b) if a <= b else (b, a)


def same_container(a, b):
    return a[:-1] == b[:-1] and len(a) == len(b)


def cite_span(para, off):
    """(start, end) of the citation that has off strictly inside it, or None. Citations are edited as a whole."""
    pos, start, key = 0, 0, None
    for t, st in para.runs:
        k = st["cite"]["n"] if "cite" in st else None
        if k != key:
            start, key = pos, k
        pos += len(t)
        if k is not None and start < off < pos or k is not None and start < off == pos and _continues(para, pos, k):
            end = pos
            while _continues(para, end, k):
                end += next(len(t2) for p2, t2 in _starts(para) if p2 == end)
            return start, end
    return None


def _starts(para):
    p = 0
    for t, _ in para.runs:
        yield p, t
        p += len(t)


def _continues(para, at, key):
    p = 0
    for t, st in para.runs:
        if p == at:
            return "cite" in st and st["cite"]["n"] == key
        p += len(t)
    return False


def insert_text(blocks, pos, text, style):
    path, off = pos
    para = get(blocks, path)
    c = cite_span(para, off)
    if c:
        off = c[1]
    lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2029", "\n").split("\n")
    head, tail = para.slice(0, off), para.slice(off, len(para))
    if len(lines) == 1:
        return splice(blocks, path, 1, [Para(head + [(text, style)] + tail, para.attrs)]), (path, off + len(text))
    cont = {k: v for k, v in para.attrs.items() if k not in ("pb", "apb", "gen", "sid")}
    new = [Para(head + [(lines[0], style)], para.attrs)]
    new += [Para([(ln, style)], cont) for ln in lines[1:-1]]
    new.append(Para([(lines[-1], style)] + tail, cont))
    return splice(blocks, path, 1, new), (_shift(path, len(lines) - 1), len(lines[-1]))


def split_para(blocks, pos):
    path, off = pos
    para = get(blocks, path)
    if len(path) == 4 and path == (0, 0, 0, 0) and off == 0 and len(para) == 0 and path[0] == 0:
        return normalise((Para(),) + blocks), ((0,), 0)      # get above a table that starts the document
    attrs = {k: v for k, v in para.attrs.items() if k != "pb"}
    for k in ("apb", "gen", "sid"):
        attrs.pop(k, None)
    if off == len(para) and attrs.get("style") in ("title", "subtitle", "h1", "h2", "h3", "title2", "refhead", "author", "school",
                                                   "instructor", "course", "date"):
        attrs.pop("style")                                   # text after a heading is body text
    a = Para(para.slice(0, off), para.attrs)
    b = Para(para.slice(off, len(para)), attrs)
    return splice(blocks, path, 1, [a, b]), (_shift(path, 1), 0)


def expand_selection(blocks, a, b):
    """A selection that crosses a table edge takes the whole table."""
    a, b = order(a, b)
    if a[0][0] != b[0][0]:
        if len(a[0]) == 4:
            a = ((a[0][0], 0, 0, 0), 0)
        if len(b[0]) == 4:
            p = _last_in(blocks, b[0][0])
            b = (p, len(get(blocks, p)))
    return a, b


def delete_range(blocks, a, b):
    a, b = expand_selection(blocks, a, b)
    c = cite_span(get(blocks, a[0]), a[1])
    if c:
        a = (a[0], c[0])
    c = cite_span(get(blocks, b[0]), b[1])
    if c:
        b = (b[0], c[1])
    (pa, oa), (pb, ob) = a, b
    if same_container(pa, pb):
        first, last = get(blocks, pa), get(blocks, pb)
        if pa == pb:
            merged = Para(first.slice(0, oa) + first.slice(ob, len(first)), first.attrs)
        else:
            attrs = first.attrs
            if not oa:
                attrs = {k: v for k, v in last.attrs.items() if k != "pb"}
                if first.attrs.get("pb"):
                    attrs["pb"] = True
            merged = Para(first.slice(0, oa) + last.slice(ob, len(last)), attrs)
        return splice(blocks, pa, pb[-1] - pa[-1] + 1, [merged]), a
    if pa[0] == pb[0]:                      # several cells of one table: clear their text
        i = pa[0]
        t = blocks[i]
        for r, row in enumerate(t.rows):
            for c, cell in enumerate(row):
                if not (pa[1:3] <= (r, c) <= pb[1:3]):
                    continue
                paras = list(cell.paras)
                lo = pa[3] if (r, c) == pa[1:3] else 0
                hi = pb[3] if (r, c) == pb[1:3] else len(paras) - 1
                head = paras[lo].slice(0, oa) if (r, c) == pa[1:3] else []
                tail = paras[hi].slice(ob, len(paras[hi])) if (r, c) == pb[1:3] else []
                paras[lo:hi + 1] = [Para(head + tail, paras[lo].attrs)]
                t = t.with_cell(r, c, Cell(paras, cell.attrs))
        return blocks[:i] + (t,) + blocks[i + 1:], a
    head = blocks[pa[0]]
    tail = blocks[pb[0]]
    h = head.slice(0, oa) if isinstance(head, Para) else []
    t = tail.slice(ob, len(tail)) if isinstance(tail, Para) else []
    attrs = head.attrs if isinstance(head, Para) else (tail.attrs if isinstance(tail, Para) else {})
    new = normalise(blocks[:pa[0]] + (Para(h + t, attrs),) + blocks[pb[0] + 1:])
    return new, ((pa[0],), sum(len(x) for x, _ in h))


def ranges(blocks, a, b):
    """Yield (path, start, end) for every paragraph touched by a selection."""
    a, b = expand_selection(blocks, a, b)
    p = a[0]
    while p is not None and p <= b[0]:
        n = len(get(blocks, p))
        yield p, (a[1] if p == a[0] else 0), (b[1] if p == b[0] else n)
        p = next_path(blocks, p)


def map_paras(blocks, changes):
    """Apply {path: Para} in one pass."""
    top = list(blocks)
    for path, para in changes.items():
        if len(path) == 1:
            top[path[0]] = para
        else:
            i, r, c, p = path
            cell = top[i].rows[r][c]
            paras = list(cell.paras)
            paras[p] = para
            top[i] = top[i].with_cell(r, c, Cell(paras, cell.attrs))
    return tuple(top)


def style_range(blocks, a, b, changes):
    return map_paras(blocks, {p: get(blocks, p).restyle(s, e, changes)
                              for p, s, e in ranges(blocks, a, b) if s < e})


def para_range(blocks, a, b, changes):
    return map_paras(blocks, {p: get(blocks, p).with_attrs(changes) for p, _, _ in ranges(blocks, a, b)})


def extract(blocks, a, b):
    """A copy of the selection as a list of blocks."""
    a, b = expand_selection(blocks, a, b)
    (pa, oa), (pb, ob) = a, b
    if same_container(pa, pb):
        out = []
        for k in range(pb[-1] - pa[-1] + 1):
            p = _shift(pa, k)
            x = get(blocks, p)
            if isinstance(x, Table):
                out.append(x)
                continue
            s, e = (oa if k == 0 else 0), (ob if p == pb else len(x))
            out.append(Para(x.slice(s, e), x.attrs))
        return out
    if pa[0] == pb[0]:
        t = blocks[pa[0]]
        if pa[1] == pb[1] and pa[2] != pb[2]:
            rows = [t.rows[pa[1]][pa[2]:pb[2] + 1]]
            return [Table(rows, t.widths[pa[2]:pb[2] + 1], t.attrs)]
        return [Table(t.rows[pa[1]:pb[1] + 1], t.widths, t.attrs)]
    out = []
    for i in range(pa[0], pb[0] + 1):
        x = blocks[i]
        if isinstance(x, Para):
            x = Para(x.slice(oa if i == pa[0] else 0, ob if i == pb[0] else len(x)), x.attrs)
        out.append(x)
    return out


def insert_blocks(blocks, pos, new):
    """Paste blocks at pos, merging the first and last paragraphs into the text around it."""
    if not new:
        return blocks, pos
    path, off = pos
    para = get(blocks, path)
    c = cite_span(para, off)
    if c:
        off = c[1]
    head, tail = para.slice(0, off), para.slice(off, len(para))
    new = list(new)
    if len(new) == 1 and isinstance(new[0], Para):
        p = Para(head + list(new[0].runs) + tail, para.attrs if len(para) else {**new[0].attrs, **para.attrs})
        return splice(blocks, path, 1, [p]), (path, off + len(new[0]))
    if isinstance(new[0], Para):
        f = new[0]
        new[0] = Para(head + list(f.runs), para.attrs if off else f.attrs)
    elif head:
        new.insert(0, Para(head, para.attrs))
    last = new[-1]
    if isinstance(last, Para):
        end = len(last)
        new[-1] = Para(list(last.runs) + tail, last.attrs)
    else:
        end = 0
        new.append(Para(tail, para.attrs))
    out = splice(blocks, path, 1, new)
    n = len(new) if len(path) == 1 else len(out[path[0]].rows[path[1]][path[2]].paras) - \
        len(blocks[path[0]].rows[path[1]][path[2]].paras) + 1
    return out, (_shift(path, n - 1), end)


def plain_text(blocks, a=None, b=None):
    part = blocks if a is None else extract(blocks, a, b)
    out = []
    for x in part:
        if isinstance(x, Table):
            for row in x.rows:
                out.append("\t".join(" ".join(p.text for p in c.paras) for c in row))
        else:
            out.append(x.text)
    return "\n".join(out).replace(OBJ, "")


def find_all(blocks, needle, match_case=False, whole=False):
    if not needle:
        return []
    pat = re.escape(needle)
    if whole:
        pat = r"(?<!\w)" + pat + r"(?!\w)"
    rx = re.compile(pat, 0 if match_case else re.I)
    return [((p, m.start()), (p, m.end())) for p in paths(blocks) for m in rx.finditer(get(blocks, p).text)]


def used_media(blocks):
    out = set()
    for p in paths(blocks):
        for _, s in get(blocks, p).runs:
            if "img" in s:
                out.add(s["img"]["m"])
    return out


# ---------------------------------------------------------------- tables

def table_op(blocks, path, op):
    """Structure change at the table cell in path. Returns (blocks, caret)."""
    i, r, c, _ = path
    t = blocks[i]
    rows, widths = [list(x) for x in t.rows], list(t.widths)
    if op in ("row-above", "row-below"):
        at = r + (op == "row-below")
        rows.insert(at, [Cell(attrs=dict(x.attrs)) for x in rows[r]])
        r = at
    elif op in ("col-left", "col-right"):
        at = c + (op == "col-right")
        for row in rows:
            row.insert(at, Cell(attrs=dict(row[c].attrs)))
        widths.insert(at, widths[c])
        c = at
    elif op == "row-delete":
        if len(rows) == 1:
            op = "table-delete"
        else:
            del rows[r]
            r = min(r, len(rows) - 1)
    elif op == "col-delete":
        if len(widths) == 1:
            op = "table-delete"
        else:
            for row in rows:
                del row[c]
            del widths[c]
            c = min(c, len(widths) - 1)
    if op == "table-delete":
        out = normalise(blocks[:i] + blocks[i + 1:])
        return out, (_first_in(out, min(i, len(out) - 1)), 0)
    return blocks[:i] + (Table(rows, widths, t.attrs),) + blocks[i + 1:], ((i, r, c, 0), 0)
