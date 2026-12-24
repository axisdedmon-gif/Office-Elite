"""Text layout and pagination on Pango. One point is one unit, so screen, preview, print and PDF
use the same line breaks and page breaks."""
import html

import cairo
import gi
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib, Pango, PangoCairo  # noqa: E402

from .textmodel import DEFAULT_STYLES, OBJ, Para, Table  # noqa: E402

SCALE = Pango.SCALE
_ctx = None
_families = None


# common Word fonts whose free twins have the same letter widths; the system shows the twin under either name
SAME_METRICS = {"Times New Roman": "Liberation Serif", "Arial": "Liberation Sans", "Courier New": "Liberation Mono",
                "Calibri": "Carlito", "Cambria": "Caladea"}
UI_ONLY = set()              # fonts bundled for the buttons, not offered for documents


def families():
    global _families
    if _families is None:
        have = {f.get_name() for f in PangoCairo.FontMap.get_default().list_families()} - UI_ONLY
        _families = sorted(have | {k for k, v in SAME_METRICS.items() if v in have}, key=str.lower)
    return _families


def default_font():
    have = set(families())
    for f in ("Liberation Sans", "Carlito", "Noto Sans", "DejaVu Sans"):
        if f in have:
            return f
    return "Sans"


def context():
    global _ctx
    if _ctx is None:
        _ctx = PangoCairo.FontMap.get_default().create_context()
        PangoCairo.context_set_resolution(_ctx, 72)
        fo = cairo.FontOptions()
        fo.set_hint_style(cairo.HINT_STYLE_NONE)
        fo.set_hint_metrics(cairo.HINT_METRICS_OFF)
        fo.set_antialias(cairo.ANTIALIAS_GRAY)
        PangoCairo.context_set_font_options(_ctx, fo)
        if hasattr(_ctx, "set_round_glyph_positions"):
            _ctx.set_round_glyph_positions(False)
    return _ctx


def rgb(color, default=(0, 0, 0)):
    try:
        c = color.lstrip("#")
        return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except (AttributeError, ValueError):
        return default


def markup_text(s):
    return html.escape("".join(c if c in "\t\n" or c >= " " else "\ufffd" for c in s), quote=False)


def simple_layout(text, size=10, font=None, bold=False, width=None, align=None, italic=False):
    """A plain Pango layout in point units, for labels, cells and charts."""
    l = Pango.Layout.new(context())
    d = Pango.FontDescription()
    d.set_family(font or default_font())
    d.set_size(int(size * SCALE))
    if bold:
        d.set_weight(Pango.Weight.BOLD)
    if italic:
        d.set_style(Pango.Style.ITALIC)
    l.set_font_description(d)
    if width is not None:
        l.set_width(int(width * SCALE))
        l.set_wrap(Pango.WrapMode.WORD_CHAR)
    if align:
        l.set_alignment({"left": Pango.Alignment.LEFT, "center": Pango.Alignment.CENTER,
                         "right": Pango.Alignment.RIGHT}[align])
    l.set_text(text, -1)
    return l


def size_of(layout):
    _, r = layout.get_extents()
    return r.width / SCALE, r.height / SCALE


# ---------------------------------------------------------------- pictures

_surfaces = {}


def load_pixbuf(data):
    # Loading through a stream lets gdk-pixbuf pick the decoder from the bytes.
    st = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data))
    pb = GdkPixbuf.Pixbuf.new_from_stream(st, None)
    return pb.apply_embedded_orientation() or pb


def pixbuf_surface(pb):
    from gi.repository import Gdk
    return Gdk.cairo_surface_create_from_pixbuf(pb, 1, None)


def media_surface(media, key):
    """Decoded cairo surface for an embedded picture (small cache), or None if it cannot be decoded."""
    if key in _surfaces:
        s = _surfaces.pop(key)
        _surfaces[key] = s
        return s
    data = media.get(key) if media else None
    s = None
    if data:
        try:
            s = pixbuf_surface(load_pixbuf(data))
            if key.endswith(".jpg"):        # keep photos compressed inside exported PDFs
                pb = load_pixbuf(data)
                raw = GdkPixbuf.Pixbuf.new_from_stream(
                    Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data)), None)
                if (raw.get_width(), raw.get_height()) == (pb.get_width(), pb.get_height()):
                    s.set_mime_data("image/jpeg", data)
        except GLib.Error:
            s = None
    _surfaces[key] = s
    while len(_surfaces) > 48:
        _surfaces.pop(next(iter(_surfaces)))
    return s


def draw_picture(cr, surface, x, y, w, h):
    cr.save()
    cr.rectangle(x, y, w, h)
    cr.clip()
    if surface is None:
        cr.set_source_rgb(.93, .94, .95)
        cr.paint()
        cr.set_source_rgb(.6, .64, .68)
        cr.set_line_width(1)
        cr.rectangle(x + .5, y + .5, w - 1, h - 1)
        cr.move_to(x, y)
        cr.line_to(x + w, y + h)
        cr.move_to(x + w, y)
        cr.line_to(x, y + h)
        cr.stroke()
    else:
        cr.translate(x, y)
        cr.scale(w / surface.get_width(), h / surface.get_height())
        cr.set_source_surface(surface, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD)
        cr.get_source().set_extend(cairo.EXTEND_PAD)
        cr.paint()
    cr.restore()


# ---------------------------------------------------------------- one paragraph

BULLETS = "\u2022\u25e6\u25aa"


def list_label(kind, level, n):
    if kind == "bullet":
        return BULLETS[level % 3]
    if level % 3 == 1:
        s = ""
        while n > 0:
            n, r = divmod(n - 1, 26)
            s = chr(97 + r) + s
        return s + "."
    if level % 3 == 2:
        out = ""
        for v, t in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"),
                     (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
            while n >= v:
                out += t
                n -= v
        return out + "."
    return f"{n}."


class Look:
    """Paragraph styles plus base font; bump `key` to invalidate cached layouts."""

    def __init__(self, styles=None, font=None, scale=1.0, color=None, cell=None):
        self.cell = Look({**(styles or {}), "body": {**(styles or {}).get("body", {}), **cell}}, font, scale, color) if cell else self
        self.styles = {k: dict(v) for k, v in DEFAULT_STYLES.items()}
        for k, v in (styles or {}).items():
            self.styles.setdefault(k, {}).update(v)
        self.font = font or default_font()
        self.scale = scale
        self.color = color
        self.key = (repr(sorted((k, sorted(v.items())) for k, v in self.styles.items())), self.font, scale, color)

    def style(self, para):
        return self.styles.get(para.attrs.get("style", "body"), self.styles["body"])


class ParaLayout:
    """Pango layout of one paragraph with line boxes in points."""

    def __init__(self, para, width, look):
        st = look.style(para)
        a = para.attrs
        self.para = para
        self.left = float(a.get("left", st.get("left", 0)))
        self.level = a.get("level", 0)
        self.list = a.get("list")
        align = a.get("align", st.get("align", "left"))
        first = float(a.get("first", 0 if self.list or align in ("center", "right") else st.get("first", 0)))
        if self.list:
            self.left += 18 * (self.level + 1)
        elif first < 0:                                    # hanging: the first line starts to the left of the rest
            self.left = max(0.0, self.left + first)
        self.sb = float(a.get("sb", st.get("sb", 0))) * look.scale
        self.drop = float(st.get("drop", 0))
        self.sa = float(a.get("sa", st.get("sa", 0))) * look.scale
        self.keep = bool(st.get("keep"))
        self.width = max(12.0, width - self.left)
        self.base = st
        self.size = st.get("size", 11) * look.scale
        l = self.layout = Pango.Layout.new(context())
        l.set_width(int(self.width * SCALE))
        l.set_wrap(Pango.WrapMode.WORD_CHAR)
        l.set_alignment({"center": Pango.Alignment.CENTER, "right": Pango.Alignment.RIGHT}.get(
            align, Pango.Alignment.LEFT))
        if align == "justify":
            l.set_justify(True)
        if first:
            l.set_indent(int(first * SCALE))
        d = Pango.FontDescription()
        d.set_family(st.get("font", look.font))
        d.set_size(int(self.size * SCALE))
        if st.get("b"):
            d.set_weight(Pango.Weight.BOLD)
        if st.get("i"):
            d.set_style(Pango.Style.ITALIC)
        l.set_font_description(d)
        self.color = st.get("color") or look.color or "#15191e"
        parts, self.images, char = [], [], 0
        for text, s in para.runs:
            m = markup_text(text)
            at = []
            if "b" in s:
                at.append('weight="%s"' % ("bold" if s["b"] else "normal"))
            if "i" in s:
                at.append('style="%s"' % ("italic" if s["i"] else "normal"))
            if s.get("u") or s.get("link"):
                at.append('underline="single"')
            if s.get("s"):
                at.append('strikethrough="true"')
            size = s.get("size", st.get("size", 11)) * look.scale
            if s.get("va") in ("super", "sub"):
                at.append('rise="%d"' % (size * (0.33 if s["va"] == "super" else -0.16) * SCALE))
                size *= 0.65
            if "size" in s or s.get("va"):
                at.append('size="%d"' % (size * SCALE))
            if s.get("font"):
                at.append('font_family="%s"' % html.escape(s["font"]))
            color = s.get("color") or ("#1a5fb4" if s.get("link") else None)
            if color:
                at.append('foreground="%s"' % html.escape(color))
            if s.get("hl"):
                at.append('background="%s"' % html.escape(s["hl"]))
            parts.append(f"<span {' '.join(at)}>{m}</span>" if at else m)
            if "img" in s:
                for k, ch in enumerate(text):
                    if ch == OBJ:
                        self.images.append((char + k, s["img"]))
            char += len(text)
        text = para.text
        self.text = text
        self.ascii = text.isascii()
        if not self.ascii:
            self.c2b, n = [0], 0
            for ch in text:
                n += len(ch.encode("utf-8", "surrogatepass"))
                self.c2b.append(n)
            self.b2c = {b: c for c, b in enumerate(self.c2b)}
        try:
            _, attrs, plain, _ = Pango.parse_markup("".join(parts), -1, "\0")
        except GLib.Error:
            attrs, plain = Pango.AttrList(), text
        for ci, img in self.images:
            r = Pango.Rectangle()
            w, h = self.image_size(img)
            r.x, r.y, r.width, r.height = 0, int(-h * SCALE), int(w * SCALE), int(h * SCALE)
            at = Pango.attr_shape_new(r, r)
            at.start_index = self.byte(ci)
            at.end_index = self.byte(ci + 1)
            attrs.insert(at)
        l.set_text(plain, -1)
        l.set_attributes(attrs)
        factor = float(a.get("ls", st.get("ls", 1.0)))
        self.lines = []          # (top, height, baseline, x, width, start byte, end byte, LayoutLine)
        y, it, i = 0.0, l.get_iter(), 0
        while True:
            ln = l.get_line_readonly(i)
            _, lo = it.get_line_extents()
            h = lo.height / SCALE
            asc = it.get_baseline() / SCALE - lo.y / SCALE
            has_img = any(ln.start_index <= self.byte(c) < ln.start_index + ln.length for c, _ in self.images)
            f = 1.0 if has_img else factor
            self.lines.append((y, h * f, y + asc + h * (f - 1) / 2, lo.x / SCALE, lo.width / SCALE,
                               ln.start_index, ln.start_index + ln.length, ln))
            y += h * f
            i += 1
            if not it.next_line():
                break
        self.height = y

    def image_size(self, img):
        w, h = float(img["w"]), float(img["h"])
        if w > self.width:
            w, h = self.width, h * self.width / w
        return max(1.0, w), max(1.0, h)

    def byte(self, c):
        return c if self.ascii else self.c2b[c]

    def char(self, b):
        if self.ascii:
            return b
        while b not in self.b2c and b > 0:
            b -= 1
        return self.b2c.get(b, 0)

    def line_of(self, off, prefer_end=False):
        b = self.byte(off)
        for i, ln in enumerate(self.lines):
            if b < ln[6] or i == len(self.lines) - 1 or (prefer_end and b == ln[6] and ln[6] > ln[5]):
                return i
            if b == ln[6] and self.lines[i + 1][5] > b:
                return i
        return 0

    def x_at(self, off, li):
        ln = self.lines[li]
        b = max(ln[5], min(self.byte(off), ln[6]))
        return ln[3] + ln[7].index_to_x(b, False) / SCALE

    def off_at(self, x, li):
        ln = self.lines[li]
        _, idx, trailing = ln[7].x_to_index(int((x - ln[3]) * SCALE))
        c = self.char(idx)
        if trailing:
            c = min(c + trailing, len(self.text))
        elif x > ln[3] + ln[4]:
            c = self.char(ln[6])
        # a click past the end of a wrapped line stays on that line
        end = self.char(ln[6])
        if c >= end and li < len(self.lines) - 1 and end > self.char(ln[5]) and self.text[end - 1:end] == " ":
            c = end - 1
        return c


def para_layout(para, width, look):
    key = (round(width, 3), look.key)
    c = para.cache
    if c is None:
        c = para.cache = {}
    pl = c.get(key)
    if pl is None:
        if len(c) > 5:                                     # the page itself and its live conversions
            c.clear()
        pl = c[key] = ParaLayout(para, width, look)
    return pl


# ---------------------------------------------------------------- placed lines

class Frag:
    """One text line at its place on a page."""
    __slots__ = ("page", "path", "pl", "li", "x", "y", "h", "label", "cell")

    def __init__(self, path, pl, li, x, y, h, label=None):
        self.page, self.path, self.pl, self.li = 0, path, pl, li
        self.x, self.y, self.h, self.label, self.cell = x, y, h, label, None


def draw_frag(cr, f, media):
    pl = f.pl
    top, _, base, lx, _, b0, b1, ln = pl.lines[f.li]
    y = f.y + base - top
    cr.set_source_rgb(*rgb(pl.color))
    if f.label:
        first = next(iter(pl.para.runs), ("", {}))[1]
        lab = simple_layout(f.label, min(first.get("size", pl.size), 60), pl.base.get("font"),
                            first.get("b", pl.base.get("b", False)))
        if first.get("color"):
            cr.set_source_rgb(*rgb(first["color"]))
        w, _ = size_of(lab)
        cr.move_to(f.x - max(w + 5, 15), y - lab.get_baseline() / SCALE)
        PangoCairo.show_layout(cr, lab)
        cr.set_source_rgb(*rgb(pl.color))
    cr.move_to(f.x + lx, y)
    PangoCairo.show_layout_line(cr, ln)
    for c, img in pl.images:
        b = pl.byte(c)
        if b0 <= b < b1:
            w, h = pl.image_size(img)
            draw_picture(cr, media_surface(media, img["m"]), f.x + pl.x_at(c, f.li), y - h, w, h)


class ListCounter:
    def __init__(self):
        self.n = {}

    def label(self, para):
        kind = para.attrs.get("list")
        if not kind:
            self.n.clear()
            return None
        lv = para.attrs.get("level", 0)
        for k in [k for k in self.n if k > lv]:
            del self.n[k]
        if kind == "number":
            self.n[lv] = self.n.get(lv, para.attrs.get("start", 1) - 1) + 1
        else:
            self.n.pop(lv, None)
        return list_label(kind, lv, self.n.get(lv, 1))


def stack_paras(items, x, y, width, look, counter=None, sb_first=False):
    """Lay paragraphs out in a column. items: (path, Para). Returns (frags, bottom)."""
    out = []
    counter = counter or ListCounter()
    for k, (path, para) in enumerate(items):
        pl = para_layout(para, width, look)
        label = counter.label(para)
        if k or sb_first:
            y += pl.sb
        for i, ln in enumerate(pl.lines):
            out.append(Frag(path, pl, i, x + pl.left, y + ln[0], ln[1], label if i == 0 else None))
        y += pl.height + pl.sa
    return out, (y - (pl.sa if items else 0))


class FragSet:
    """Hit testing and caret geometry over placed lines, shared by pages and slide boxes."""

    def __init__(self, frags):
        self.frags = frags
        self.by_path = {}
        for i, f in enumerate(frags):
            self.by_path.setdefault(f.path, []).append(i)

    def index_of(self, pos, prefer_end=False):
        path, off = pos
        idx = self.by_path.get(path)
        if not idx:
            return 0
        li = self.frags[idx[0]].pl.line_of(off, prefer_end)
        for i in idx:
            if self.frags[i].li == li:
                return i
        return idx[-1]

    def caret(self, pos, prefer_end=False):
        """(page, x, y, height) of the caret."""
        f = self.frags[self.index_of(pos, prefer_end)]
        return f.page, f.x + f.pl.x_at(pos[1], f.li), f.y, f.h

    def hit(self, page, x, y):
        best, score = None, None
        for f in self.frags:
            if f.page != page:
                continue
            dy = 0 if f.y <= y < f.y + f.h else min(abs(y - f.y), abs(y - f.y - f.h))
            if f.cell:
                cx, cy, cw, ch = f.cell
                inside = cx <= x < cx + cw and cy <= y < cy + ch
                s = (0 if inside else 1, dy, 0 if cx <= x < cx + cw else min(abs(x - cx), abs(x - cx - cw)))
            else:
                s = (0 if dy == 0 else 1, dy, 0)
            if score is None or s < score:
                best, score = f, s
        if best is None:
            return None
        return best.path, best.pl.off_at(x - best.x, best.li)

    def vertical(self, pos, direction, goal_x):
        """Position one line up or down, staying in the column of a table."""
        i = self.index_of(pos)
        f = self.frags[i]
        cands = [g for g in self.frags if ((g.page, g.y) > (f.page, f.y + .01) if direction > 0
                                           else (g.page, g.y) < (f.page, f.y - .01))]
        if not cands:
            return None

        def cost(g):
            col = 0
            if g.cell:
                cx, _, cw, _ = g.cell
                col = 0 if cx <= goal_x < cx + cw else 1
            same = 0 if g.path[:3] == f.path[:3] and len(g.path) == 4 else 1
            d = (g.page - f.page) * 1e5 + (g.y - f.y)
            return (same if len(f.path) == 4 else 0, abs(d) + col * 1e4)
        g = min(cands, key=cost)
        return g.path, g.pl.off_at(goal_x - g.x, g.li)

    def line_edge(self, pos, end):
        f = self.frags[self.index_of(pos)]
        ln = f.pl.lines[f.li]
        c = f.pl.char(ln[6] if end else ln[5])
        if end and f.li < len(f.pl.lines) - 1 and f.pl.text[c - 1:c] == " ":
            c -= 1
        return pos[0], c

    def selection_rects(self, a, b):
        """Yield (page, x, y, w, h) covering the selection a..b."""
        for f in self.frags:
            if not (a[0] <= f.path <= b[0]):
                continue
            ln = f.pl.lines[f.li]
            s, e = f.pl.char(ln[5]), f.pl.char(ln[6])
            lo = max(s, a[1]) if f.path == a[0] else s
            hi = min(e, b[1]) if f.path == b[0] else e
            if lo > hi or (lo == hi and (f.path == b[0] or lo != e or (f.path == a[0] and lo < a[1]))):
                if not (lo == hi == s == e and f.path != b[0]):
                    continue
            x0, x1 = f.pl.x_at(lo, f.li), f.pl.x_at(hi, f.li)
            if x1 < x0:
                x0, x1 = x1, x0
            if hi == e and f.li == len(f.pl.lines) - 1 and f.path != b[0]:
                x1 += 5                      # show that the paragraph end is included
            yield f.page, f.x + x0, f.y, x1 - x0, f.h


# ---------------------------------------------------------------- pages

NOTE_GAP = 14.0             # room for the short rule above footnotes


def table_fill(attrs, r):
    """Background of a table row that has no color of its own."""
    if attrs.get("header") and r == 0:
        return "#e6ebf1"
    if attrs.get("band") and r % 2 == 0:
        return "#f3f6f9"
    return None


PAPER = {"Letter": (612, 792), "Legal": (612, 1008), "A4": (595.28, 841.89), "A5": (419.53, 595.28),
         "Tabloid": (792, 1224)}


class Page:
    __slots__ = ("frags", "boxes", "lines", "notes", "foot")

    def __init__(self):
        self.frags, self.boxes = [], []     # boxes: (x, y, w, h, fill, border)
        self.lines = []                     # ruled tables: (x0, x1, y)
        self.notes, self.foot = [], 0.0     # footnote layouts and the height they take


class DocLayout(FragSet):
    """Paginated document. The editor, the preview, printing and PDF export all draw from this."""

    def __init__(self, blocks, page, look, media, notes=None, surname=""):
        """notes: {citation key: paragraph} for footnotes; surname fills {surname} in headers."""
        self.page, self.look, self.media = page, look, media
        self.notes, self.surname = notes or {}, surname
        self.pw, self.ph = page["w"], page["h"]
        self.ml, self.mt, self.mr, self.mb = page["margins"]
        self.pages = [Page()]
        self.y = self.mt
        self.bottom = self.ph - self.mb
        self.width = max(36.0, self.pw - self.ml - self.mr)
        counter = ListCounter()
        for i, b in enumerate(blocks):
            if isinstance(b, Table):
                counter = ListCounter()
                self._table(i, b)
            else:
                self._para(blocks, i, b, counter)
        frags = []
        for n, p in enumerate(self.pages):
            for f in p.frags:
                f.page = n
                frags.append(f)
        super().__init__(frags)

    def _new_page(self):
        self.pages.append(Page())
        self.y = self.mt

    def _para(self, blocks, i, para, counter):
        pl = para_layout(para, self.width, self.look)
        label = counter.label(para)
        empty = not self.pages[-1].frags and not self.pages[-1].boxes
        if (para.attrs.get("pb") or pl.base.get("pb")) and i > 0 and (self.pages[-1].frags or self.pages[-1].boxes):
            self._new_page()
            empty = True
        self.y += pl.drop
        if not empty:
            self.y += pl.sb
            need = pl.lines[0][1] + (pl.lines[1][1] if len(pl.lines) == 2 or len(pl.lines) == 3 else 0)
            if pl.keep and i + 1 < len(blocks) and isinstance(blocks[i + 1], Para):
                nx = para_layout(blocks[i + 1], self.width, self.look)   # headings stay with their text
                need = pl.height + pl.sa + nx.sb + sum(x[1] for x in nx.lines[:2])
            if self.y + need > self.bottom + .01 and need < self.bottom - self.mt:
                self._new_page()
        marks = self._marks(para, pl)
        for k, ln in enumerate(pl.lines):
            foot = [n for b, n in marks if ln[5] <= b < ln[6]]
            extra = sum(n.height + n.sa for n in foot) + (NOTE_GAP if foot and not self.pages[-1].notes else 0)
            if self.y + ln[1] + extra > self.bottom - self.pages[-1].foot + .01 and self.pages[-1].frags and self.y > self.mt:
                self._new_page()
            if foot:
                self._foot(foot)
            self.pages[-1].frags.append(Frag((i,), pl, k, self.ml + pl.left, self.y, ln[1], label if k == 0 else None))
            self.y += ln[1]
        self.y += pl.sa

    def _marks(self, para, pl):
        """[(byte offset, footnote layout)] of the citations in a paragraph."""
        out, pos, last = [], 0, None
        for t, st in para.runs if self.notes else ():
            c = st.get("cite")
            if c and c["n"] != last and c["n"] in self.notes:
                out.append((pl.byte(pos), para_layout(self.notes[c["n"]], self.width, self.look)))
            last = c["n"] if c else None
            pos += len(t)
        return out

    def _foot(self, notes):
        p = self.pages[-1]
        if not p.notes:
            p.foot = NOTE_GAP
        p.notes += notes
        p.foot += sum(n.height + n.sa for n in notes)

    def _table(self, i, t):
        pad = 4.0
        rules = t.attrs.get("rules")
        self.y += 2
        for r, row in enumerate(t.rows):
            cells, x = [], self.ml
            for c, cell in enumerate(row):
                w = t.widths[c] * self.width
                look = self.look.cell
                frags, bottom = stack_paras([((i, r, c, p), q) for p, q in enumerate(cell.paras)],
                                            x + pad, 0, w - 2 * pad, look)
                fill = cell.attrs.get("bg") or table_fill(t.attrs, r)
                cells.append([x, w, frags, bottom, fill])
                x += w
            h = max(c[3] for c in cells) + 2 * pad
            foot = [n for row_ in [row] for cell in row_ for q in cell.paras for _, n in self._marks(q, para_layout(q, 100, self.look.cell))]
            if foot:
                h += sum(n.height + n.sa for n in foot) + NOTE_GAP
            room = self.bottom - self.pages[-1].foot - self.y
            if h > room and self.y > self.mt + .5 and (h <= self.bottom - self.mt or room < 40):
                self._new_page()
            if foot:
                self._foot(foot)
            done = [0.0] * len(cells)        # how much of each cell is already placed
            while True:
                room = self.bottom - self.pages[-1].foot - self.y - 2 * pad
                part, more = 0.0, False
                placed = []
                for k, (x, w, frags, _, fill) in enumerate(cells):
                    start, used, n = done[k], 0.0, 0
                    for f in frags:
                        end = f.y + f.h - start
                        if end > room + .01 and n:
                            break
                        f.y = self.y + pad + f.y - start
                        used = max(used, end)
                        placed.append((k, f))
                        n += 1
                    cells[k][2] = frags[n:]
                    if cells[k][2]:
                        done[k] = cells[k][2][0].y
                        more = True
                    part = max(part, used)
                ph = part + 2 * pad
                page = self.pages[-1]
                for x, w, _, _, fill in cells:
                    page.boxes.append((x, self.y, w, ph, fill, "#8b97a5" if not (t.attrs.get("plain") or rules) else None))
                if rules:
                    x0, x1 = self.ml, self.ml + self.width
                    page.lines += [(x0, x1, self.y)] * (r < 2) + [(x0, x1, self.y + ph)] * (r == len(t.rows) - 1 and not more)
                for k, f in placed:
                    f.cell = (cells[k][0], self.y, cells[k][1], ph)
                    page.frags.append(f)
                self.y += ph
                if not more:
                    break
                self._new_page()
        self.y += 8

    def draw_page(self, cr, n, background=True):
        if background:
            cr.set_source_rgb(1, 1, 1)
            cr.rectangle(0, 0, self.pw, self.ph)
            cr.fill()
        p = self.pages[n]
        for x, y, w, h, fill, _ in p.boxes:
            if fill:
                cr.set_source_rgb(*rgb(fill))
                cr.rectangle(x, y, w, h)
                cr.fill()
        cr.set_line_width(.6)
        for x, y, w, h, _, border in p.boxes:
            if border:
                cr.set_source_rgb(*rgb(border))
                cr.rectangle(x, y, w, h)
                cr.stroke()
        if p.lines:
            cr.set_source_rgb(0, 0, 0)
            cr.set_line_width(.8)
            for x0, x1, y in p.lines:
                cr.move_to(x0, y)
                cr.line_to(x1, y)
            cr.stroke()
        for f in p.frags:
            draw_frag(cr, f, self.media)
        if p.notes:
            y = self.bottom - p.foot + NOTE_GAP
            cr.set_source_rgb(0, 0, 0)
            cr.set_line_width(.6)
            cr.move_to(self.ml, y - NOTE_GAP + 5)
            cr.line_to(self.ml + 144, y - NOTE_GAP + 5)
            cr.stroke()
            for q in p.notes:
                for k, ln in enumerate(q.lines):
                    draw_frag(cr, Frag(None, q, k, self.ml + q.left, y + ln[0], ln[1]), self.media)
                y += q.height + q.sa
        self._running(cr, n, self.page.get("header"), True)
        self._running(cr, n, self.page.get("footer"), False)

    def _running(self, cr, n, spec, top):
        if not spec or not spec.get("text") or (n == 0 and self.page.get("skip_first")):
            return
        text = spec["text"].replace("{page}", str(n + self.page.get("first_number", 1))).replace(
            "{pages}", str(len(self.pages))).replace("{surname}", self.surname).strip()
        l = simple_layout(text, spec.get("size", 9), self.look.font, width=self.width, align=spec.get("align", "center"))
        _, h = size_of(l)
        cr.set_source_rgb(*((0, 0, 0) if "size" in spec else (.3, .34, .39)))
        cr.move_to(self.ml, spec["y"] if top and "y" in spec else max(6, self.mt / 2 - h / 2) if top else min(self.ph - h - 6, self.ph - self.mb / 2 - h / 2))
        PangoCairo.show_layout(cr, l)


def new_page_setup(paper=None):
    if paper is None:
        paper = "Letter"
    w, h = PAPER[paper]
    return {"paper": paper, "w": w, "h": h, "margins": [72, 72, 72, 72], "header": {"text": "", "align": "center"},
            "footer": {"text": "", "align": "center"}}


def write_pdf(out, pages, title=""):
    """pages: iterable of (width, height, draw(cr)). out: path or file object."""
    surface = None
    cr = None
    for w, h, draw in pages:
        if surface is None:
            surface = cairo.PDFSurface(out, w, h)
            if title:
                surface.set_metadata(cairo.PDF_METADATA_TITLE, title)
            surface.set_metadata(cairo.PDF_METADATA_CREATOR, "Office Elite")
            cr = cairo.Context(surface)
        else:
            surface.set_size(w, h)
        cr.save()
        draw(cr)
        cr.restore()
        cr.show_page()
    if surface is None:
        raise ValueError("nothing to export")
    surface.finish()
