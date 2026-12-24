"""PDF files: pages, marks, form answers, text, and writing the file again. No GTK here.

A PDF is opened as a list of pages. Each page points into the bytes it came from, so moving, turning or combining pages
never redraws them. Everything added on top (highlights, typed text, drawings, signatures) is a "mark": a plain dict in
points from the top left corner of the page as the file shows it. Saving writes marks as ordinary PDF annotations that other readers show,
and Office Elite finds its own marks again when the file is reopened.

Poppler draws pages and reads text; pikepdf (qpdf) writes files.
"""
import hashlib
import io
import json
import math
import os
import re
import tempfile
import threading
from collections import OrderedDict

import cairo

from . import core

BLACK_DPI = 200            # a page with blacked-out parts is saved as a picture at this resolution
BOXED = {"text", "image", "note", "rect", "ellipse", "black"}
LINES = {"highlight", "underline", "strike"}
NOTE = 20                  # a note's pin is this many points wide
NEEDS = "The PDF part of this copy is incomplete. Unpack the downloaded zip again, with all of its files."


def libs():
    """(Poppler, pikepdf), or an error that says what to install."""
    try:
        import gi
        gi.require_version("Poppler", "0.18")
        from gi.repository import Poppler
        import pikepdf
    except (ImportError, ValueError) as e:
        raise core.OfficeError(NEEDS) from e
    return Poppler, pikepdf


class PasswordNeeded(core.OfficeError):
    def __init__(self, wrong=False):
        super().__init__("That password does not open this file." if wrong else "This file is protected with a password.")
        self.wrong = wrong


# ---------------------------------------------------------------- geometry

def turned(w, h, t):
    """Matrix from the page as filed to the page turned clockwise by t degrees."""
    return {0: cairo.Matrix(), 90: cairo.Matrix(0, 1, -1, 0, h, 0), 180: cairo.Matrix(-1, 0, 0, -1, w, h),
            270: cairo.Matrix(0, -1, 1, 0, 0, w)}[t % 360]


def inverse(m):
    m = cairo.Matrix(*m)
    m.invert()
    return m


def map_box(m, x, y, w, h):
    a, b = m.transform_point(x, y), m.transform_point(x + w, y + h)
    return min(a[0], b[0]), min(a[1], b[1]), abs(a[0] - b[0]), abs(a[1] - b[1])


def mark_box(m):
    """(x, y, w, h) around a mark."""
    if m["t"] in BOXED:
        return m["x"], m["y"], m["w"], m["h"]
    if m["t"] in LINES:
        q = m["quads"]
        x0, y0 = min(a[0] for a in q), min(a[1] for a in q)
        return x0, y0, max(a[2] for a in q) - x0, max(a[3] for a in q) - y0
    pts = [p for path in m["paths"] for p in path]
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    return x0, y0, max(p[0] for p in pts) - x0, max(p[1] for p in pts) - y0


def moved(m, dx, dy):
    m = dict(m)
    if m["t"] in BOXED:
        m["x"], m["y"] = m["x"] + dx, m["y"] + dy
    elif m["t"] in LINES:
        m["quads"] = [[a + dx, b + dy, c + dx, d + dy] for a, b, c, d in m["quads"]]
    else:
        m["paths"] = [[[x + dx, y + dy] for x, y in p] for p in m["paths"]]
    return m


def resized(m, x, y, w, h):
    """The mark filling a new box. Lines and drawings are stretched."""
    m = dict(m)
    if m["t"] in BOXED:
        m.update(x=x, y=y, w=w, h=h)
        if m["t"] == "text":
            m.pop("auto", None)
        return m
    ox, oy, ow, oh = mark_box(m)
    kx, ky = w / ow if ow > .01 else 1, h / oh if oh > .01 else 1
    m["paths"] = [[[x + (px - ox) * kx, y + (py - oy) * ky] for px, py in p] for p in m["paths"]]
    return m


def turned_mark(m, w, h, t):
    """The same mark on a page that is filed turned by t degrees from now on."""
    if not t:
        return m
    k, m = turned(w, h, t), dict(m)
    q = lambda a, b, c, d: map_box(k, a, b, c - a, d - b)
    if m["t"] in BOXED:
        m["x"], m["y"], m["w"], m["h"] = map_box(k, m["x"], m["y"], m["w"], m["h"])
        m["r"] = (m.get("r", 0) - t) % 360
    elif m["t"] in LINES:
        m["quads"] = [[x, y, x + a, y + b] for x, y, a, b in (q(*v) for v in m["quads"])]
    else:
        m["paths"] = [[list(k.transform_point(*v)) for v in p] for p in m["paths"]]
    if m.get("hide"):
        m["hide"] = [[x, y, x + a, y + b, *v[4:]] for v in m["hide"] for x, y, a, b in [q(*v[:4])]]
    return m


# ---------------------------------------------------------------- drawing marks

def rgb(c):
    c = (c or "#000000").lstrip("#")
    return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))


def text_layout(cr, m, width=None):
    from gi.repository import Pango, PangoCairo
    l = PangoCairo.create_layout(cr)
    PangoCairo.context_set_resolution(l.get_context(), 72)     # sizes are points and one unit is one point
    fo = cairo.FontOptions()
    fo.set_hint_metrics(cairo.HINT_METRICS_OFF)
    fo.set_hint_style(cairo.HINT_STYLE_NONE)
    PangoCairo.context_set_font_options(l.get_context(), fo)
    fd = Pango.FontDescription()
    fd.set_family(m.get("font", "Liberation Sans"))
    fd.set_absolute_size(m.get("size", 12) * Pango.SCALE)
    if m.get("b"):
        fd.set_weight(Pango.Weight.BOLD)
    if m.get("i"):
        fd.set_style(Pango.Style.ITALIC)
    l.set_font_description(fd)
    l.set_text(m.get("text", ""), -1)
    if width and not m.get("auto"):
        l.set_width(int(width * Pango.SCALE))
        l.set_wrap(Pango.WrapMode.WORD_CHAR)
    l.set_alignment({"center": Pango.Alignment.CENTER, "right": Pango.Alignment.RIGHT}.get(m.get("align"), Pango.Alignment.LEFT))
    return l


def text_size(m, width=None):
    """(width, height) the words need."""
    from gi.repository import Pango
    cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))
    _, r = text_layout(cr, m, width).get_extents()
    return r.width / Pango.SCALE, r.height / Pango.SCALE


def draw_mark(cr, m, media, final=False):
    """Paint a mark in page points. final: as it goes into the file (a note's pin stays the reader's business)."""
    t = m["t"]
    cr.save()
    if t == "highlight":
        cr.set_operator(cairo.OPERATOR_MULTIPLY)
        cr.set_source_rgb(*rgb(m["color"]))
        for a, b, c, d in m["quads"]:
            cr.rectangle(a, b, c - a, d - b)
        cr.fill()
    elif t in ("underline", "strike"):
        cr.set_source_rgb(*rgb(m["color"]))
        for a, b, c, d in m["quads"]:
            k = max(.7, (d - b) * .06)
            y = b + (d - b) * (.9 if t == "underline" else .56)
            cr.rectangle(a, y, c - a, k)
        cr.fill()
    elif t in ("ink", "line", "arrow"):
        cr.set_source_rgb(*rgb(m["color"]))
        cr.set_line_width(m["width"])
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for p in m["paths"]:
            _path(cr, p, t == "ink")
            cr.stroke()
        if t == "arrow":
            (x0, y0), (x1, y1) = m["paths"][0][0], m["paths"][0][-1]
            a, s = math.atan2(y1 - y0, x1 - x0), 5 + m["width"] * 3
            cr.move_to(x1 - s * math.cos(a - .5), y1 - s * math.sin(a - .5))
            cr.line_to(x1, y1)
            cr.line_to(x1 - s * math.cos(a + .5), y1 - s * math.sin(a + .5))
            cr.stroke()
    elif t in ("rect", "ellipse"):
        x, y, w, h = mark_box(m)
        if t == "rect":
            cr.rectangle(x, y, w, h)
        elif w > .1 and h > .1:
            cr.save()
            cr.translate(x + w / 2, y + h / 2)
            cr.scale(w / 2, h / 2)
            cr.arc(0, 0, 1, 0, 2 * math.pi)
            cr.close_path()
            cr.restore()
        if m.get("fill"):
            cr.set_source_rgb(*rgb(m["fill"]))
            cr.fill_preserve()
        cr.set_source_rgb(*rgb(m["color"]))
        cr.set_line_width(m["width"])
        cr.stroke()
    elif t == "black":
        cr.set_source_rgb(0, 0, 0)
        cr.rectangle(*mark_box(m))
        cr.fill()
    elif t in ("text", "image", "note"):
        x, y, w, h = mark_box(m)
        r = m.get("r", 0)
        cr.translate(x, y)
        cr.transform(inverse(turned(w, h, r)))
        lw, lh = (w, h) if r % 180 == 0 else (h, w)
        if t == "text":
            if m.get("fill"):
                cr.set_source_rgb(*rgb(m["fill"]))
                cr.rectangle(0, 0, lw, lh)
                cr.fill()
            from gi.repository import PangoCairo
            cr.set_source_rgb(*rgb(m["color"]))
            PangoCairo.show_layout(cr, text_layout(cr, m, lw))
        elif t == "image":
            pic = _picture(m["key"], media)
            if pic:
                cr.scale(lw / pic.get_width(), lh / pic.get_height())
                cr.set_source_surface(pic)
                cr.paint()
        else:
            _pin(cr, m["color"])
    cr.restore()


def _path(cr, p, smooth):
    cr.move_to(*p[0])
    if len(p) == 1:
        cr.line_to(p[0][0] + .01, p[0][1])
    elif not smooth or len(p) < 3:
        for q in p[1:]:
            cr.line_to(*q)
    else:                                                  # through the middle of each step, so a drawn line has no corners
        for a, b in zip(p[1:-1], p[2:]):
            x0, y0 = cr.get_current_point()
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            cr.curve_to(x0 + (a[0] - x0) * 2 / 3, y0 + (a[1] - y0) * 2 / 3, mx + (a[0] - mx) * 2 / 3, my + (a[1] - my) * 2 / 3, mx, my)
        cr.line_to(*p[-1])


def _pin(cr, color):
    """The speech bubble that marks a note."""
    cr.set_line_width(1.2)
    cr.move_to(2, 3)
    for x, y in ((18, 3), (18, 14), (10, 14), (6, 18), (6, 14), (2, 14)):
        cr.line_to(x, y)
    cr.close_path()
    cr.set_source_rgb(*rgb(color))
    cr.fill_preserve()
    cr.set_source_rgb(.25, .3, .32)
    cr.stroke()
    for y, x in ((7, 15), (10, 12)):
        cr.move_to(5, y)
        cr.line_to(x, y)
    cr.stroke()


_pictures = OrderedDict()


def _picture(key, media):
    s = _pictures.get(key)
    if s is None:
        data = media.get(key)
        if data is None:
            return None
        s = _pictures[key] = surface_of(data)
        while len(_pictures) > 24:
            _pictures.popitem(False)
    return s


def pixbuf_of(data):
    from gi.repository import GdkPixbuf, GLib
    ld = GdkPixbuf.PixbufLoader()
    try:
        ld.write(data)
        ld.close()
    except GLib.Error as e:
        raise core.OfficeError("That picture could not be read: " + e.message) from e
    return ld.get_pixbuf().apply_embedded_orientation()


def surface_of(data):
    import numpy as np
    pb = pixbuf_of(data)
    w, h, n = pb.get_width(), pb.get_height(), pb.get_n_channels()
    a = np.frombuffer(pb.get_pixels(), np.uint8)
    a = np.lib.stride_tricks.as_strided(a, (h, w, n), (pb.get_rowstride(), n, 1))
    out = np.empty((h, w, 4), np.uint8)
    if n == 4:
        al = a[..., 3:4].astype(np.uint16)
        out[..., :3] = (a[..., 2::-1].astype(np.uint16) * al + 127) // 255
        out[..., 3] = a[..., 3]
    else:
        out[..., :3] = a[..., 2::-1]
        out[..., 3] = 255
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    st = s.get_stride()
    np.ndarray((h, st // 4, 4), np.uint8, s.get_data())[:, :w] = out
    s.mark_dirty()
    return s


# ---------------------------------------------------------------- words on a page

class Words:
    """The characters of a page in reading order, each with its box, from the file or from text recognition."""

    def __init__(self, text, boxes, fonts=()):
        self.text, self.boxes, self.fonts = text, boxes, fonts
        self._lines = None

    @property
    def lines(self):
        """[(first, last + 1, x0, y0, x1, y1)]: runs that sit on one line without a wide gap."""
        if self._lines is None:
            out, start, box, up = [], None, None, None     # up: the run goes up or down the page
            for i, ch in enumerate(self.text + "\n"):
                b = self.boxes[i] if i < len(self.boxes) else None
                if b is None or ch == "\n":
                    if start is not None:
                        out.append((start, i, *box))
                    start = box = up = None
                    continue
                if start is not None and ch.strip():
                    if up is None:
                        mx, my = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                        inside = box[0] - 1 <= mx <= box[2] + 1 and not box[1] <= my <= box[3]
                        up = inside and min(abs(b[1] - box[3]), abs(box[1] - b[3])) < (box[2] - box[0]) * 1.6 and abs(b[0] - box[0]) < 1.5
                    f = (lambda q: (q[1], q[0], q[3], q[2])) if up else (lambda q: q)
                    q, c = f(b), f(box)
                    h = max(c[3] - c[1], q[3] - q[1], 1)
                    if (not c[1] - h * .3 < (q[1] + q[3]) / 2 < c[3] + h * .3 or q[0] > c[2] + h * 1.6
                            or q[2] < c[0] - h * (1.6 if up else 1.5)):
                        out.append((start, i, *box))
                        start = box = up = None
                if start is None:
                    if ch.strip():
                        start, box = i, b
                elif ch.strip() or b[2] > b[0]:
                    box = (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
            self._lines = out
        return self._lines

    def at(self, x, y):
        """Index of the gap between characters nearest to a point."""
        best = None
        for a, b, x0, y0, x1, y1 in self.lines:
            dy = max(y0 - y, 0, y - y1)
            dx = max(x0 - x, 0, x - x1)
            d = dy * 3 + dx
            if best is None or d < best[0]:
                best = (d, a, b)
        if best is None:
            return 0
        _, a, b = best
        for i in range(a, b):
            if x < (self.boxes[i][0] + self.boxes[i][2]) / 2:
                return i
        return b

    def over(self, x, y):
        return any(x0 - 2 <= x <= x1 + 2 and y0 - 1 <= y <= y1 + 1 for _, _, x0, y0, x1, y1 in self.lines)

    def quads(self, a, b):
        """Boxes covering characters a to b, one for each line."""
        out = []
        for s, e, x0, y0, x1, y1 in self.lines:
            i, j = max(a, s), min(b, e)
            if i < j:
                bx = self.boxes[i:j]
                if y1 - y0 > (x1 - x0) * 1.5 and j - i < e - s and e - s > 1:      # a run going up or down
                    out.append([x0, min(k[1] for k in bx), x1, max(k[3] for k in bx)])
                else:
                    out.append([min(k[0] for k in bx), y0, max(k[2] for k in bx), y1])
        return out

    def word(self, i):
        t, n = self.text, len(self.text)
        i = min(i, max(0, n - 1))
        ok = lambda c: c.isalnum() or c in "'\u2019-_"
        a = b = i
        while a > 0 and ok(t[a - 1]):
            a -= 1
        while b < n and ok(t[b]):
            b += 1
        return a, max(b, min(n, a + 1))

    def font(self, i):
        """(name, size, color, underlined) of a character."""
        for a, b, name, size, color in self.fonts:
            if a <= i <= b:
                return name, size, color
        return "", 0, "#000000"


FOLD = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"}


def family(name):
    """An installed family for a PDF font's name, with bold and italic: "ABCDEF+TimesNewRomanPS-BoldMT" and so on."""
    from .textlayout import families
    n = re.sub(r"^[A-Z]{6}\+", "", name or "")
    low = n.lower().replace(" ", "")
    b, i = bool(re.search("bold|black|heavy|semibold|demi", low)), bool(re.search("italic|oblique", low))
    base = re.split(r"[-,]", n)[0]
    base = re.sub(r"(PSMT|PS|MT|Std|Pro)$", "", re.sub(r"(Bold|Italic|Oblique|Regular)+$", "", base))
    plain = re.sub(r"[^a-z0-9]", "", base.lower())
    have = {re.sub(r"[^a-z0-9]", "", f.lower()): f for f in families()}
    if plain in have:
        return have[plain], b, i
    for keys, names in ((("courier", "mono", "consol", "typewriter"), ("Courier New", "Liberation Mono")),
                        (("times", "roman", "serif", "georgia", "garamond", "cambria", "palatino", "book", "minion", "cmr", "nimbusrom"),
                         ("Times New Roman", "Liberation Serif")), (("",), ("Arial", "Liberation Sans"))):
        if any(k in low for k in keys) and not (keys[0] == "times" and "sans" in low):
            return next((f for f in names if f in families()), names[-1]), b, i
    return "Liberation Sans", b, i


# ---------------------------------------------------------------- the session

class Page:
    """One page in the file being made. Never changed in place; edits make a new one."""
    __slots__ = ("src", "n", "turn", "marks", "words", "id")

    def __init__(self, src, n, turn=0, marks=(), words=None, id=None):
        self.src, self.n, self.turn, self.marks, self.words, self.id = src, n, turn % 360, tuple(marks), words, id or core.new_id()

    def but(self, **k):
        d = {s: getattr(self, s) for s in self.__slots__}
        d.update(k)
        return Page(**d)

    @property
    def hides(self):
        """Boxes whose printed words are replaced by typed ones."""
        return tuple(tuple(q) for m in self.marks if m.get("hide") for q in m["hide"])


class PdfSession(core.Session):
    kind = "pdf"

    def __init__(self):
        super().__init__()
        self.pages, self.forms = (), {}
        self.password = ""
        self.locked = set()                                # what the file's owner does not allow: edit, copy, print
        self.notice = None
        self.on_reset = lambda: None
        self._lock = threading.RLock()
        self._docs, self._meta, self._words, self._stripped = {}, {}, OrderedDict(), OrderedDict()

    # -- opening
    @classmethod
    def from_bytes(cls, data, password=""):
        Poppler, pikepdf = libs()
        s = cls()
        try:
            pdf = pikepdf.open(io.BytesIO(data), password=password)
        except pikepdf.PasswordError:
            raise PasswordNeeded(bool(password)) from None
        except pikepdf.PdfError as e:
            raise core.OfficeError("This PDF is damaged and could not be opened.") from e
        with pdf:
            if not len(pdf.pages):
                raise core.OfficeError("This PDF has no pages.")
            marks = {}
            for i, p in enumerate(pdf.pages):
                got = _take_marks(p, s.media)
                if got:
                    marks[i] = got
            if pdf.is_encrypted:
                al = pdf.allow
                if pdf.user_password_matched and not pdf.owner_password_matched:
                    for name, ok in (("edit", al.modify_other and al.modify_annotation), ("copy", al.extract), ("print", al.print_lowres)):
                        if not ok:
                            s.locked.add(name)
                s.password = password
            if marks or pdf.is_encrypted:
                out = io.BytesIO()
                pdf.save(out, encryption=False)
                data = out.getvalue()
            count = len(pdf.pages)
            try:
                signed = any("/Sig" == str(f.get("/FT", "")) and "/V" in f for f in pdf.Root.get("/AcroForm", {}).get("/Fields", []))
            except (AttributeError, TypeError, ValueError):
                signed = False
        key = s.add_blob(data)
        s.pages = tuple(Page(key, i, marks=marks.get(i, ())) for i in range(count))
        s.main = key
        s.doc(key)
        if signed:
            s.notice = "This file has a digital signature. Saving changes will make that signature invalid, so consider Save As."
        elif "edit" in s.locked:
            s.notice = "The owner of this file does not allow changes. You can read it" + ("." if "print" in s.locked else " and print it.")
        return s

    @classmethod
    def open(cls, path, password=""):
        with open(path, "rb") as f:
            data = f.read()
        s = cls.from_bytes(data, password)
        s.path, s.signature = str(path), core.disk_signature(path)
        return s

    @classmethod
    def blank(cls, w=612, h=792):
        s = cls()
        s.main = s.add_blob(blank_pdf(w, h))
        s.pages = (Page(s.main, 0),)
        return s

    main = None

    def add_blob(self, data):
        key = hashlib.sha256(data).hexdigest()[:24] + ".pdf"
        self.media.items[key] = data
        return key

    # -- recovery drafts
    def to_json(self):
        return {"main": self.main, "password": "", "forms": self.forms, "locked": sorted(self.locked),
                "pages": [{"src": p.src, "n": p.n, "turn": p.turn, "marks": p.marks, "words": p.words} for p in self.pages]}

    def load_json(self, c):
        self.main, self.forms, self.locked = c["main"], c["forms"], set(c.get("locked", ()))
        self.pages = tuple(Page(p["src"], p["n"], p["turn"], p["marks"], p["words"] and [tuple(w) for w in p["words"]]) for p in c["pages"])

    def used_media(self):
        return {p.src for p in self.pages} | {self.main} | {m["key"] for p in self.pages for m in p.marks if "key" in m}

    # -- changing
    def change(self, label, pages=None, forms=None, merge=None):
        old = self.pages, self.forms
        new = tuple(pages) if pages is not None else self.pages, forms if forms is not None else self.forms

        def put(v):
            def go():
                self.pages, self.forms = v
                self.on_reset()
            return go
        put(new)()
        if merge and self.undo.done and self.undo.done[-1]["merge"] == merge:
            pass
        self.undo.push(label, put(old), put(new), merge)

    def set_page(self, i, page, label, merge=None):
        self.change(label, self.pages[:i] + (page,) + self.pages[i + 1:], merge=merge)

    # -- reading pages
    def doc(self, key, fresh=False):
        """The Poppler document of some bytes, with the form answers filled in."""
        Poppler, _ = libs()
        from gi.repository import GLib
        d = None if fresh else self._docs.get(key)
        if d is None:
            data = self.media.items.get(key) or self._stripped.get(key)
            try:
                d = Poppler.Document.new_from_bytes(GLib.Bytes.new(data), None)
            except GLib.Error as e:
                raise core.OfficeError("This PDF could not be read: " + e.message) from e
            if not fresh:
                self._docs[key] = d
        return d

    def size(self, p):
        """(width, height) as filed, before any turn made here."""
        k = (p.src, p.n)
        if k not in self._meta:
            self._meta[k] = tuple(self.doc(p.src).get_page(p.n).get_size())
        return self._meta[k]

    def shown_size(self, p):
        w, h = self.size(p)
        return (h, w) if p.turn % 180 else (w, h)

    def source(self, p):
        """(bytes key, page number) to draw: the file's own page, or a copy without the words that were replaced."""
        if not p.hides:
            return p.src, p.n
        key = hashlib.sha256(repr((p.src, p.n, p.hides)).encode()).hexdigest()[:24]
        with self._lock:                                   # the drawing thread asks too
            if key not in self._stripped:
                self._stripped[key] = strip_words(self.media.items[p.src], p.n, p.hides)
                while len(self._stripped) > 12:
                    k, _ = self._stripped.popitem(False)
                    self._docs.pop(k, None)
        return key, p.n

    def paper_color(self, p, box):
        """The color around some words when they are part of a picture, else None."""
        x0, y0, x1, y1 = box
        pg = self.doc(p.src).get_page(p.n)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if not any(min(i.area.x1, i.area.x2) <= cx <= max(i.area.x1, i.area.x2) and min(i.area.y1, i.area.y2) <= cy <= max(i.area.y1, i.area.y2)
                   for i in pg.get_image_mapping() or ()):
            return None
        import numpy as np
        w, h = max(2, round((x1 - x0 + 6) * 2)), max(2, round((y1 - y0 + 6) * 2))
        s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
        cr = cairo.Context(s)
        cr.scale(2, 2)
        cr.translate(3 - x0, 3 - y0)
        self.draw_page(cr, p.but(turn=0), marks=False)
        s.flush()
        a = np.ndarray((h, w, 4), np.uint8, s.get_data(), strides=(s.get_stride(), 4, 1))[..., 2::-1].reshape(-1, 3)
        lit = a[a.sum(1) >= np.percentile(a.sum(1), 60)]
        return "#%02x%02x%02x" % tuple(int(v) for v in np.median(lit, axis=0))

    def fill(self, doc, src):
        """Put this session's form answers into a Poppler document."""
        ans = self.forms.get(src, {})
        base = getattr(doc, "oe_base", None)
        if base is None:
            base = doc.oe_base = {}
        for fid in sorted(set(ans) | set(base), key=lambda k: ans.get(k, base.get(k)) is True):   # switched-on buttons last
            f = doc.get_form_field(int(fid))
            if f is None:
                continue
            if fid not in base:
                base[fid] = field_value(f)
            set_field(f, ans.get(fid, base[fid]))
        doc.oe_forms = ans
        return doc

    def draw_page(self, cr, p, marks=True, doc=None, printing=False, skip=()):
        """A whole page, turned as it is shown, in points."""
        w, h = self.size(p)
        cr.save()
        cr.transform(turned(w, h, p.turn))
        cr.rectangle(0, 0, w, h)
        cr.clip()
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        key, n = self.source(p)
        d = doc or self.doc(key)
        if getattr(d, "oe_forms", None) is not self.forms.get(p.src) and (self.forms.get(p.src) or hasattr(d, "oe_base")):
            self.fill(d, p.src)
        pg = d.get_page(n)
        cr.save()
        pg.render_for_printing(cr) if printing else pg.render(cr)
        cr.restore()
        if marks:
            for m in p.marks:
                if m["id"] not in skip:
                    draw_mark(cr, m, self.media)
        cr.restore()

    def words(self, p):
        """Words of a page in filed coordinates, without replaced ones."""
        key = (p.src, p.n, p.words and id(p.words), p.hides)
        w = self._words.get(key)
        if w is None:
            w = self._words[key] = self._read_words(p)
            while len(self._words) > 400:
                self._words.popitem(False)
        return w

    def _read_words(self, p):
        src, n = self.source(p)
        pg = self.doc(src).get_page(n)
        text = pg.get_text() or ""
        ok, rects = pg.get_text_layout()
        boxes = [(r.x1, r.y1, r.x2, r.y2) for r in rects] if ok else []
        n = min(len(text), len(boxes))
        fonts = [(a.start_index, a.end_index, a.font_name or "", a.font_size, "#%02x%02x%02x" % (a.color.red >> 8, a.color.green >> 8, a.color.blue >> 8))
                 for a in pg.get_text_attributes() or ()]
        text, boxes = text[:n], boxes[:n]
        if p.hides:                                        # words that could only be covered are not there either
            for q in p.hides:
                for k, b in enumerate(boxes):
                    if q[0] <= (b[0] + b[2]) / 2 <= q[2] and q[1] <= (b[1] + b[3]) / 2 <= q[3] and text[k] not in " \n":
                        text = text[:k] + " " + text[k + 1:]
        for t, x, y, w, h, r in p.words or ():             # found by text recognition
            if any(q[0] <= x + w / 2 <= q[2] and q[1] <= y + h / 2 <= q[3] for q in p.hides):
                continue
            if text and not text.endswith((" ", "\n")):
                text, boxes = text + " ", boxes + [boxes[-1]]
            if boxes and abs(boxes[-1][1] - y) > h * .6:
                text, boxes = text[:-1] + "\n", boxes[:-1] + [boxes[-1]]
            for k, c in enumerate(t):
                text += c
                boxes.append((x + w * k / len(t), y, x + w * (k + 1) / len(t), y + h))
        return Words(text, boxes, fonts)

    def has_text(self, p):
        return bool(self.words(p).text.strip())

    def fields(self, p):
        """[(x, y, w, h, field)] of a page's form."""
        pg = self.doc(p.src).get_page(p.n)
        h, out = self.size(p)[1], []
        for f in pg.get_form_field_mapping():
            a = f.area
            out.append((a.x1, h - a.y2, a.x2 - a.x1, a.y2 - a.y1, f.field))
        return out

    def links(self, p):
        """[(x, y, w, h, address or page index)]"""
        Poppler, _ = libs()
        d = self.doc(p.src)
        h, out = self.size(p)[1], []
        for l in d.get_page(p.n).get_link_mapping():
            a, act = l.area, l.action
            to = None
            if act.type == Poppler.ActionType.URI:
                to = act.uri.uri
            elif act.type == Poppler.ActionType.GOTO_DEST:
                dst = act.goto_dest.dest
                if dst and dst.type == Poppler.DestType.NAMED:
                    dst = d.find_dest(dst.named_dest)
                if dst and dst.page_num > 0:
                    to = next((i for i, q in enumerate(self.pages) if q.src == p.src and q.n == dst.page_num - 1), None)
            if to is not None:
                out.append((a.x1, h - a.y2, a.x2 - a.x1, a.y2 - a.y1, to))
        return out

    def find(self, what):
        """[(page index, first, last + 1)] for every place the words appear."""
        q, out = " ".join(what.lower().split()), []
        if not q:
            return out
        for i, p in enumerate(self.pages):
            t = re.sub(r"\s", " ", self.words(p).text.lower())
            if len(t) != len(self.words(p).text):          # a few letters change length in lower case
                t = re.sub(r"\s", " ", self.words(p).text)
            k = t.find(q)
            while k >= 0:
                out.append((i, k, k + len(q)))
                k = t.find(q, k + len(q))
        return out

    # -- pages
    def insert_pdf(self, at, other, label="Add pages"):
        """Put another session's pages in. Returns how many."""
        self.media.items.update(other.media.items)
        forms = dict(self.forms)
        for k, v in other.forms.items():
            forms.setdefault(k, v)
        new = tuple(p.but(id=core.new_id()) for p in other.pages)
        self.change(label, self.pages[:at] + new + self.pages[at:], forms)
        return len(new)

    # -- output
    def file_bytes(self, ext="pdf"):
        return build(self)

    def export_pdf(self):
        return build(self, flat=True)

    def print_pages(self):
        if "print" in self.locked:
            raise core.OfficeError("The owner of this file does not allow printing.")
        return [(*self.shown_size(p), lambda cr, p=p: self.draw_page(cr, p, printing=True)) for p in self.pages]

    def export_png(self, i=0, dpi=200):
        b = io.BytesIO()
        self.picture(self.pages[min(i, len(self.pages) - 1)], dpi).write_to_png(b)
        return b.getvalue()

    def picture(self, p, dpi, marks=True):
        """The page as a cairo picture."""
        w, h = self.shown_size(p)
        k = dpi / 72
        s = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, round(w * k)), max(1, round(h * k)))
        cr = cairo.Context(s)
        cr.scale(s.get_width() / w, s.get_height() / h)
        self.draw_page(cr, p, marks)
        return s


def field_value(f):
    Poppler, _ = libs()
    T, t = Poppler.FormFieldType, f.get_field_type()
    if t == T.TEXT:
        return f.text_get_text() or ""
    if t == T.BUTTON:
        return bool(f.button_get_state())
    if t == T.CHOICE:
        if f.choice_is_editable() and f.choice_get_text():
            return f.choice_get_text()
        return [i for i in range(f.choice_get_n_items()) if f.choice_is_item_selected(i)]
    return None


def set_field(f, v):
    Poppler, _ = libs()
    T, t = Poppler.FormFieldType, f.get_field_type()
    if t == T.TEXT:
        f.text_set_text(v or "")
    elif t == T.BUTTON:
        if bool(f.button_get_state()) != bool(v):
            f.button_set_state(bool(v))
    elif t == T.CHOICE:
        if isinstance(v, str):
            f.choice_set_text(v)
        else:
            f.choice_unselect_all()
            for i in v or ():
                f.choice_select_item(i)


# ---------------------------------------------------------------- small PDF files

def blank_pdf(w, h):
    out = io.BytesIO()
    s = cairo.PDFSurface(out, w, h)
    cairo.Context(s).show_page()
    s.finish()
    return out.getvalue()


def pdf_of_pictures(items):
    """One page for each (picture bytes, width, height in points). JPEG data goes in untouched."""
    _, pikepdf = libs()
    N = pikepdf.Name
    pdf = pikepdf.new()
    for data, w, h in items:
        im = _image_object(pdf, data)
        page = pikepdf.Dictionary(Type=N.Page, MediaBox=[0, 0, round(w, 2), round(h, 2)], Resources=pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im=im)),
                                  Contents=pdf.make_stream(f"q {w:.3f} 0 0 {h:.3f} 0 0 cm /Im Do Q".encode()))
        pdf.pages.append(pikepdf.Page(pdf.make_indirect(page)))
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


def _image_object(pdf, data):
    _, pikepdf = libs()
    N = pikepdf.Name
    pb = pixbuf_of(data)
    w, h = pb.get_width(), pb.get_height()
    if data[:3] == b"\xff\xd8\xff" and _plain_jpeg(data):
        im = pikepdf.Stream(pdf, data)
        im.Filter = N.DCTDecode
        gray = _jpeg_parts(data) == 1
    else:
        import numpy as np
        a = np.frombuffer(pb.get_pixels(), np.uint8)
        n = pb.get_n_channels()
        a = np.lib.stride_tricks.as_strided(a, (h, w, n), (pb.get_rowstride(), n, 1))
        if n == 4:                                         # paper behind clear parts
            al = a[..., 3:].astype(np.uint16)
            a = ((a[..., :3] * al + 255 * (255 - al)) // 255).astype(np.uint8)
        gray = bool((a[..., 0] == a[..., 1]).all() and (a[..., 1] == a[..., 2]).all())
        if gray:
            a = a[..., 0]
            if np.isin(a, (0, 255)).all():
                im = pikepdf.Stream(pdf, np.packbits(a > 127, axis=1).tobytes())
                im.stream_dict = pikepdf.Dictionary(Type=N.XObject, Subtype=N.Image, Width=w, Height=h, ColorSpace=N.DeviceGray, BitsPerComponent=1)
                return pdf.make_indirect(im)
        im = pikepdf.Stream(pdf, np.ascontiguousarray(a).tobytes())
    im.Type, im.Subtype, im.Width, im.Height, im.BitsPerComponent = N.XObject, N.Image, w, h, 8
    im.ColorSpace = N.DeviceGray if gray else N.DeviceRGB
    return pdf.make_indirect(im)


def _jpeg_parts(data):
    i = 2
    while i + 9 < len(data):
        if data[i] != 255:
            i += 1
            continue
        m = data[i + 1]
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            return data[i + 9]
        if m == 255 or m == 1 or 0xD0 <= m <= 0xD9:
            i += 1 if m == 255 else 2
            continue
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return 0


def _plain_jpeg(data):
    """True when the bytes can be shown as they are: gray or color, not CMYK, and not turned by a camera note."""
    if _jpeg_parts(data) not in (1, 3):
        return False
    from gi.repository import GdkPixbuf
    ld = GdkPixbuf.PixbufLoader()
    ld.write(data)
    ld.close()
    return (ld.get_pixbuf().get_option("orientation") or "1") == "1"


def word_layer(words, w, h):
    """A page of invisible words, for search and copying on a scanned page. words: (text, x, y, w, h, turn)."""
    _, pikepdf = libs()
    out = io.BytesIO()
    s = cairo.PDFSurface(out, w, h)
    cr = cairo.Context(s)
    cr.select_font_face("Liberation Sans")
    for t, x, y, ww, hh, r in words:
        if not t.strip():
            continue
        cr.save()
        cr.translate(x, y)
        cr.transform(inverse(turned(ww, hh, r)))
        lw, lh = (ww, hh) if r % 180 == 0 else (hh, ww)
        cr.set_font_size(max(1, lh))
        e = cr.text_extents(t)
        cr.scale(lw / max(.1, e.x_advance), 1)
        cr.move_to(0, lh * .8)
        cr.show_text(t + " ")
        cr.restore()
    cr.show_page()
    s.finish()
    pdf = pikepdf.open(io.BytesIO(out.getvalue()))
    page, ops = pdf.pages[0], []
    for o in pikepdf.parse_content_stream(page):
        ops.append(o)
        if str(o.operator) == "BT":
            ops.append(pikepdf.ContentStreamInstruction([3], pikepdf.Operator("Tr")))
    page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(ops))
    return pdf


# ---------------------------------------------------------------- marks in the file

def _page_boxes(page):
    """(crop box, rotation) of a pikepdf page."""
    b = [float(v) for v in page.cropbox]
    m = [float(v) for v in page.mediabox]
    b = [min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])]
    m = [min(m[0], m[2]), min(m[1], m[3]), max(m[0], m[2]), max(m[1], m[3])]
    b = [max(b[0], m[0]), max(b[1], m[1]), min(b[2], m[2]), min(b[3], m[3])]
    o, r = page.obj, 0
    for _ in range(40):                                    # a page inherits its rotation
        if "/Rotate" in o:
            r = int(o["/Rotate"])
            break
        if "/Parent" not in o:
            break
        o = o["/Parent"]
    return b if b[2] > b[0] and b[3] > b[1] else m, r % 360


def to_user(box, r):
    """Matrix from our page points to the PDF's own coordinates."""
    x0, y0, x1, y1 = box
    return {0: cairo.Matrix(1, 0, 0, -1, x0, y1), 90: cairo.Matrix(0, 1, 1, 0, x0, y0), 180: cairo.Matrix(-1, 0, 0, 1, x1, y0),
            270: cairo.Matrix(0, -1, -1, 0, x1, y1)}[r]


SUBTYPE = {"highlight": "Highlight", "underline": "Underline", "strike": "StrikeOut", "ink": "Ink", "line": "Line", "arrow": "Line",
           "rect": "Square", "ellipse": "Circle", "text": "FreeText", "image": "Stamp", "note": "Text"}


def _take_marks(page, media):
    """Lift our own marks out of a page that was opened."""
    if "/Annots" not in page.obj:
        return []
    marks, keep = [], []
    for a in page.obj["/Annots"]:
        try:
            raw = a.get("/OEMark")
            if raw is None:
                keep.append(a)
                continue
            m = json.loads(str(raw))
            mark_box(m)
            if "/OEData" in a:
                media.items[m["key"]] = a["/OEData"].read_bytes()
            m["id"] = core.new_id()
            marks.append(m)
        except (ValueError, KeyError, TypeError, AttributeError):
            keep.append(a)
    if marks:
        _, pikepdf = libs()
        if keep:
            page.obj["/Annots"] = pikepdf.Array(keep)
        else:
            del page.obj["/Annots"]
    return marks


def _look(pdf, m, media):
    """(form object with the mark's look, box it covers in page points)"""
    _, pikepdf = libs()
    N, D = pikepdf.Name, pikepdf.Dictionary
    x, y, w, h = mark_box(m)
    pad = 0 if m["t"] in ("text", "image", "highlight", "black", "note") else m.get("width", 1) * 3 + 6
    x, y, w, h = x - pad, y - pad, max(.5, w + 2 * pad), max(.5, h + 2 * pad)
    if m["t"] == "highlight":                              # written by hand, so the words underneath stay visible
        ops = ["/G gs %.4f %.4f %.4f rg" % rgb(m["color"])]
        ops += ["%.2f %.2f %.2f %.2f re" % (a - x, y + h - d, c - a, d - b) for a, b, c, d in m["quads"]] + ["f"]
        f = pdf.make_stream(" ".join(ops).encode())
        f.Resources = D(ExtGState=D(G=D(Type=N.ExtGState, BM=N.Multiply)))
    else:
        out = io.BytesIO()
        s = cairo.PDFSurface(out, w, h)
        cr = cairo.Context(s)
        cr.translate(-x, -y)
        draw_mark(cr, m, media, True)
        cr.show_page()
        s.finish()
        with pikepdf.open(io.BytesIO(out.getvalue())) as one:
            f = pdf.copy_foreign(one.pages[0].as_form_xobject())
    f.Type, f.Subtype, f.BBox = N.XObject, N.Form, [0, 0, round(w, 3), round(h, 3)]
    return f, (x, y, w, h)


def _put_marks(pdf, page, marks, media, flat, turn=0, size=(0, 0)):
    """Write marks onto a page: as annotations, or (flat) as part of the page itself."""
    _, pikepdf = libs()
    N, D = pikepdf.Name, pikepdf.Dictionary
    box, r = _page_boxes(page)
    u = to_user(box, r)
    draw = []
    for m in marks:
        f, (x, y, w, h) = _look(pdf, m, media)
        place = cairo.Matrix(1, 0, 0, -1, x, y + h) * u    # look -> page points -> file
        if flat and m["t"] != "note":
            name = page.add_resource(pdf.make_indirect(f), N.XObject, prefix="OE")
            draw.append("q %.5f %.5f %.5f %.5f %.4f %.4f cm %s Do Q" % (*place, name))
            continue
        a, b, c, d, _, _ = place
        f.Matrix = [round(v, 5) for v in (a, b, c, d, 0, 0)]
        ux, uy, uw, uh = map_box(u, x, y, w, h)
        an = D(Type=N.Annot, Subtype=N("/" + SUBTYPE[m["t"]]), Rect=[round(v, 3) for v in (ux, uy, ux + uw, uy + uh)], F=4,
               AP=D(N=pdf.make_indirect(f)), NM=pikepdf.String("oe-" + m["id"]), P=page.obj,
               OEMark=pikepdf.String(json.dumps({k: v for k, v in turned_mark(m, *size, turn).items() if k not in ("id", "hide")}, ensure_ascii=False)))
        if "color" in m:
            an.C = [round(v, 4) for v in rgb(m["color"])]
        pt = lambda px, py: [round(v, 3) for v in u.transform_point(px, py)]
        t = m["t"]
        if t in LINES:
            an.QuadPoints = [v for q in m["quads"] for p in ((q[0], q[1]), (q[2], q[1]), (q[0], q[3]), (q[2], q[3])) for v in pt(*p)]
        elif t == "ink":
            an.InkList = [[v for p in path for v in pt(*p)] for path in m["paths"]]
        elif t in ("line", "arrow"):
            an.L = pt(*m["paths"][0][0]) + pt(*m["paths"][0][-1])
            if t == "arrow":
                an.LE = [N("/None"), N.OpenArrow]
        elif t == "text":
            an.DA = pikepdf.String("/Helv %g Tf %.3f %.3f %.3f rg" % (m["size"], *rgb(m["color"])))
        elif t == "note":
            an.Name, an.F = N.Comment, 28                  # print, and keep its size and direction
        if m.get("text"):
            an.Contents = pikepdf.String(m["text"])
        if m.get("by"):
            an.T = pikepdf.String(m["by"])
        if t == "image" and media.get(m["key"]):
            an.OEData = pdf.make_stream(media.get(m["key"]))
        if "/Annots" not in page.obj:
            page.obj["/Annots"] = pikepdf.Array([])
        page.obj["/Annots"].append(pdf.make_indirect(an))
    if draw:
        _over(pdf, page, "\n".join(draw).encode())


def _over(pdf, page, code, under=False):
    """Add drawing to a page without being affected by, or affecting, what is there."""
    page.contents_add(pdf.make_stream(b"q"), prepend=True)
    page.contents_add(pdf.make_stream(b"\nQ"), prepend=False)
    page.contents_add(pdf.make_stream(b"\n" + code + b"\n"), prepend=under)


# ---------------------------------------------------------------- writing the file

def build(s, flat=False):
    """The bytes of the finished PDF."""
    Poppler, pikepdf = libs()
    from gi.repository import GLib
    if not s.pages:
        raise core.OfficeError("A PDF needs at least one page.")

    def data(key):
        raw = s.media.items[key]
        if not s.forms.get(key):
            return raw
        d = s.fill(s.doc(key, fresh=True), key)            # Poppler writes the answers and how they look
        fd, tmp = tempfile.mkstemp(suffix=".pdf")
        os.close(fd)
        try:
            d.save(GLib.filename_to_uri(tmp, None))
            with open(tmp, "rb") as f:
                return f.read()
        except GLib.Error as e:
            raise core.OfficeError("The form answers could not be saved: " + e.message) from e
        finally:
            os.unlink(tmp)
    try:
        base = s.main if any(p.src == s.main for p in s.pages) else s.pages[0].src
        opened = {k: pikepdf.open(io.BytesIO(data(k))) for k in dict.fromkeys([base] + [p.src for p in s.pages])}
        out = opened[base]
        own = list(out.pages)
        used, made = set(), []
        for p in s.pages:
            if p.src == base and p.n not in used:
                used.add(p.n)
                page = own[p.n]
            elif p.src == base:
                page = pikepdf.Page(out.make_indirect(pikepdf.Dictionary({k: v for k, v in own[p.n].obj.items() if k != "/Parent"})))
                _inherit(own[p.n], page)
            else:
                src = opened[p.src].pages[p.n]
                _inherit(src, src)
                page = pikepdf.Page(out.copy_foreign(src.obj))
            made.append(page)
        for p, page in zip(s.pages, made):                 # what the page inherits, before it leaves its place in the tree
            if p.src == base:
                _inherit(page, page)
        while len(out.pages):
            del out.pages[0]
        for page in made:
            out.pages.append(page)
        for i, p in enumerate(s.pages):
            page = out.pages[i]
            if "/Annots" in page.obj:                      # each page its own list
                page.obj["/Annots"] = pikepdf.Array(list(page.obj["/Annots"]))
            marks = [m for m in p.marks if m["t"] != "black" and (m["t"] != "text" or m["text"].strip())]
            if any(m["t"] == "black" for m in p.marks):
                _black_out(out, page, s, p)
            elif p.hides:
                _strip_page(out, page, p.hides)
            if p.words and not any(m["t"] == "black" for m in p.marks):
                _add_words(out, page, [w for w in p.words if not any(
                    q[0] <= w[1] + w[3] / 2 <= q[2] and q[1] <= w[2] + w[4] / 2 <= q[3] for q in p.hides)], s.size(p))
            if marks:
                _put_marks(out, page, marks, s.media, flat, p.turn, s.size(p))
            if p.turn:
                page.obj["/Rotate"] = (_page_boxes(page)[1] + p.turn) % 360
        for n, page in enumerate(own):                     # nothing of a deleted page stays behind in the file
            if n not in used:
                for k in ("/Contents", "/Resources", "/Annots", "/Thumb", "/PieceInfo", "/Metadata", "/B"):
                    if k in page.obj:
                        del page.obj[k]
        _tidy_form(out, opened, base)
        with out.open_metadata(set_pikepdf_as_editor=False) as meta:
            meta["pdf:Producer"] = "Office Elite"
        out.docinfo["/Producer"] = pikepdf.String("Office Elite")
        buf = io.BytesIO()
        enc = pikepdf.Encryption(user=s.password, owner=s.password, R=6) if s.password else False
        out.save(buf, encryption=enc, object_stream_mode=pikepdf.ObjectStreamMode.generate, compress_streams=True)
        for d in opened.values():
            d.close()
        return buf.getvalue()
    except pikepdf.PdfError as e:
        raise core.OfficeError("The PDF could not be written: " + str(e)) from e


def _inherit(page, to):
    """Write down what a page takes from its parents."""
    for k in ("/MediaBox", "/CropBox", "/Rotate", "/Resources"):
        o = page.obj
        for _ in range(40):
            if k in o:
                to.obj[k] = o[k]
                break
            if "/Parent" not in o:
                break
            o = o["/Parent"]


def _tidy_form(out, opened, base):
    """The form lists exactly the fields that are still on a page."""
    _, pikepdf = libs()
    seen, tops = set(), []
    for page in out.pages:
        for a in page.obj.get("/Annots", []):
            try:
                if a.get("/Subtype") != "/Widget":
                    continue
                f = a
                for _ in range(40):
                    if "/Parent" not in f:
                        break
                    f = f["/Parent"]
                if f.is_indirect and f.objgen not in seen:
                    seen.add(f.objgen)
                    tops.append(f)
            except (AttributeError, TypeError, ValueError):
                continue
    if not tops:
        if "/AcroForm" in out.Root:
            del out.Root["/AcroForm"]
        return
    if "/AcroForm" not in out.Root:
        out.Root["/AcroForm"] = out.make_indirect(pikepdf.Dictionary(Fields=[]))
    af = out.Root["/AcroForm"]
    for k, d in opened.items():                            # fonts the added fields write with
        if k != base and "/AcroForm" in d.Root:
            other = d.Root["/AcroForm"]
            if "/DR" in other:
                if not other["/DR"].is_indirect:
                    other["/DR"] = d.make_indirect(other["/DR"])
                res = out.copy_foreign(other["/DR"])
                if "/DR" not in af:
                    af["/DR"] = res
                elif "/Font" in res:
                    if "/Font" not in af["/DR"]:
                        af["/DR"]["/Font"] = pikepdf.Dictionary()
                    for n, v in res["/Font"].items():
                        if n not in af["/DR"]["/Font"]:
                            af["/DR"]["/Font"][n] = v
            if "/DA" in other and "/DA" not in af:
                af["/DA"] = pikepdf.String(str(other["/DA"]))
    names = set()
    for f in tops:                                         # two fields of one name would share their answer
        n = str(f.get("/T", "Field"))
        new, k = n, 2
        while new in names:
            new, k = f"{n} {k}", k + 1
        names.add(new)
        if new != n:
            f["/T"] = pikepdf.String(new)
    af["/Fields"] = pikepdf.Array(tops)
    if "/XFA" in af:                                       # a second copy of the form that would no longer match
        del af["/XFA"]


def _add_words(pdf, page, words, size):
    _, pikepdf = libs()
    layer = word_layer(words, *size)
    f = pdf.copy_foreign(layer.pages[0].as_form_xobject())
    box, r = _page_boxes(page)
    place = cairo.Matrix(1, 0, 0, -1, 0, size[1]) * to_user(box, r)
    name = page.add_resource(pdf.make_indirect(f), pikepdf.Name.XObject, prefix="OEW")
    _over(pdf, page, ("q %.5f %.5f %.5f %.5f %.4f %.4f cm %s Do Q" % (*place, name)).encode(), under=True)


def _black_out(pdf, page, s, p):
    """The page becomes a picture with the black boxes in it, plus the words outside them. Nothing under a box survives."""
    _, pikepdf = libs()
    boxes = [mark_box(m) for m in p.marks if m["t"] == "black"]
    flat = p.but(turn=0, marks=[m for m in p.marks if m["t"] == "black"])
    pic = s.picture(flat, BLACK_DPI)
    data = jpeg_of(pic)
    w, h = s.size(p)
    hit = lambda x0, y0, x1, y1: any(x0 < bx + bw and x1 > bx and y0 < by + bh and y1 > by for bx, by, bw, bh in boxes)
    t = s.words(p)
    words = []
    for m in re.finditer(r"\S+", t.text):
        bx = t.boxes[m.start():m.end()]
        x0, y0, x1, y1 = min(b[0] for b in bx), min(b[1] for b in bx), max(b[2] for b in bx), max(b[3] for b in bx)
        if not hit(x0, y0, x1, y1) and x1 > x0 and y1 > y0:
            words.append((m.group(), x0, y0, x1 - x0, y1 - y0, 0))
    for k in list(page.obj.keys()):
        if k not in ("/Type", "/Parent"):
            del page.obj[k]
    page.obj["/MediaBox"] = pikepdf.Array([0, 0, round(w, 3), round(h, 3)])
    page.obj["/Resources"] = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im=_image_object(pdf, data)))
    page.obj["/Contents"] = pdf.make_stream(f"q {w:.3f} 0 0 {h:.3f} 0 0 cm /Im Do Q".encode())
    if words:
        _add_words(pdf, page, words, (w, h))


def jpeg_of(surface, quality=88):
    from gi.repository import Gdk
    pb = Gdk.pixbuf_get_from_surface(surface, 0, 0, surface.get_width(), surface.get_height())
    ok, data = pb.save_to_bufferv("jpeg", ["quality"], [str(quality)])
    return bytes(data)


# ---------------------------------------------------------------- taking words out of a page

class _Odd(Exception):
    """A font this code cannot measure."""


class _Font:
    """How far each character of a PDF font moves the pen."""

    def __init__(self, f):
        sub = str(f.get("/Subtype", ""))
        self.two = sub == "/Type0"
        self.k = .001
        if self.two:
            enc = f.get("/Encoding")
            if str(enc) not in ("/Identity-H",):
                raise _Odd
            d = f["/DescendantFonts"][0]
            self.dw, self.w = float(d.get("/DW", 1000)), {}
            arr, i = list(d.get("/W", [])), 0
            while i < len(arr):
                a = int(arr[i])
                if hasattr(arr[i + 1], "__len__"):
                    for j, v in enumerate(arr[i + 1]):
                        self.w[a + j] = float(v)
                    i += 2
                else:
                    for c in range(a, int(arr[i + 1]) + 1):
                        self.w[c] = float(arr[i + 2])
                    i += 3
        else:
            if "/Widths" not in f:                         # one of the fonts every reader has
                self.w, self.dw = _standard(str(f.get("/BaseFont", ""))), 0
                return
            a = int(f.get("/FirstChar", 0))
            self.w = {a + j: float(v) for j, v in enumerate(f["/Widths"])}
            self.dw = float(f.get("/FontDescriptor", {}).get("/MissingWidth", 0))
            if sub == "/Type3":
                self.k = abs(float(f["/FontMatrix"][0]))

    def codes(self, raw):
        if self.two:
            return [(raw[i:i + 2], int.from_bytes(raw[i:i + 2], "big")) for i in range(0, len(raw), 2)]
        return [(raw[i:i + 1], raw[i]) for i in range(len(raw))]


def _standard(name):
    """Widths of Helvetica, Times or Courier, measured on the free fonts made to match them."""
    low = name.lower()
    fam = next((v for k, v in (("courier", "Liberation Mono"), ("times", "Liberation Serif"), ("helvetica", "Liberation Sans"),
                               ("arial", "Liberation Sans")) if k in low), None)
    if not fam:
        raise _Odd
    cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))
    cr.select_font_face(fam, cairo.FONT_SLANT_ITALIC if "italic" in low or "oblique" in low else cairo.FONT_SLANT_NORMAL,
                        cairo.FONT_WEIGHT_BOLD if "bold" in low else cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(1000)
    fo = cairo.FontOptions()
    fo.set_hint_metrics(cairo.HINT_METRICS_OFF)
    cr.set_font_options(fo)
    return {c: cr.text_extents(bytes([c]).decode("cp1252", "replace")).x_advance for c in range(32, 256)}


def _filter(pdf, holder, res, ctm, rects, depth=0):
    """New code for a page or form object without the characters whose middle lies in rects, or None when none does."""
    _, pikepdf = libs()
    Op, Ins = pikepdf.Operator, pikepdf.ContentStreamInstruction
    fonts, out, hit = {}, [], False
    st = dict(ctm=ctm, tc=0.0, tw=0.0, tz=1.0, tl=0.0, ts=0.0, font=None, size=1.0)
    stack = []
    tm = lm = cairo.Matrix()
    num = float

    def show(parts):
        nonlocal tm, hit
        f = st["font"]
        if f is None:
            raise _Odd
        if f not in fonts:
            fonts[f] = _Font(res["/Font"][f])
        ft, size, tz, new, cut = fonts[f], st["size"], st["tz"], [], False
        keep, gap = b"", 0.0

        def flush():
            nonlocal keep, gap
            if keep:
                new.append(pikepdf.String(keep))
                keep = b""
            if gap:
                new.append(round(gap, 3))
                gap = 0.0
        for p in parts:
            if isinstance(p, (int, float)) or not isinstance(p, pikepdf.String):
                v = num(p)
                if keep:
                    flush()
                gap += v
                tm = cairo.Matrix(1, 0, 0, 1, -v / 1000 * size * tz, 0) * tm
                continue
            for raw, c in ft.codes(bytes(p)):
                w = ft.w.get(c, ft.dw) * ft.k
                adv = (w * size + st["tc"] + (st["tw"] if raw == b" " else 0)) * tz
                x, y = (tm * st["ctm"]).transform_point(w * size * tz / 2, st["ts"] + size * .25)
                if any(a <= x <= b2 and b <= y <= d for a, b, b2, d in rects):
                    if keep:
                        flush()
                    if size and tz:
                        gap -= adv / (size * tz) * 1000
                    cut = True
                else:
                    if gap:
                        flush()
                    keep += raw
                tm = cairo.Matrix(1, 0, 0, 1, adv, 0) * tm
        flush()
        hit |= cut
        return new if cut else None

    for ins in pikepdf.parse_content_stream(holder):
        op, a = str(ins.operator), ins.operands
        if op == "q":
            stack.append(dict(st))
        elif op == "Q" and stack:
            st = stack.pop()
        elif op == "cm":
            st["ctm"] = cairo.Matrix(*(num(v) for v in a)) * st["ctm"]
        elif op == "BT":
            tm = lm = cairo.Matrix()
        elif op == "Tf":
            st["font"], st["size"] = str(a[0]), num(a[1])
        elif op in ("Tc", "Tw", "TL", "Ts"):
            st[op.lower()] = num(a[0])
        elif op == "Tz":
            st["tz"] = num(a[0]) / 100
        elif op in ("Td", "TD"):
            if op == "TD":
                st["tl"] = -num(a[1])
            tm = lm = cairo.Matrix(1, 0, 0, 1, num(a[0]), num(a[1])) * lm
        elif op == "Tm":
            tm = lm = cairo.Matrix(*(num(v) for v in a))
        elif op == "T*":
            tm = lm = cairo.Matrix(1, 0, 0, 1, 0, -st["tl"]) * lm
        elif op in ("Tj", "TJ", "'", '"'):
            if op == '"':
                st["tw"], st["tc"] = num(a[0]), num(a[1])
            if op in ("'", '"'):
                tm = lm = cairo.Matrix(1, 0, 0, 1, 0, -st["tl"]) * lm
            new = show(list(a[0]) if op == "TJ" else [a[-1]])
            if new is not None:
                if op == '"':
                    out += [Ins([a[0]], Op("Tw")), Ins([a[1]], Op("Tc"))]
                if op in ("'", '"'):
                    out.append(Ins([], Op("T*")))
                out.append(Ins([pikepdf.Array(new)], Op("TJ")))
                continue
        elif op == "Do" and depth < 6 and "/XObject" in res:
            x = res["/XObject"].get(str(a[0]))
            if x is not None and x.get("/Subtype") == "/Form":
                m = cairo.Matrix(*(num(v) for v in x.get("/Matrix", [1, 0, 0, 1, 0, 0])))
                code = _filter(pdf, x, x.get("/Resources", res), m * st["ctm"], rects, depth + 1)
                if code is not None:
                    new = pdf.make_stream(code)
                    for k, v in x.items():
                        if k not in ("/Length", "/Filter", "/DecodeParms"):
                            new[k] = v
                    name = pikepdf.Name("/OES%d_%d" % (depth, len(out)))
                    res["/XObject"][name] = pdf.make_indirect(new)
                    out.append(Ins([name], Op("Do")))
                    hit = True
                    continue
        elif op == "BDC" and len(a) > 1 and hasattr(a[1], "keys") and "/ActualText" in a[1]:
            d = pikepdf.Dictionary({k: v for k, v in a[1].items() if k != "/ActualText"})   # a hidden copy of the words
            ins = Ins([a[0], d], Op("BDC"))
        out.append(ins)
    return pikepdf.unparse_content_stream(out) if hit else None


def _strip_page(pdf, page, rects):
    """Remove the words inside rects (page points) from a page. Words that cannot be removed are covered with the paper's color."""
    _, pikepdf = libs()
    box, r = _page_boxes(page)
    u = to_user(box, r)
    zones = []
    covers = []
    for x0, y0, x1, y1, *paper in rects:
        x, y, w, h = map_box(u, x0, y0, x1 - x0, y1 - y0)
        zones.append((x - .3, y - .3, x + w + .3, y + h + .3))
        if paper:                                          # printed inside a picture: paint over it
            covers.append((zones[-1], paper[0]))
    _inherit(page, page)
    if "/Resources" in page.obj:                           # changes stay on this page
        own = pikepdf.Dictionary(dict(page.obj["/Resources"].items()))
        if "/XObject" in own:
            own["/XObject"] = pikepdf.Dictionary(dict(own["/XObject"].items()))
        page.obj["/Resources"] = own
    try:
        code = _filter(pdf, page, page.obj.get("/Resources", pikepdf.Dictionary()), cairo.Matrix(), zones)
    except (_Odd, KeyError, IndexError, ValueError, TypeError, AttributeError, cairo.Error, RecursionError):
        code = None
    if code is not None:
        page.obj["/Contents"] = pdf.make_stream(code)
    elif not covers:
        covers = [(z, "#ffffff") for z in zones]
    if covers:
        ops = ["%.4f %.4f %.4f rg %.3f %.3f %.3f %.3f re f" % (*rgb(p), a, b, c - a, d - b) for (a, b, c, d), p in covers]
        _over(pdf, page, ("q " + " ".join(ops) + " Q").encode())
    return code is not None


def strip_words(data, n, rects):
    """The bytes of a file whose page n lost the words inside rects."""
    _, pikepdf = libs()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        _strip_page(pdf, pdf.pages[n], rects)
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()


# ---------------------------------------------------------------- PDF to an editable document

def to_document(s):
    """A Document with the words of the PDF as ordinary paragraphs, plus its pictures."""
    from . import textmodel as tm
    from .document import DocumentSession
    libs()
    d = DocumentSession()
    blocks = []
    sizes = {}
    pages = []
    for p in s.pages:
        t = s.words(p)
        lines = []
        for a, b, x0, y0, x1, y1 in t.lines:
            name, size, color = t.font(a)
            if not name and x1 - x0 > 20:                  # read from a scan: the printed width tells the size best
                tw = text_size({"text": t.text[a:b], "font": "Times New Roman", "size": 20, "auto": True})[0]
                size = max(5, round((x1 - x0) / max(1, tw) * 20, 1))
            size = size or max(6, round((y1 - y0) * .78, 1))
            sizes[round(size)] = sizes.get(round(size), 0) + b - a
            lines.append(dict(a=a, b=b, x0=x0, y0=y0, x1=x1, y1=y1, size=size, font=name))
        if lines and not any(l["font"] for l in lines):
            wide = sorted((l["size"] for l in lines for _ in range(l["b"] - l["a"])))
            usual = round(wide[len(wide) // 2] * 2) / 2
            for l in lines:                                # one size for everything that is nearly the same
                l["size"] = usual if abs(l["size"] / usual - 1) < .14 else round(l["size"])
            sizes[round(usual)] = sizes.get(round(usual), 0) + len(wide) * 2
        pages.append((p, t, lines))
    body = max(sizes, key=sizes.get) if sizes else 11
    for p, t, lines in pages:
        w, h = s.size(p)
        items = [(l["y0"], 0, l) for l in lines]
        for x, y, iw, ih, key in _pictures_of(s, p):
            items.append((y, 1, (key, iw, ih)))
        items.sort(key=lambda i: (i[0], i[1])) if any(i[1] for i in items) else None
        left = min((l["x0"] for l in lines), default=0)
        right = max((l["x1"] for l in lines), default=w)
        steps = sorted(b["y0"] - a["y0"] for a, b in zip(lines, lines[1:]) if abs(a["size"] - b["size"]) < .8 and b["y0"] > a["y1"] - 2)
        step = steps[len(steps) // 3] if steps else 0      # how far apart the lines of a paragraph are here
        para, prev = None, None

        def close():
            nonlocal para
            if para:
                blocks.append(tm.Para(para["runs"], para["attrs"]))
            para = None
        for _, k, l in items:
            if k:
                close()
                key, iw, ih = l
                f = min(1, 460 / iw)
                blocks.append(tm.Para([(tm.OBJ, {"img": {"m": key, "w": round(iw * f, 1), "h": round(ih * f, 1)}})], {}))
                prev = None
                continue
            down = l["y0"] - prev["y0"] if prev else 0
            lh = l["y1"] - l["y0"]
            words = "".join(FOLD.get(c, c) for c in t.text[l["a"]:l["b"]]).strip()
            bullet = re.match(r"[\u2022\u25cf\u25e6\u25aa\u2013-]\s+", words)
            new = (prev is None or abs(l["size"] - prev["size"]) > .8 or down > max(step, lh) * 1.3 or down < lh * .4 or prev["x1"] < right - (right - left) * .16
                   or l["x0"] > prev["x0"] + 9 or bullet)
            base = {}
            fam, bold, ital = family(l["font"]) if l["font"] else ("Times New Roman", False, False)
            if abs(l["size"] - body) > .8:
                base["size"] = round(l["size"] * 2) / 2
            base["font"] = fam
            if bold:
                base["b"] = True
            if ital:
                base["i"] = True
            col = t.font(l["a"])[2]
            if col not in ("#000000", "#ffffff"):
                base["color"] = col
            if new:
                close()
                at = {}
                mid = (l["x0"] + l["x1"]) / 2
                if abs(mid - w / 2) < 6 and l["x0"] > left + 24 and l["x1"] < right - 24:
                    at["align"] = "center"
                if bullet:
                    at["list"], words = "bullet", words[bullet.end():]
                para = {"runs": [(words, base)], "attrs": at, "x0": l["x0"]}
            elif para["runs"][-1][0].endswith("-") and words[:1].islower():
                para["runs"][-1] = (para["runs"][-1][0][:-1], para["runs"][-1][1])
                para["runs"].append((words, base))
            else:
                para["runs"].append((" " + words, base))
            if not new and para["x0"] > l["x0"] + 9 and para["attrs"].pop("align", None) is None and not para["attrs"].get("list"):
                para["attrs"].setdefault("first", round(para["x0"] - l["x0"], 1))
            prev = l
        close()
    d.media.items.update({k: v for k, v in s.media.items.items() if not k.endswith(".pdf")})
    w, h = s.shown_size(s.pages[0])
    d.page = {**d.page, "w": round(w, 1), "h": round(h, 1)}
    d.set_blocks(tuple(blocks) or (tm.Para([("", {})]),))
    d.undo = core.UndoStack()
    d.name = (os.path.splitext(os.path.basename(s.path))[0] if s.path else s.name)
    d.folder = os.path.dirname(s.path) if s.path else s.folder
    return d


def _pictures_of(s, p):
    """[(x, y, w, h, media key)]: pictures on a page, except one that fills it (a scan)."""
    src, n = s.source(p)
    pg = s.doc(src).get_page(n)
    pw, ph = s.size(p)
    out = []
    for im in pg.get_image_mapping() or ():
        a = im.area
        x, y, w, h = min(a.x1, a.x2), min(a.y1, a.y2), abs(a.x2 - a.x1), abs(a.y2 - a.y1)
        if w * h > pw * ph * .8 or w < 12 or h < 12:
            continue
        try:
            surf = pg.get_image(im.image_id)
            if surf is None:
                continue
            buf = io.BytesIO()
            surf.write_to_png(buf)
        except (cairo.Error, MemoryError):
            continue
        out.append((x, y, w, h, s.media.add(buf.getvalue())))
    return out
