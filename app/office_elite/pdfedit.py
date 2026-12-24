"""The PDF tab: reading, marking up, filling forms, signing, editing words and arranging pages."""
import bisect
import math
import os
import threading
from collections import OrderedDict

import cairo
from gi.repository import Gdk, GLib, Gtk, PangoCairo

from . import core, icons, pdfdoc as P, theme
from .editor import EditorView, form
from .picklist import PickList
from .textlayout import simple_layout, size_of
from .widgets import Canvas, ask, css, label, message, tool_button

GAP = 16
TW = 128                   # thumbnail width
SHIFT, CTRL = Gdk.ModifierType.SHIFT_MASK, Gdk.ModifierType.CONTROL_MASK
TOOLS = {   # tool: (cursor, what the status line says)
    "select": ("default", ""),
    "edit": ("text", "Click the words you want to change"),
    "text": ("text", "Click where the words should go"),
    "highlight": ("text", "Drag over words"),
    "underline": ("text", "Drag over words"),
    "strike": ("text", "Drag over words"),
    "note": ("cell", "Click where the note belongs"),
    "ink": ("crosshair", "Draw on the page"),
    "rect": ("crosshair", "Drag to draw"),
    "ellipse": ("crosshair", "Drag to draw"),
    "line": ("crosshair", "Drag to draw"),
    "arrow": ("crosshair", "Drag to draw"),
    "black": ("crosshair", "Drag over what must disappear"),
}
COLORS = {"highlight": "#ffe34d", "underline": "#c62828", "strike": "#c62828", "note": "#f2c230", "ink": "#1a5fb4", "text": "#15191e",
          "rect": "#c62828", "ellipse": "#c62828", "line": "#c62828", "arrow": "#c62828"}


class Renderer:
    """Draws pages on a thread of its own, so scrolling never waits for a heavy page."""

    def __init__(self, session, ready, budget=360 << 20):
        self.s, self.ready, self.budget = session, ready, budget
        self.done, self.want, self.size = OrderedDict(), [], 0
        self.cond, self.docs, self.stop = threading.Condition(), {}, False
        self.thread = threading.Thread(target=self._run, daemon=True, name="pdf-pages")
        self.thread.start()

    def key(self, p, scale):
        f = self.s.forms.get(p.src)
        return p.src, p.n, p.hides, p.turn, round(scale, 4), id(f) if f else 0

    def get(self, p, scale):
        """(picture, exact) or (None, False)"""
        k = self.key(p, scale)
        with self.cond:
            hit = self.done.get(k)
            if hit:
                self.done.move_to_end(k)
                return hit[0], True
            best = None
            for q, v in reversed(self.done.items()):       # another size of the same page stands in meanwhile
                if q[:4] == k[:4] and (best is None or abs(q[4] - scale) < abs(best[0] - scale)):
                    best = q[4], v[0]
        return (best[1] if best else None), False

    def ask(self, wants):
        with self.cond:
            self.want = [(self.key(p, z), p, z) for p, z in wants]
            self.cond.notify()

    def close(self):
        with self.cond:
            self.stop = True
            self.cond.notify()

    def _run(self):
        while True:
            with self.cond:
                self.want = [w for w in self.want if w[0] not in self.done]
                while not self.want and not self.stop:
                    self.cond.wait()
                    self.want = [w for w in self.want if w[0] not in self.done]
                if self.stop:
                    self.docs.clear()
                    return
                key, p, z = self.want[0]
            try:
                surf = self._draw(p, z)
            except Exception:                              # a broken page stays white; the rest goes on
                surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 8, 8)
                c = cairo.Context(surf)
                c.set_source_rgb(1, 1, 1)
                c.paint()
            cost = surf.get_stride() * surf.get_height()
            with self.cond:
                self.done[key] = surf, cost, self.s.forms.get(p.src)
                self.size += cost
                while self.size > self.budget and len(self.done) > 2:
                    self.size -= self.done.popitem(False)[1][1]
            GLib.idle_add(self.ready)

    def _draw(self, p, z):
        w, h = self.s.shown_size(p)
        z = min(z, math.sqrt(24e6 / max(1, w * h)))
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, round(w * z)), max(1, round(h * z)))
        cr = cairo.Context(surf)
        cr.scale(surf.get_width() / w, surf.get_height() / h)
        src, _ = self.s.source(p)
        d = self.docs.get(src)
        if d is None:
            if len(self.docs) > 16:
                self.docs.clear()
            d = self.docs[src] = self.s.doc(src, fresh=True)
        self.s.draw_page(cr, p, False, d)
        return surf


class PdfView(EditorView):
    icon = "pdf"

    def __init__(self, app, window, session):
        super().__init__(app, window, session)
        self.zoom, self.fit = 1.0, "width"
        self.mode, self.colors, self.width = "select", dict(COLORS), 2.0
        self.font = {"font": "Arial", "size": 12, "b": False, "i": False}
        self.tsel = None                                   # selected words: ((page, char), (page, char))
        self.msel = None                                   # selected mark: (page id, mark id)
        self.psel = {session.pages[0].id}                  # pages picked in the strip
        self.drag = self.live = None                       # what the pointer is doing; the mark as it looks meanwhile
        self.box = None                                    # the words or answer being typed
        self.matches, self.match_i = [], 0
        self.tops = [0]
        self.render = Renderer(session, self._ready)
        self._toolbar()
        self._findbar()
        body = Gtk.Paned()
        self.pack_start(body, True, True, 0)
        self.strip = css(Canvas(self._paint_strip), "panel")
        self.strip.set_size_request(TW + 48, -1)
        self.strip.hbar.set_no_show_all(True)
        body.pack1(self.strip, False, False)
        body.set_position(TW + 60)
        self.canvas = Canvas(self.paint)
        body.pack2(self.canvas, True, False)
        a = self.area = self.canvas.area
        a.connect("button-press-event", self._press)
        a.connect("motion-notify-event", self._motion)
        a.connect("button-release-event", self._release)
        a.connect("key-press-event", self._key)
        a.connect("size-allocate", lambda *_: self.fit and GLib.idle_add(self._fit))
        self.canvas.on_zoom = lambda d, x, y: self.set_zoom(self.zoom * (1.1 if d > 0 else 1 / 1.1), (x, y))
        for adj in (self.canvas.h, self.canvas.v):
            adj.connect("value-changed", lambda *_: self._scrolled())
        l = self.strip.area
        l.connect("button-press-event", self._strip_press)
        l.connect("motion-notify-event", self._strip_motion)
        l.connect("button-release-event", self._strip_release)
        l.connect("key-press-event", self._strip_key)
        self.strip_drag = None
        session.on_reset = self._reset
        if len(session.pages) < 2:
            self.strip.set_no_show_all(True)
        self._layout()
        self._context()

    # -- toolbar
    def _toolbar(self):
        self.add_common()
        for i, t, n in (("pointer", "Select words, forms and marks (Esc)", "tool-select"), ("edittext", "Change words that are on the page", "edit-text"),
                        ("textbox", "Add words", "insert-textbox")):
            self.tool(i, t, n, True)
        self.sep()
        for i, t, n in (("highlight", "Highlight", "mark-highlight"), ("underline", "Underline", "mark-underline"), ("note", "Note", "mark-note"),
                        ("brush", "Draw", "mark-ink")):
            self.tool(i, t, n, True)
        self.ink = self.color_button("bucket", "Color", self._recolor, False, "#ffe34d")
        self.sep()
        for i, t, n in (("sign", "Signature", "sign"), ("image", "Insert picture", "insert-image"), ("scan", "Scan pages into this file", "insert-scan")):
            self.tool(i, t, n)
        self.sep()
        for i, t, n in (("zoom-out", "Zoom out (Ctrl+-)", "zoom-out"), ("zoom-in", "Zoom in (Ctrl++)", "zoom-in"), ("find", "Find (Ctrl+F)", "find")):
            self.tool(i, t, n)
        bar = self.toolbar                                 # the pieces below show only while they apply
        self.lines = Gtk.Box(spacing=2, no_show_all=True)
        self.width_box = PickList("Line width", True, 3)
        for w in ("0.5", "1", "2", "3", "5", "8", "12"):
            self.width_box.append(w)
        self.width_box.connect("picked", lambda _, t: self._set_width(max(.2, min(60, float(t)))) if t.replace(".", "", 1).isdigit() else None)
        self.lines.pack_start(self.width_box, False, False, 6)
        bar.pack_start(self.lines, False, False, 0)
        self.type = self.toolbar = Gtk.Box(spacing=1, no_show_all=True)
        self.font_controls(lambda f: self._set_type(font=f), lambda v: self._set_type(size=v), 125)
        self.tool("bold", "Bold (Ctrl+B)", "bold", True)
        self.tool("italic", "Italic (Ctrl+I)", "italic", True)
        self.toolbar = bar
        bar.pack_start(self.type, False, False, 6)

    def _context(self):
        """Show the settings that belong to the tool or the selected mark."""
        m = self.mark()
        t = m["t"] if m else {"edit": "text"}.get(self.mode, self.mode)
        for w, on in ((self.type, t == "text"), (self.lines, t in ("ink", "rect", "ellipse", "line", "arrow"))):
            if on and not w.get_visible():
                for c in w.get_children():
                    c.show_all()
                w.show()
            elif not on:
                w.hide()
        if t == "text":
            f = m or self.font
            self.show_font(f.get("font"), f.get("size"))
            self.set_toggle("bold", f.get("b"))
            self.set_toggle("italic", f.get("i"))
        self.width_box.set_text("%g" % (m or {}).get("width", self.width))
        c = (m or {}).get("color") or self.colors.get(t if t in COLORS else "highlight")
        self.ink.set_color(c)
        for name, tool in (("tool-select", "select"), ("edit-text", "edit"), ("insert-textbox", "text"), ("mark-highlight", "highlight"),
                           ("mark-underline", "underline"), ("mark-note", "note"), ("mark-ink", "ink")):
            self.set_toggle(name, self.mode == tool)
        cur = Gdk.Cursor.new_from_name(self.get_display(), TOOLS[self.mode][0])
        if self.area.get_window():
            self.area.get_window().set_cursor(cur)
        self.area.queue_draw()
        if self.win and self.win.view is self:
            self.win.status.set_text(self.status())

    def set_tool(self, t):
        """Pick a tool. With words selected, the markers mark them right away."""
        self.commit()
        if t not in ("select",):
            self.may_edit()
        if t in P.LINES and self.tsel and self.tsel[0] != self.tsel[1]:
            return self._mark_words(t)
        self.mode = "select" if t == self.mode else t
        self.msel, self.tsel = None, None
        self._context()
        self.focus_canvas()

    def may_edit(self):
        if "edit" in self.session.locked:
            raise core.OfficeError("The owner of this file does not allow changes.")

    def status(self):
        n = len(self.session.pages)
        t = f"Page {self.current() + 1} of {n}   {round(self.zoom * 100)}%"
        tip = TOOLS[self.mode][1]
        if tip:
            t += "   " + tip
        elif self.matches and self.find_bar.get_visible():
            t += f"   Match {self.match_i + 1} of {len(self.matches)}"
        return t

    # -- layout
    def _layout(self):
        s, z, y, wide = self.session, self.zoom, GAP, 0
        self.tops, self.sizes = [], []
        for p in s.pages:
            w, h = s.shown_size(p)
            self.tops.append(y)
            self.sizes.append((w * z, h * z))
            y += h * z + GAP
            wide = max(wide, w * z)
        self.canvas.set_size(wide + 2 * GAP, y)
        self.strip.set_size(TW, self._strip_layout())
        self._place_box()

    def _fit(self):
        vw, vh = self.canvas.view
        if vw < 60 or not self.fit:
            return False
        i = self.current()
        w = max(self.session.shown_size(p)[0] for p in self.session.pages)
        z = (vw - 2 * GAP) / w
        if self.fit == "page":
            z = min(z, (vh - 2 * GAP) / max(self.session.shown_size(p)[1] for p in self.session.pages))
        else:
            z = min(z, 1.3)
        z = max(.1, min(6, z))
        if abs(z - self.zoom) > .001:
            self._zoom_to(z, i)
        return False

    def _zoom_to(self, z, page=None):
        i = self.current() if page is None else page
        off = (self.canvas.sy - self.tops[i]) / self.zoom if i < len(self.tops) else 0
        self.zoom = z
        self._layout()
        self.canvas.v.set_value(self.tops[i] + off * z)
        self.win and self.win.view is self and self.win.status.set_text(self.status())

    def set_zoom(self, z, at=None):
        z = max(.1, min(6, z))
        self.fit = None
        if at:
            i, x, y = self.to_shown(*at)
            self.zoom = z
            self._layout()
            ox, oy = self.origin(i, scrolled=False)
            self.canvas.h.set_value(ox + x * z - at[0])
            self.canvas.v.set_value(oy + y * z - at[1])
            self.win.status.set_text(self.status())
        else:
            self._zoom_to(z)

    def origin(self, i, scrolled=True):
        vw = self.canvas.view[0]
        x = max(GAP, (max(vw, self.canvas.size[0]) - self.sizes[i][0]) / 2)
        y = self.tops[i]
        return (round(x - self.canvas.sx), round(y - self.canvas.sy)) if scrolled else (x, y)

    def current(self):
        """The page that fills most of the window."""
        if not self.tops:
            return 0
        mid = self.canvas.sy + min(self.canvas.view[1] * .4, 300)
        return max(0, min(len(self.session.pages) - 1, bisect.bisect_right(self.tops, mid) - 1))

    def to_shown(self, x, y):
        """Pointer to (page, x, y) in points of the page as it is shown. The nearest page when between two."""
        i = max(0, bisect.bisect_right(self.tops, y + self.canvas.sy + GAP / 2) - 1)
        i = min(i, len(self.session.pages) - 1)
        ox, oy = self.origin(i)
        return i, (x - ox) / self.zoom, (y - oy) / self.zoom

    def matrix(self, i):
        """From the page as filed to the window."""
        p = self.session.pages[i]
        w, h = self.session.size(p)
        ox, oy = self.origin(i)
        return P.turned(w, h, p.turn) * cairo.Matrix(self.zoom, 0, 0, self.zoom, ox, oy)

    def to_page(self, x, y, i=None):
        """Pointer to (page, x, y) as filed."""
        if i is None:
            i = self.to_shown(x, y)[0]
        return (i, *P.inverse(self.matrix(i)).transform_point(x, y))

    def go(self, i, y=0):
        i = max(0, min(len(self.session.pages) - 1, i))
        self.canvas.v.set_value(self.tops[i] - GAP / 2 + y * self.zoom)

    def reveal(self, i, box):
        ox, oy = self.origin(i, False)
        m = self.matrix(i)
        x, y, w, h = P.map_box(m, *box)
        self.canvas.reveal(x + self.canvas.sx, y + self.canvas.sy, w, h, 90)

    def _scrolled(self):
        self._place_box()
        if self.win and self.win.view is self:
            self.win.status.set_text(self.status())
        self.strip.area.queue_draw()

    def _ready(self):
        self.area.queue_draw()
        self.strip.area.queue_draw()
        return False

    def _reset(self):
        """After any change, undo included."""
        s = self.session
        for key, d in list(s._docs.items()):               # the open form shows the answers as they are now
            if s.forms.get(key) or getattr(d, "oe_base", None):
                s.fill(d, key)
        ids = {p.id for p in s.pages}
        self.psel &= ids
        if self.msel and self.mark() is None:
            self.msel = None
        self.tsel = None
        if self.find_bar.get_visible():
            self.matches = self.session.find(self.find_entry.get_text())
            self.match_i = min(self.match_i, max(0, len(self.matches) - 1))
        if len(ids) > 1:
            self.strip.set_no_show_all(False)
        self._layout()
        self.area.queue_draw()
        self.strip.area.queue_draw()

    # -- painting
    def paint(self, cr, w, h):
        cr.set_source_rgb(.702, .725, .737)
        cr.paint()
        s, k, wants = self.session, self.get_scale_factor(), []
        first = max(0, bisect.bisect_right(self.tops, self.canvas.sy) - 1)
        i = first
        while i < len(s.pages) and self.tops[i] - self.canvas.sy < h:
            p = s.pages[i]
            ox, oy = self.origin(i)
            pw, ph = self.sizes[i]
            cr.set_source_rgba(.1, .15, .2, .22)
            cr.rectangle(ox + 2, oy + 3, pw, ph)
            cr.fill()
            q = p
            if self.box and self.box.page == i and self.box.mark and self.box.mark.get("hide") and self.box.new:
                q = p.but(marks=p.marks + (self.box.first,))         # the printed words are off the page while they are retyped
            pic, exact = self.render.get(q, self.zoom * k)
            cr.save()
            cr.rectangle(ox, oy, round(pw), round(ph))
            cr.clip()
            cr.set_source_rgb(1, 1, 1)
            cr.paint()
            if pic:
                cr.save()
                cr.translate(ox, oy)
                cr.scale(pw / pic.get_width(), ph / pic.get_height())
                cr.set_source_surface(pic)
                if exact:
                    cr.get_source().set_filter(cairo.FILTER_NEAREST if abs(pic.get_width() - pw * k) < 1 else cairo.FILTER_GOOD)
                cr.paint()
                cr.restore()
            if not exact:
                wants.append((q, self.zoom * k))
            cr.transform(self.matrix(i))
            self._paint_over(cr, i, p)
            cr.restore()
            i += 1
        ahead = [(s.pages[j], self.zoom * k) for j in (i, first - 1) if 0 <= j < len(s.pages)]
        self.render.ask(wants + self._strip_wants() + ahead)
        self._paint_frame(cr)

    def _paint_over(self, cr, i, p):
        s = self.session
        editing = self.box and self.box.mark and self.box.mark["id"]
        for m in p.marks:
            if m["id"] == editing:
                continue
            if self.live and self.live[1]["id"] == m["id"]:
                continue
            P.draw_mark(cr, m, s.media)
        if self.live and self.live[0] == i:
            P.draw_mark(cr, self.live[1], s.media)
        if self.find_bar.get_visible():
            cr.set_source_rgba(1, .8, .1, .4)
            for n, (q, a, b) in enumerate(self.matches):
                if q == i:
                    for x0, y0, x1, y1 in s.words(p).quads(a, b):
                        cr.rectangle(x0, y0, x1 - x0, y1 - y0)
                    if n == self.match_i:
                        cr.set_source_rgba(1, .5, 0, .5)
                    cr.fill()
                    cr.set_source_rgba(1, .8, .1, .4)
        r = self.range_on(i)
        if r and r[0] != r[1]:
            for x0, y0, x1, y1 in s.words(p).quads(*r):
                cr.rectangle(x0, y0, x1 - x0, y1 - y0)
            cr.set_source_rgba(*icons.ACCENT, .32)
            cr.fill()
        if self.mode == "select" and "edit" not in s.locked:
            for x, y, w, h, f in s.fields(p):              # a light tint shows where answers go
                if not f.is_read_only():
                    cr.rectangle(x, y, w, h)
            cr.set_source_rgba(*icons.ACCENT, .1)
            cr.fill()

    def _paint_frame(self, cr):
        m, i = self.mark(), self.mark_page()
        if m is None or self.box:
            return
        if self.live and self.live[1]["id"] == m["id"]:
            m = self.live[1]
        x, y, w, h = P.map_box(self.matrix(i), *P.mark_box(m))
        cr.set_source_rgb(*icons.ACCENT)
        cr.set_line_width(1.2)
        cr.rectangle(round(x) - 2.5, round(y) - 2.5, round(w) + 5, round(h) + 5)
        cr.stroke()
        for hx, hy in self._handles(m, i).values():
            cr.arc(hx, hy, 5, 0, 7)
            cr.set_source_rgb(.94, .98, .97)
            cr.fill_preserve()
            cr.set_source_rgb(*icons.ACCENT)
            cr.stroke()

    def _handles(self, m, i):
        if m["t"] in P.LINES or m["t"] == "note":
            return {}
        if m["t"] in ("line", "arrow"):
            a, b = m["paths"][0][0], m["paths"][0][-1]
            k = self.matrix(i)
            return {"a": k.transform_point(*a), "b": k.transform_point(*b)}
        x, y, w, h = P.map_box(self.matrix(i), *P.mark_box(m))
        x, y, w, h = x - 2, y - 2, w + 4, h + 4
        if m["t"] == "text":
            return {"e": (x + w, y + h / 2)}
        return {"nw": (x, y), "ne": (x + w, y), "se": (x + w, y + h), "sw": (x, y + h)}

    # -- marks
    def mark_page(self):
        return next((i for i, p in enumerate(self.session.pages) if self.msel and p.id == self.msel[0]), None)

    def mark(self):
        i = self.mark_page()
        return next((m for m in self.session.pages[i].marks if m["id"] == self.msel[1]), None) if i is not None else None

    def put(self, i, m, caption, merge=None):
        """Add a mark to a page, or swap the one with the same id."""
        self.may_edit()
        p = self.session.pages[i]
        old = [q["id"] for q in p.marks]
        marks = tuple(m if q["id"] == m["id"] else q for q in p.marks) if m["id"] in old else p.marks + (m,)
        self.session.set_page(i, p.but(marks=marks), caption, merge and merge + m["id"])

    def hit_mark(self, i, x, y):
        near = 5 / self.zoom
        for m in reversed(self.session.pages[i].marks):
            if m["t"] in P.LINES:
                if any(a - 1 <= x <= c + 1 and b - 1 <= y <= d + 1 for a, b, c, d in m["quads"]):
                    return m
            elif m["t"] in P.BOXED:
                bx, by, bw, bh = P.mark_box(m)
                if bx - 2 <= x <= bx + bw + 2 and by - 2 <= y <= by + bh + 2:
                    if m["t"] in ("rect", "ellipse") and not m.get("fill") and bx + near < x < bx + bw - near and by + near < y < by + bh - near:
                        continue                           # an empty frame is held by its edge
                    if m["t"] == "text" and not m["text"].strip():
                        continue
                    return m
            else:
                for path in m["paths"]:
                    pts = path if len(path) > 1 else path * 2
                    if any(_dist(x, y, a, b) < near + m["width"] / 2 for a, b in zip(pts, pts[1:])):
                        return m
        return None

    def _new(self, t, **k):
        return {"id": core.new_id(), "t": t, "color": self.colors.get(t, "#15191e"), **k}

    def _mark_words(self, t):
        self.may_edit()
        a, b = sorted(self.tsel)
        pages = list(self.session.pages)
        for i in range(a[0], b[0] + 1):
            r = self.range_on(i)
            q = self.session.words(pages[i]).quads(*r)
            if q:
                pages[i] = pages[i].but(marks=pages[i].marks + (self._new(t, quads=[[round(v, 2) for v in x] for x in q]),))
        self.tsel = None
        self.session.change(t.capitalize(), pages)

    def _recolor(self, c):
        m = self.mark()
        t = m["t"] if m else {"edit": "text", "select": "highlight"}.get(self.mode, self.mode)
        if t in self.colors:
            self.colors[t] = c
        if self.box and self.box.mark:
            self.box.set_mark({**self.box.mark, "color": c})
        elif m and "color" in m:
            self.put(self.mark_page(), {**m, "color": c}, "Color")
        self._context()

    def _set_width(self, w):
        self.width = w
        m = self.mark()
        if m and "width" in m:
            self.put(self.mark_page(), {**m, "width": w}, "Line width")
        self.focus_canvas()

    def _set_type(self, **k):
        self.font.update(k)
        if self.box and self.box.mark:
            self.box.set_mark({**self.box.mark, **k})
        elif self.mark() and self.mark()["t"] == "text":
            i = self.mark_page()
            self.put(i, self.sized({**self.mark(), **k}), "Text style")
        self._context()

    def cmd_bold(self):
        self._set_type(b=not (self.box.mark if self.box and self.box.mark else self.mark() or self.font).get("b"))

    def cmd_italic(self):
        self._set_type(i=not (self.box.mark if self.box and self.box.mark else self.mark() or self.font).get("i"))

    def sized(self, m):
        """A text mark with a box that fits its words. The corner where reading starts stays put."""
        i = next((i for i, p in enumerate(self.session.pages) if any(q["id"] == m["id"] for q in p.marks)), None)
        p = self.session.pages[i if i is not None else self.box.page if self.box else self.current()]
        w, h = self.session.size(p)
        r = m.get("r", 0)
        up = P.turned(w, h, r)                             # the page turned so that these words are upright
        x, y, bw, _ = P.map_box(up, *P.mark_box(m))
        tw, th = P.text_size(m, bw)
        bw = tw + 1 if m.get("auto") else bw
        bx = P.map_box(P.inverse(up), x, y, max(4, bw), max(m["size"] * 1.1, th))
        return {**m, "x": round(bx[0], 2), "y": round(bx[1], 2), "w": round(bx[2], 2), "h": round(bx[3], 2)}

    # -- pointer
    def _press(self, w, e):
        self.area.grab_focus()
        self.commit()
        s = self.session
        i, x, y = self.to_page(e.x, e.y)
        pw, ph = s.size(s.pages[i])
        on = 0 <= x <= pw and 0 <= y <= ph
        if e.button == 3:
            m = self.hit_mark(i, x, y) if on else None
            if m:
                self.msel, self.tsel = (s.pages[i].id, m["id"]), None
                self._context()
            self._menu(e, i, bool(m))
            return True
        if e.button != 1:
            self.drag = ("pan", e.x, e.y, self.canvas.sx, self.canvas.sy) if e.button == 2 else None
            return True
        t = self.mode
        if t in ("select", "edit") or t in P.LINES or t in ("text", "note"):
            hit = self._press_mark(e, i, x, y, on)
            if hit:
                return True
        if t != "select" and "edit" in s.locked:
            return True
        if t == "select":
            if on and self._press_field(e, i, x, y):
                return True
        if t == "edit":
            if on and e.type == Gdk.EventType.BUTTON_PRESS:
                self._edit_words(i, x, y)
            return True
        if t == "text":
            if on:
                self._start_text(i, x, y)
            return True
        if t == "note":
            if on:
                self._note(i, x, y)
            return True
        if t == "select" or t in P.LINES:
            words = s.words(s.pages[i])
            if t != "select" and not words.over(x, y) and not words.lines:
                self.drag = ("box", i, x, y)               # a page without words: mark an area
                return True
            c = words.at(x, y)
            if e.type == Gdk.EventType._2BUTTON_PRESS:
                a, b = words.word(c)
                self.tsel, self.drag = ((i, a), (i, b)), ("done",)
            elif e.type == Gdk.EventType._3BUTTON_PRESS:
                l = next(((a, b) for a, b, *_ in words.lines if a <= c <= b), (c, c))
                self.tsel, self.drag = ((i, l[0]), (i, l[1])), ("done",)
            elif e.state & SHIFT and self.tsel:
                self.tsel, self.drag = (self.tsel[0], (i, c)), ("text",)
            else:
                self.tsel, self.drag = ((i, c), (i, c)), ("text", i, x, y)
            self.msel = None
            self._context()
            return True
        if not on:
            return True
        if t == "ink":
            self.live = (i, self._new("ink", paths=[[[round(x, 2), round(y, 2)]]], width=self.width))
            self.drag = ("ink", i)
        elif t in ("line", "arrow"):
            self.live = (i, self._new(t, paths=[[[x, y], [x, y]]], width=self.width))
            self.drag = ("line", i, x, y)
        else:
            self.drag = ("box", i, x, y)
        self.msel = None
        self._context()
        return True

    def _press_mark(self, e, i, x, y, on):
        """Take hold of a mark or one of its handles."""
        s, m = self.session, self.mark()
        if m and "edit" not in s.locked:
            for k, (hx, hy) in self._handles(m, self.mark_page()).items():
                if math.hypot(e.x - hx, e.y - hy) < 9:
                    self.drag = ("size", self.mark_page(), k, m)
                    return True
        if not on:
            return False
        m = self.hit_mark(i, x, y)
        if m is None or (self.mode in P.LINES and m["t"] in P.LINES):
            return False
        self.msel, self.tsel = (s.pages[i].id, m["id"]), None
        if e.type == Gdk.EventType._2BUTTON_PRESS or (self.mode in ("edit", "text") and m["t"] == "text"):
            if m["t"] == "text":
                self._open_text(i, m)
            elif m["t"] == "note":
                self._note(i, x, y, m)
        else:
            self.drag = ("move", i, x, y, m) if m["t"] not in P.LINES and "edit" not in s.locked else ("done",)
        self._context()
        return True

    def _motion(self, w, e):
        d = self.drag
        if not d:
            self._hover(e)
            return True
        if d[0] == "pan":
            self.canvas.h.set_value(d[3] + d[1] - e.x)
            self.canvas.v.set_value(d[4] + d[2] - e.y)
        elif d[0] == "text":
            i, x, y = self.to_page(e.x, e.y)
            self.tsel = (self.tsel[0], (i, self.session.words(self.session.pages[i]).at(x, y)))
            vh = self.canvas.view[1]
            if e.y < 12 or e.y > vh - 12:
                self.canvas.v.set_value(self.canvas.sy + (-24 if e.y < 12 else 24))
        elif d[0] == "ink":
            _, x, y = self.to_page(e.x, e.y, d[1])
            pts = self.live[1]["paths"][0]
            if math.hypot(x - pts[-1][0], y - pts[-1][1]) * self.zoom > 1.6:
                pts.append([round(x, 2), round(y, 2)])
        elif d[0] == "line":
            _, x, y = self.to_page(e.x, e.y, d[1])
            if e.state & SHIFT:                            # level, upright or halfway
                a = round(math.atan2(y - d[3], x - d[2]) / (math.pi / 4)) * math.pi / 4
                r = math.hypot(x - d[2], y - d[3])
                x, y = d[2] + r * math.cos(a), d[3] + r * math.sin(a)
            self.live[1]["paths"][0][1] = [round(x, 2), round(y, 2)]
        elif d[0] == "box":
            _, x, y = self.to_page(e.x, e.y, d[1])
            bx = (min(x, d[2]), min(y, d[3]), abs(x - d[2]), abs(y - d[3]))
            t = self.mode
            if t in P.LINES:
                m = self._new(t, quads=[[bx[0], bx[1], bx[0] + bx[2], bx[1] + bx[3]]])
            else:
                if e.state & SHIFT and t != "black":
                    q = max(bx[2], bx[3])
                    bx = (d[2] if x >= d[2] else d[2] - q, d[3] if y >= d[3] else d[3] - q, q, q)
                m = self._new(t, x=round(bx[0], 2), y=round(bx[1], 2), w=round(bx[2], 2), h=round(bx[3], 2), width=self.width, fill=None)
            self.live = (d[1], m)
        elif d[0] == "move":
            i, x, y = self.to_page(e.x, e.y, d[1])
            if self.live or math.hypot(x - d[2], y - d[3]) * self.zoom > 3:
                self.live = (i, P.moved(d[4], round(x - d[2], 2), round(y - d[3], 2)))
        elif d[0] == "size":
            self._resize(d, e)
        self.area.queue_draw()
        return True

    def _resize(self, d, e):
        _, i, k, m = d
        _, x, y = self.to_page(e.x, e.y, i)
        if k in ("a", "b"):
            path = [list(m["paths"][0][0]), list(m["paths"][0][-1])]
            path[k == "b"] = [round(x, 2), round(y, 2)]
            self.live = (i, {**m, "paths": [path]})
            return
        M = self.matrix(i)
        bx, by, bw, bh = P.map_box(M, *P.mark_box(m))
        x0, y0, x1, y1 = bx, by, bx + bw, by + bh
        if "w" in k:
            x0 = min(e.x, x1 - 6)
        if "e" in k:
            x1 = max(e.x, x0 + 6)
        if "n" in k:
            y0 = min(e.y, y1 - 6)
        if "s" in k:
            y1 = max(e.y, y0 + 6)
        if m["t"] == "image" and not e.state & SHIFT and bw and bh:       # pictures keep their shape
            r = max((x1 - x0) / bw, (y1 - y0) / bh)
            nw, nh = bw * r, bh * r
            x0, x1 = (x1 - nw, x1) if "w" in k else (x0, x0 + nw)
            y0, y1 = (y1 - nh, y1) if "n" in k else (y0, y0 + nh)
        n = P.resized(m, *(round(v, 2) for v in P.map_box(P.inverse(M), x0, y0, x1 - x0, y1 - y0)))
        self.live = (i, self.sized(n) if m["t"] == "text" else n)

    def _release(self, w, e):
        d, self.drag = self.drag, None
        live, self.live = self.live, None
        if not d:
            return True
        if d[0] == "text" and len(d) > 1:
            if self.tsel[0] == self.tsel[1]:
                self.tsel = None
                if self.mode == "select":
                    self._follow(d[1], d[2], d[3])
        if d[0] in ("text", "done") and self.mode in P.LINES and self.tsel and self.tsel[0] != self.tsel[1]:
            self._mark_words(self.mode)
        if live:
            i, m = live
            bx = P.mark_box(m)
            if d[0] in ("box", "line") and max(bx[2], bx[3]) * self.zoom < 4:
                pass                                       # a click, not a drag
            else:
                self.put(i, m, {"move": "Move", "size": "Resize"}.get(d[0], "Black out" if m["t"] == "black" else "Draw"))
                if d[0] in ("box", "line") and m["t"] not in P.LINES and m["t"] != "black":
                    self.mode, self.msel = "select", (self.session.pages[i].id, m["id"])
        self._context()
        return True

    def _hover(self, e):
        if self.mode != "select":
            return
        i, x, y = self.to_page(e.x, e.y)
        p, name, tip = self.session.pages[i], "default", None
        m = self.hit_mark(i, x, y)
        if m:
            name = "move" if m["t"] not in P.LINES else "pointer"
            tip = m.get("text") if m["t"] == "note" else None
        elif any(a <= x <= a + c and b <= y <= b + d and not f.is_read_only() for a, b, c, d, f in self.session.fields(p)):
            name = "pointer"
        else:
            to = self._link(i, x, y)
            if to is not None:
                name, tip = "pointer", to if isinstance(to, str) else f"Page {to + 1}"
            elif self.session.words(p).over(x, y):
                name = "text"
        if getattr(self, "_cur", None) != (name, tip):
            self._cur = (name, tip)
            self.area.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), name))
            self.area.set_tooltip_text(tip)

    def _link(self, i, x, y):
        return next((to for a, b, c, d, to in self.session.links(self.session.pages[i]) if a <= x <= a + c and b <= y <= b + d), None)

    def _follow(self, i, x, y):
        to = self._link(i, x, y)
        if isinstance(to, str):
            if ask(self.win, "Open this link?", to, ["Cancel", "Open"], 1) == 1:
                self.open_link(to)
        elif to is not None:
            self.go(to)

    # -- typing
    def commit(self):
        """Finish what is being typed."""
        b, self.box = self.box, None
        if b:
            b.finish()
            self._context()

    def ready_to_save(self):
        self.commit()
        self.session.seen = self.current()

    def _place_box(self):
        if self.box:
            self.box.place()

    def _start_text(self, i, x, y):
        p = self.session.pages[i]
        w, h = self.session.size(p)
        up = P.turned(w, h, p.turn)
        ux, uy = up.transform_point(x, y)
        size = self.font["size"]
        bx = P.map_box(P.inverse(up), ux, uy - size * .6, 8, size * 1.2)
        m = self._new("text", x=bx[0], y=bx[1], w=bx[2], h=bx[3], r=p.turn, text="", auto=True, **self.font)
        self.box = TextBox(self, i, m, True)

    def _open_text(self, i, m):
        self.may_edit()
        self.font.update({k: m.get(k) for k in ("font", "size", "b", "i")})
        self.box = TextBox(self, i, m)

    def _edit_words(self, i, x, y):
        """Lift one line of printed words off the page, to be typed over."""
        s = self.session
        p = s.pages[i]
        t = s.words(p)
        l = next((l for l in t.lines if l[2] - 3 <= x <= l[4] + 3 and l[3] - 2 <= y <= l[5] + 2), None)
        if l is None:
            self.win.status.set_text("There are no words here. " + (
                "This page is a picture: use Tools, Recognize Text first." if not t.lines else "Click a line of text, or use Add words."))
            return
        a, b, x0, y0, x1, y1 = l
        words = "".join(P.FOLD.get(c, c) for c in t.text[a:b]).rstrip()
        name, size, color = t.font(a)
        up = y1 - y0 > (x1 - x0) * 1.5 and b - a > 2
        size = size or (min(x1 - x0, y1 - y0) if up else y1 - y0) * .8
        if up:                                             # words that run up or down the page
            r = 270 if t.boxes[b - 1][1] > t.boxes[a][1] else 90
        else:
            r = 0
        fam, bold, ital = P.family(name) if name else ("Times New Roman", False, False)
        if not name:                                       # a scan: printed height decides the size
            size = round(size * 2) / 2
        m = {"id": core.new_id(), "t": "text", "text": words, "font": fam, "size": round(size, 2), "b": bold, "i": ital, "color": color, "auto": True,
             "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0, "r": r}
        tw, th = P.text_size(m)
        wide = (y1 - y0) if up else (x1 - x0)
        if not name and tw > 1:                            # match the printed width
            m["size"] = max(5, round(m["size"] * wide / tw * 4) / 4)
            tw, th = P.text_size(m)
        if up:
            m.update(x=(x0 + x1 - th) / 2, w=th, h=tw + 1)
        else:
            m.update(y=(y0 + y1 - th) / 2, h=th, w=tw + 1)
        paper = s.paper_color(p, (x0, y0, x1, y1))
        m["hide"] = [[round(v, 2) for v in (x0, y0, x1, y1)] + ([paper] if paper else [])]
        self.font.update(font=fam, size=m["size"], b=bold, i=ital)
        self.box = TextBox(self, i, m, True, words)

    def _note(self, i, x, y, m=None):
        r = form(self.win, "Note", [("text", "Note", "text", m["text"] if m else "")], "Save note")
        if r is None or not r["text"].strip():
            return
        if m:
            self.put(i, {**m, "text": r["text"].strip()}, "Note")
        else:
            n = self._new("note", x=x - P.NOTE / 2, y=y - P.NOTE / 2, w=P.NOTE, h=P.NOTE, r=self.session.pages[i].turn,
                          text=r["text"].strip(), by=self.app.prefs.get("author", ""))
            self.put(i, n, "Note")
        self.mode = "select"
        self._context()

    # -- forms
    def _press_field(self, e, i, x, y):
        s = self.session
        p = s.pages[i]
        for a, b, w, h, f in s.fields(p):
            if a <= x <= a + w and b <= y <= b + h:
                Poppler, _ = P.libs()
                T, t = Poppler.FormFieldType, f.get_field_type()
                if t == T.SIGNATURE:
                    self.cmd_sign((i, a, b, w, h))
                    return True
                if f.is_read_only():
                    return False
                self.may_edit()
                self.tsel = self.msel = None
                if t == T.BUTTON:
                    if f.button_get_button_type() == Poppler.FormButtonType.PUSH:
                        return False
                    radio = f.button_get_button_type() == Poppler.FormButtonType.RADIO
                    self.answer(p.src, f, True if radio else not f.button_get_state(), p)
                elif t == T.TEXT:
                    self.box = FieldBox(self, i, (a, b, w, h), f)
                elif t == T.CHOICE:
                    self._choices(e, p, f)
                return True
        return False

    def answer(self, src, f, v, page=None):
        """Store the answer to one form field."""
        Poppler, _ = P.libs()
        s = self.session
        ans = dict(s.forms.get(src, {}))
        d = s.doc(src)
        base = getattr(d, "oe_base", {})
        fid = str(f.get_id())
        base.setdefault(fid, P.field_value(f))
        d.oe_base = base
        if f.get_field_type() == Poppler.FormFieldType.BUTTON and f.button_get_button_type() == Poppler.FormButtonType.RADIO:
            for q in s.pages:                              # one of a group
                if q.src == src:
                    for *_, g in s.fields(q):
                        if (g.get_field_type() == f.get_field_type() and g.button_get_button_type() == f.button_get_button_type()
                                and g.get_name() == f.get_name() and str(g.get_id()) != fid):
                            base.setdefault(str(g.get_id()), P.field_value(g))
                            ans[str(g.get_id())] = False
        ans.pop(fid, None)
        ans[fid] = v                                       # last, so that it wins over the others in its group
        s.change("Fill in", forms={**s.forms, src: ans})
        s.fill(d, src)

    def _choices(self, e, p, f):
        m = Gtk.Menu()
        for k in range(f.choice_get_n_items()):
            it = Gtk.MenuItem(label=f.choice_get_item(k) or " ")
            it.connect("activate", lambda _, k=k: self.answer(p.src, f, [k]))
            m.append(it)
        m.attach_to_widget(self.area, None)
        theme.round_menu(m)
        m.show_all()
        m.popup_at_pointer(e)

    def next_field(self, i, f, back=False):
        """Go on to the next answer, across pages."""
        Poppler, _ = P.libs()
        out = []
        for k, p in enumerate(self.session.pages):
            fs = [q for q in self.session.fields(p) if q[4].get_field_type() == Poppler.FormFieldType.TEXT and not q[4].is_read_only()]
            out += [(k, q) for q in sorted(fs, key=lambda q: (round(q[1] / 6), q[0]))]
        at = next((n for n, (k, q) in enumerate(out) if k == i and q[4].get_id() == f.get_id()), None)
        self.commit()
        if at is not None and out:
            k, q = out[(at + (-1 if back else 1)) % len(out)]
            self.reveal(k, q[:4])
            self.box = FieldBox(self, k, q[:4], q[4])

    # -- words
    def range_on(self, i):
        """The selected characters of one page."""
        if not self.tsel:
            return None
        a, b = sorted(self.tsel)
        if not a[0] <= i <= b[0]:
            return None
        n = len(self.session.words(self.session.pages[i]).text)
        return a[1] if i == a[0] else 0, b[1] if i == b[0] else n

    def selected_text(self):
        if not self.tsel:
            return ""
        a, b = sorted(self.tsel)
        return "\n".join(self.session.words(self.session.pages[i]).text[slice(*self.range_on(i))] for i in range(a[0], b[0] + 1))

    def cmd_copy(self):
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        m = self.mark()
        if m and m.get("text"):
            clip.set_text(m["text"], -1)
        elif self.tsel:
            if "copy" in self.session.locked:
                raise core.OfficeError("The owner of this file does not allow copying.")
            clip.set_text("".join(P.FOLD.get(c, c) for c in self.selected_text()), -1)
        self._clip = (dict(m) if m else None)

    def cmd_cut(self):
        if self.mark():
            self.cmd_copy()
            self.cmd_delete()

    def cmd_paste(self):
        self.may_edit()
        clip = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        m = getattr(self, "_clip", None)
        if m:
            n = P.moved({k: v for k, v in m.items() if k != "hide"}, 14, 14)
            n["id"] = core.new_id()
            i = self.current()
            self.put(i, n, "Paste")
            self._clip, self.msel = n, (self.session.pages[i].id, n["id"])
            return self._context()
        pb = clip.wait_for_image()
        if pb:
            return self._add_picture(bytes(pb.save_to_bufferv("png", [], [])[1]))
        t = clip.wait_for_text()
        if t:
            i, x, y = self._middle()
            m = self.sized(self._new("text", x=x - 120, y=y, w=240, h=20, text=t.strip(), **self.font))
            self.put(i, m, "Paste")

    def cmd_select_all(self):
        n = len(self.session.pages) - 1
        self.msel = None
        self.tsel = ((0, 0), (n, len(self.session.words(self.session.pages[n]).text)))
        self.area.queue_draw()

    def cmd_delete(self):
        if self.strip.area.has_focus():
            return self.cmd_page_delete()
        m = self.mark()
        if m:
            self.may_edit()
            i = self.mark_page()
            p = self.session.pages[i]
            if m.get("hide"):                              # the printed words come back only with Undo
                m = {**m, "text": ""}
                self.session.set_page(i, p.but(marks=tuple(m if q["id"] == m["id"] else q for q in p.marks)), "Delete words")
            else:
                self.session.set_page(i, p.but(marks=tuple(q for q in p.marks if q["id"] != m["id"])), "Delete")
            self.msel = None
            self._context()

    # -- commands: tools
    def cmd_tool_select(self):
        self.mode = "select"
        self.commit()
        self._context()

    def cmd_edit_text(self):
        self.set_tool("edit")

    def cmd_insert_textbox(self):
        self.set_tool("text")

    def cmd_mark_highlight(self):
        self.set_tool("highlight")

    def cmd_mark_underline(self):
        self.set_tool("underline")

    def cmd_mark_strike(self):
        self.set_tool("strike")

    def cmd_mark_note(self):
        self.set_tool("note")

    def cmd_mark_ink(self):
        self.set_tool("ink")

    def cmd_shape_rect(self):
        self.set_tool("rect")

    def cmd_shape_ellipse(self):
        self.set_tool("ellipse")

    def cmd_shape_line(self):
        self.set_tool("line")

    def cmd_shape_arrow(self):
        self.set_tool("arrow")

    def cmd_black_out(self):
        self.set_tool("black")

    def _middle(self):
        """(page, x, y) in the middle of the window, as filed."""
        vw, vh = self.canvas.view
        i = self.current()
        _, x, y = self.to_page(vw / 2, vh / 2, i)
        w, h = self.session.size(self.session.pages[i])
        return i, max(60, min(w - 60, x)), max(60, min(h - 60, y))

    def _add_picture(self, data, wide=None, field=None):
        self.may_edit()
        key = self.session.media.add(data)
        pb = P.pixbuf_of(data)
        pw, ph = pb.get_width(), pb.get_height()
        if field:
            i, x, y, w, h = field
            k = min(w / pw, h / ph)
            m = self._new("image", key=key, x=x + (w - pw * k) / 2, y=y + (h - ph * k) / 2, w=pw * k, h=ph * k)
        else:
            i, x, y = self._middle()
            r = self.session.pages[i].turn
            sw, sh = self.session.shown_size(self.session.pages[i])
            k = min((wide or min(pw * .75, sw * .5)) / pw, sh * .5 / ph)
            w, h = (pw * k, ph * k) if r % 180 == 0 else (ph * k, pw * k)
            m = self._new("image", key=key, x=x - w / 2, y=y - h / 2, w=w, h=h, r=r)
        m.pop("color")
        self.put(i, {k: round(v, 2) if isinstance(v, float) else v for k, v in m.items()}, "Picture")
        self.mode, self.msel = "select", (self.session.pages[i].id, m["id"])
        self._context()

    def cmd_insert_image(self):
        self.may_edit()
        r = self.pick_image()
        if r:
            self._add_picture(self.session.media.get(r[0]))

    def cmd_sign(self, field=None):
        self.may_edit()
        from .signui import choose_signature
        data = choose_signature(self.win)
        if data:
            self._add_picture(data, 170, field)

    # -- commands: pages
    def picked(self):
        """Numbers of the pages picked in the strip, else the one on screen."""
        got = [i for i, p in enumerate(self.session.pages) if p.id in self.psel]
        return got if got and self.strip.get_visible() and (len(got) > 1 or self.strip.area.has_focus()) else [self.current()]

    def _turn(self, d):
        self.may_edit()
        k = set(self.picked())
        self.session.change("Turn pages", [p.but(turn=p.turn + d) if i in k else p for i, p in enumerate(self.session.pages)])
        self.fit and self._fit()

    def cmd_rotate_right(self):
        self._turn(90)

    def cmd_rotate_left(self):
        self._turn(-90)

    def cmd_page_delete(self):
        self.may_edit()
        k = set(self.picked())
        if len(k) == len(self.session.pages):
            raise core.OfficeError("A PDF needs at least one page.")
        at = self.current()
        self.session.change("Delete pages", [p for i, p in enumerate(self.session.pages) if i not in k])
        self.go(min(at, len(self.session.pages) - 1))
        self.psel = {self.session.pages[self.current()].id}

    def move_pages(self, k, to):
        """Put the pages numbered k in front of page number to."""
        self.may_edit()
        pages, k = self.session.pages, sorted(k)
        some = [pages[i] for i in k]
        rest = [p for i, p in enumerate(pages) if i not in k]
        at = to - sum(i < to for i in k)
        new = rest[:at] + some + rest[at:]
        if new != list(pages):
            self.session.change("Move pages", new)

    def cmd_page_up(self):
        k = self.picked()
        if k[0] > 0:
            self.move_pages(k, k[0] - 1)
            self.go(k[0] - 1)

    def cmd_page_down(self):
        k = self.picked()
        if k[-1] < len(self.session.pages) - 1:
            self.move_pages(k, k[-1] + 2)
            self.go(k[0] + 1)

    def _insert(self, other):
        at = self.picked()[-1] + 1
        n = self.session.insert_pdf(at, other)
        self.psel = {p.id for p in self.session.pages[at:at + n]}
        self.strip.set_no_show_all(False)
        self.strip.show_all()
        self._layout()
        self.go(at)

    def cmd_page_blank(self):
        self.may_edit()
        self._insert(P.PdfSession.blank(*self.session.shown_size(self.session.pages[self.current()])))

    def cmd_page_insert(self):
        """Pages from other PDFs, or pictures as pages."""
        self.may_edit()
        for path in self.win.choose_open("Add pages from files", [("PDF files and pictures", ["*.pdf", "*.png", "*.jpg", "*.jpeg", "*.webp", "*.tif",
                                                                                              "*.tiff", "*.bmp", "*.gif"])], multiple=True):
            o = self.win.read_pdf(path)
            if o:
                self._insert(o)

    def cmd_insert_scan(self):
        self.may_edit()
        from .scanui import scan_pages
        o = scan_pages(self.win, "Add pages")
        if o:
            self._insert(o)

    def cmd_page_extract(self):
        """The picked pages as a file of their own, in a new tab."""
        s, o = self.session, P.PdfSession()
        o.media.items = dict(s.media.items)
        o.pages, o.forms, o.main, o.locked = tuple(s.pages[i] for i in self.picked()), s.forms, s.main, set(s.locked)
        stem = os.path.splitext(s.title)[0]
        o.name, o.folder = stem + " pages", os.path.dirname(s.path) if s.path else s.folder
        o.recovered = True                                 # new and not saved
        self.win.add_session(o)

    def cmd_page_split(self):
        """Several files of a fixed number of pages."""
        n = len(self.session.pages)
        if n < 2:
            raise core.OfficeError("This file has only one page.")
        self.commit()
        r = form(self.win, "Split into files", [("n", "Pages in each file", "int", 1, (1, n - 1))], "Split\u2026")
        if not r:
            return
        d = Gtk.FileChooserDialog(title="Folder for the new files", transient_for=self.win, modal=True, action=Gtk.FileChooserAction.SELECT_FOLDER)
        css(d, "oe")
        d.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Save Here", Gtk.ResponseType.OK)
        d.set_current_folder(os.path.dirname(self.session.path) if self.session.path else str(core.documents_dir()))
        folder = d.get_filename() if d.run() == Gtk.ResponseType.OK else None
        d.destroy()
        if folder:
            self.win.status.set_text(f"Made {len(self.split(r['n'], folder))} files in {os.path.basename(folder)}")

    def split(self, each, folder):
        s, out = self.session, []
        stem = os.path.splitext(s.title)[0]
        n = math.ceil(len(s.pages) / each)
        for k in range(n):
            o = P.PdfSession()
            o.media, o.forms, o.main, o.password = s.media, s.forms, s.main, s.password
            o.pages = s.pages[k * each:(k + 1) * each]
            path = os.path.join(folder, f"{stem} {k + 1:0{len(str(n))}d}.pdf")
            j = 2
            while os.path.exists(path):                    # never over an existing file
                path = os.path.join(folder, f"{stem} {k + 1:0{len(str(n))}d} ({j}).pdf")
                j += 1
            core.atomic_write(path, P.build(o))
            out.append(path)
        return out

    def cmd_go_page(self):
        n = len(self.session.pages)
        r = form(self.win, "Go to page", [("n", f"Page (1 to {n})", "int", self.current() + 1, (1, n))], "Go")
        if r:
            self.go(r["n"] - 1)

    # -- commands: the whole file
    def cmd_recognize(self):
        """Read the words on scanned pages, so they can be selected, searched and copied."""
        self.may_edit()
        from .scanui import recognize
        s = self.session
        todo = [i for i, p in enumerate(s.pages) if not s.has_text(p)]
        if not todo:
            if ask(self.win, "This file already has words you can select", "Read the page on screen again anyway?", ["Cancel", "Read Again"], 0) != 1:
                return
            todo = [self.current()]
        got = recognize(self.win, s, todo)
        if got:
            s.change("Recognize text", [p.but(words=got[i]) if i in got else p for i, p in enumerate(s.pages)])
            n = sum(len(v) for v in got.values())
            self.win.status.set_text(f"Read {n} words on {len(got)} page{'' if len(got) == 1 else 's'}")

    def cmd_to_document(self):
        s = self.session
        if "copy" in s.locked:
            raise core.OfficeError("The owner of this file does not allow copying.")
        if not any(s.has_text(p) for p in s.pages):
            if ask(self.win, "These pages are pictures", "Read the words on them first?", ["Cancel", "Read Words"], 1) != 1:
                return
            self.cmd_recognize()
            if not any(s.has_text(p) for p in s.pages):
                return
        d = P.to_document(s)
        d.recovered = True
        self.win.add_session(d)

    def cmd_password(self):
        self.may_edit()
        s = self.session
        d = css(Gtk.Dialog(title="Password", transient_for=self.win, modal=True), "oe")
        d.add_button("Cancel", Gtk.ResponseType.CANCEL)
        css(d.add_button("Set password", Gtk.ResponseType.OK), "suggested-action")
        d.set_default_response(Gtk.ResponseType.OK)
        area = d.get_content_area()
        area.set_property("margin", 14)
        area.set_spacing(10)
        area.add(label("The next save locks this file with the password. Leave both empty to take a password off.\n"
                       "Nobody can open the file without it, and it cannot be recovered.", "dim", wrap=True))
        es = []
        for t in ("Password", "Once more"):
            e = Gtk.Entry(visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD, placeholder_text=t, activates_default=True, width_chars=34)
            es.append(e)
            area.add(e)
        d.show_all()
        ok = d.run() == Gtk.ResponseType.OK
        a, b = (e.get_text() for e in es)
        d.destroy()
        if not ok:
            return
        if a != b:
            raise core.OfficeError("The two passwords are not the same. Nothing was changed.")
        old = s.password
        if a != old:
            def put(v):
                return lambda: setattr(s, "password", v)
            put(a)()
            s.undo.push("Password", put(old), put(a))

    def confirm_save(self):
        """Blacked-out parts go for good, so ask once."""
        if any(m["t"] == "black" for p in self.session.pages for m in p.marks) and not getattr(self, "_black_ok", False):
            if ask(self.win, "Remove the blacked-out parts for good?", "The saved file will not contain what is under the black boxes. Those pages are "
                   "saved as pictures; their other words stay searchable. Undo still works here until you close the tab.",
                   ["Cancel", "Remove and Save"], 0) != 1:
                return False
            self._black_ok = True
        return True

    def cmd_thumbnails(self):
        on = not self.strip.get_visible()
        self.strip.set_no_show_all(not on)
        self.strip.show_all() if on else self.strip.hide()

    # -- zoom
    def cmd_zoom_in(self):
        self.set_zoom(self.zoom * 1.2)

    def cmd_zoom_out(self):
        self.set_zoom(self.zoom / 1.2)

    def cmd_zoom_reset(self):
        self.set_zoom(1.0)

    def cmd_zoom_fit(self):
        self.fit = "width" if self.fit == "page" else "page"
        self._fit()

    # -- find
    def _findbar(self):
        bar = self.find_bar = css(Gtk.Box(spacing=6), "chrome")
        bar.set_property("margin", 0)
        self.find_entry = Gtk.SearchEntry(width_chars=28, placeholder_text="Find in this file")
        self.count = label("", "dim")
        bar.pack_start(self.find_entry, False, False, 6)
        for b in (tool_button("up", "Previous match", lambda: self.next_match(-1)), tool_button("down", "Next match", lambda: self.next_match(1)),
                  self.count):
            bar.pack_start(b, False, False, 0)
        bar.pack_end(tool_button("close", "Close find", self.close_find), False, False, 4)
        self.find_entry.connect("search-changed", lambda *_: self._search())
        self.find_entry.connect("activate", lambda *_: self.next_match(1))
        self.find_entry.connect("key-press-event", lambda _, e: e.keyval == Gdk.KEY_Escape and (self.close_find() or True))
        bar.set_no_show_all(True)
        self.pack_start(bar, False, False, 0)

    def cmd_find(self):
        for w in self.find_bar.get_children():
            w.show_all()
        self.find_bar.show()
        t = self.selected_text()
        if t and "\n" not in t:
            self.find_entry.set_text(t)
        self.find_entry.grab_focus()
        self._search()

    def close_find(self):
        self.find_bar.hide()
        self.matches = []
        self.focus_canvas()
        self.area.queue_draw()

    def _search(self):
        q = self.find_entry.get_text()
        self.matches = self.session.find(q)
        here = self.current()
        self.match_i = next((n for n, m in enumerate(self.matches) if m[0] >= here), 0)
        self.count.set_text((f"{len(self.matches)} found" if self.matches or any(self.session.has_text(p) for p in self.session.pages[:8])
                             else "These pages are pictures: use Tools, Recognize Text first") if q else "")
        self._show_match()

    def _show_match(self):
        if self.matches:
            i, a, b = self.matches[self.match_i]
            q = self.session.words(self.session.pages[i]).quads(a, b)
            if q:
                self.reveal(i, (q[0][0], q[0][1], q[0][2] - q[0][0], q[0][3] - q[0][1]))
        self.area.queue_draw()

    def next_match(self, d):
        if self.matches:
            self.match_i = (self.match_i + d) % len(self.matches)
            self._show_match()

    # -- keys and menu
    def focus_canvas(self):
        if not self.box:
            self.area.grab_focus()

    def _key(self, w, e):
        k = Gdk.keyval_name(e.keyval)
        m = self.mark()
        if e.state & (CTRL | Gdk.ModifierType.MOD1_MASK):
            if k == "Home":
                self.go(0)
            elif k == "End":
                self.canvas.v.set_value(self.canvas.v.get_upper())
            else:
                return False
            return True
        if k == "Escape":
            if self.mode == "select" and not self.msel and not self.tsel:
                return False
            self.msel = self.tsel = None
            self.cmd_tool_select()
        elif k in ("Delete", "BackSpace") and m:
            self.cmd_delete()
        elif k in ("Left", "Right", "Up", "Down") and m and m["t"] not in P.LINES:
            n = 10 if e.state & SHIFT else 1
            i = self.mark_page()
            dx, dy = {"Left": (-n, 0), "Right": (n, 0), "Up": (0, -n), "Down": (0, n)}[k]
            t = P.inverse(P.turned(0, 0, self.session.pages[i].turn))
            self.put(i, P.moved(m, *t.transform_distance(dx, dy)), "Move", "nudge")
        elif k == "Return" and m and m["t"] == "text":
            self._open_text(self.mark_page(), m)
        elif k in ("Page_Down", "space", "Page_Up"):
            v = self.canvas.v
            v.set_value(v.get_value() + (1 if k != "Page_Up" else -1) * (self.canvas.view[1] - 60))
        elif k in ("Up", "Down", "Left", "Right"):
            a = self.canvas.h if k in ("Left", "Right") else self.canvas.v
            a.set_value(a.get_value() + (60 if k in ("Down", "Right") else -60))
        elif k in ("Home", "End"):
            self.go(0 if k == "Home" else len(self.session.pages) - 1)
        else:
            return False
        return True

    def _menu(self, e, i, on_mark):
        if on_mark:
            items = [("Copy", "copy"), ("Delete", "delete")]
        else:
            items = [("Copy", "copy"), ("Paste", "paste"), None]
            if self.tsel:
                items += [("Highlight", "mark-highlight"), ("Underline", "mark-underline"), ("Strike Out", "mark-strike"), None]
            items += [("Add Words", "insert-textbox"), ("Note", "mark-note"), ("Signature\u2026", "sign"), None,
                      ("Turn Page Right", "rotate-right"), ("Delete Page", "page-delete")]
        self.win.popup_items(items, e)

    def closed(self):
        self.commit()
        self.render.close()

    # -- the strip of pages
    def _strip_layout(self):
        y, self.rows = 10, []
        for p in self.session.pages:
            w, h = self.session.shown_size(p)
            tw, th = (TW, TW * h / w) if h / w < 1.6 else (TW * 1.6 * w / h, TW * 1.6)
            self.rows.append((y, tw, th))
            y += th + 14
        return y

    def _strip_seen(self):
        sy, vh = self.strip.sy, self.strip.view[1]
        return [i for i, (y, _, th) in enumerate(self.rows) if y + th > sy and y < sy + vh]

    def _strip_scale(self, i):
        return self.rows[i][1] / self.session.shown_size(self.session.pages[i])[0] * self.get_scale_factor()

    def _strip_wants(self):
        if not self.strip.get_visible():
            return []
        return [(self.session.pages[i], self._strip_scale(i)) for i in self._strip_seen()]

    def _paint_strip(self, cr, w, h):
        cr.set_source_rgb(.773, .788, .796)
        cr.paint()
        here = self.current()
        for i in self._strip_seen():
            p = self.session.pages[i]
            y, tw, th = self.rows[i]
            x, y = 30 + round((TW - tw) / 2), round(y - self.strip.sy)
            tw, th = round(tw), round(th)
            if p.id in self.psel or i == here:
                cr.set_source_rgba(*icons.ACCENT, 1 if p.id in self.psel else .45)
                cr.rectangle(x - 3, y - 3, tw + 6, th + 6)
                cr.fill()
            cr.save()
            cr.rectangle(x, y, tw, th)
            cr.clip()
            cr.set_source_rgb(1, 1, 1)
            cr.paint()
            pic, _ = self.render.get(p, self._strip_scale(i))
            sw, sh = self.session.shown_size(p)
            if pic:
                cr.save()
                cr.translate(x, y)
                cr.scale(tw / pic.get_width(), th / pic.get_height())
                cr.set_source_surface(pic)
                cr.paint()
                cr.restore()
            cr.translate(x, y)
            cr.scale(tw / sw, th / sh)
            cr.transform(P.turned(*self.session.size(p), p.turn))
            for m in p.marks:
                P.draw_mark(cr, m, self.session.media)
            cr.restore()
            cr.set_source_rgb(.6, .66, .72)
            cr.set_line_width(1)
            cr.rectangle(x + .5, y + .5, tw - 1, th - 1)
            cr.stroke()
            l = simple_layout(str(i + 1), 10, bold=i == here)
            cr.set_source_rgb(.15, .2, .25)
            cr.move_to(24 - size_of(l)[0], y)
            PangoCairo.show_layout(cr, l)
        d = self.strip_drag
        if d and d[2] is not None:
            y = (self.rows[d[2]][0] - 7 if d[2] < len(self.rows) else self.strip.size[1] - 7) - self.strip.sy
            cr.set_source_rgb(.93, .35, .1)
            cr.rectangle(26, y - 1.5, TW + 8, 3)
            cr.fill()

    def _strip_at(self, y):
        y += self.strip.sy
        return next((i for i, (t, _, th) in enumerate(self.rows) if y < t + th + 7), len(self.rows) - 1)

    def _strip_press(self, w, e):
        self.commit()
        w.grab_focus()
        i = self._strip_at(e.y)
        pid = self.session.pages[i].id
        if e.button == 3:
            if pid not in self.psel:
                self.psel = {pid}
            w.queue_draw()
            self.win.popup_items(PAGE_ITEMS, e)
            return True
        late = False
        if e.state & CTRL:
            self.psel ^= {pid}
        elif e.state & SHIFT and self.psel:
            a = next((k for k, p in enumerate(self.session.pages) if p.id in self.psel), i)
            self.psel = {p.id for p in self.session.pages[min(a, i):max(a, i) + 1]}
        elif pid in self.psel and len(self.psel) > 1:
            late = True                                    # keep the group while it may be dragged
        else:
            self.psel = {pid}
        if not e.state & (CTRL | SHIFT):
            self.go(i)
        self.strip_drag = [i, e.y, None, late]
        w.queue_draw()
        return True

    def _strip_motion(self, w, e):
        d = self.strip_drag
        if d and e.state & Gdk.ModifierType.BUTTON1_MASK and (d[2] is not None or abs(e.y - d[1]) > 8):
            y = e.y + self.strip.sy
            d[2] = next((i for i, (t, _, th) in enumerate(self.rows) if y < t + th / 2), len(self.rows))
            if e.y < 20 or e.y > self.strip.view[1] - 20:
                self.strip.v.set_value(self.strip.sy + (-20 if e.y < 20 else 20))
            w.queue_draw()
        return True

    def _strip_release(self, w, e):
        d, self.strip_drag = self.strip_drag, None
        if d and d[2] is not None:
            try:
                self.move_pages([i for i, p in enumerate(self.session.pages) if p.id in self.psel] or [d[0]], d[2])
            except core.OfficeError as x:
                message(self.win, "That did not work", str(x), Gtk.MessageType.WARNING)
        elif d and d[3]:
            self.psel = {self.session.pages[d[0]].id}
        w.queue_draw()
        return True

    def _strip_key(self, w, e):
        k = Gdk.keyval_name(e.keyval)
        n = {"Up": -1, "Down": 1, "Page_Up": -5, "Page_Down": 5, "Home": -10 ** 6, "End": 10 ** 6}.get(k)
        if n:
            i = max(0, min(len(self.session.pages) - 1, self.current() + n))
            self.go(i)
            self.psel = {self.session.pages[i].id}
            y, _, th = self.rows[i]
            self.strip.reveal(0, y, 10, th)
        elif k in ("Delete", "BackSpace"):
            self.win.run_command("page-delete")
        else:
            return False
        w.grab_focus()
        return True


PAGE_ITEMS = [("Turn Right", "rotate-right"), ("Turn Left", "rotate-left"), None, ("Move Up", "page-up"), ("Move Down", "page-down"), None,
              ("Blank Page After", "page-blank"), ("Pages From Files\u2026", "page-insert"), ("Scan Pages\u2026", "insert-scan"), None,
              ("Save as Separate File", "page-extract"), ("Delete", "page-delete")]


def _dist(x, y, a, b):
    """Distance from a point to a line segment."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0, min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy))) if dx or dy else 0
    return math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)


class _Box:
    """A text entry laid over the page."""
    mark = None

    def __init__(self, view, page, widget):
        self.view, self.page, self.w, self.over = view, page, widget, False
        self.prov = Gtk.CssProvider()
        for w in (widget,) + tuple(getattr(self, "inner", ())):
            w.get_style_context().add_provider(self.prov, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        widget.set_halign(Gtk.Align.START)
        widget.set_valign(Gtk.Align.START)
        view.canvas.overlay.add_overlay(widget)
        widget.show_all()

    def place(self):
        x, y, w, h = self.area()
        self.w.set_margin_start(max(0, round(x)))
        self.w.set_margin_top(max(0, round(y)))
        self.w.set_size_request(max(4, math.ceil(w)), max(4, math.ceil(h)))

    def close(self):
        self.over = True
        self.w.destroy()
        self.view.area.grab_focus()


class TextBox(_Box):
    """Typing a text mark, at its place and in its own type."""

    def __init__(self, view, page, mark, new=False, was=None):
        self.new, self.was, self.first = new, was, mark
        self.mark = mark
        self.tv = Gtk.TextView(accepts_tab=False)
        self.tv.get_accessible().set_name("Words on the page")
        self.tv.get_buffer().set_text(mark["text"])
        super().__init__(view, page, self.tv)
        self.tv.connect("key-press-event", self._key)
        self.tv.get_buffer().connect("changed", lambda *_: self._typed())
        self.set_mark(mark)
        self.tv.grab_focus()
        b = self.tv.get_buffer()
        b.select_range(*b.get_bounds()) if was else b.place_cursor(b.get_end_iter())
        view._context()

    def text(self):
        b = self.tv.get_buffer()
        return b.get_text(*b.get_bounds(), False)

    def set_mark(self, m):
        self.mark = self.view.sized({**m, "text": self.text() or " "})
        z = self.view.zoom
        self.prov.load_from_data(("textview, textview text { background: rgba(255,255,255,.88); color: %s; font-family: \"%s\"; font-size: %.2fpx; font-weight: %s; "
                                  "font-style: %s; caret-color: #1a5fb4; } textview { box-shadow: 0 0 0 1px #2f7f72; }" % (
                                      m["color"], m["font"].replace('"', ""), m["size"] * z, 700 if m.get("b") else 400,
                                      "italic" if m.get("i") else "normal")).encode())
        self.tv.set_wrap_mode(Gtk.WrapMode.NONE if m.get("auto") else Gtk.WrapMode.WORD_CHAR)
        self.place()

    def _typed(self):
        self.mark = self.view.sized({**self.mark, "text": self.text() or " "})
        self.place()

    def area(self):
        v, m = self.view, self.mark
        x, y, w, h = P.map_box(v.matrix(self.page), *P.mark_box(m))
        if (m.get("r", 0) - v.session.pages[self.page].turn) % 180:       # typed upright even when it stands on its side
            w, h = h, w
        return x, y, w * 1.03 + 12, h

    def _key(self, _, e):
        if e.keyval == Gdk.KEY_Escape:
            self.view.commit()
            return True
        if e.state & CTRL and Gdk.keyval_name(e.keyval) in ("b", "i", "s", "z") and Gdk.keyval_name(e.keyval) != "z":
            self.view.win.run_command({"b": "bold", "i": "italic", "s": "save"}[Gdk.keyval_name(e.keyval)])
            return True
        return False

    def finish(self):
        t = self.text()
        m = self.view.sized({**self.mark, "text": t or " "})
        m["text"] = t
        self.close()
        v = self.view
        if self.new and (not t.strip() and not self.was or self.was is not None and t == self.was
                         and all(m.get(k) == self.first.get(k) for k in ("font", "size", "b", "i", "color"))):
            return
        if not self.new and m == self.first:
            return
        if not t.strip() and not m.get("hide"):            # emptied: gone
            p = v.session.pages[self.page]
            v.session.set_page(self.page, p.but(marks=tuple(q for q in p.marks if q["id"] != m["id"])), "Delete")
            return
        v.put(self.page, m, "Edit words" if m.get("hide") else "Words")
        if v.mode == "text":
            v.mode = "select"
        v.msel = (v.session.pages[self.page].id, m["id"]) if t.strip() and v.mode == "select" else None


class FieldBox(_Box):
    """Typing the answer to a form field."""

    def __init__(self, view, page, box, f):
        self.box, self.f = box, f
        Poppler, _ = P.libs()
        self.many = f.text_get_text_type() == Poppler.FormTextType.MULTILINE
        t = f.text_get_text() or ""
        if self.many:
            w = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
            w.get_buffer().set_text(t)
        else:
            w = Gtk.Entry(text=t, has_frame=False, visibility=not f.text_is_password())
            n = f.text_get_max_len()
            if n:
                w.set_max_length(n)
        w.get_accessible().set_name(f.get_alternate_ui_name() or f.get_partial_name() or "Answer")
        self.was = t
        super().__init__(view, page, w)
        size = f.get_font_size() or min(12, box[3] * .62)
        self.prov.load_from_data(("entry, textview, textview text { background: #f4fbf9; background-image: none; border: none; border-radius: 0; box-shadow: none; "
                                  "min-height: 0; padding: 0 2px; color: #15191e; font-family: \"Liberation Sans\"; font-weight: 400; font-size: %.2fpx; } "
                                  "entry, textview { box-shadow: 0 0 0 1.5px #2f7f72; }" % (size * view.zoom)).encode())
        w.connect("key-press-event", self._key)
        self.place()
        w.grab_focus()

    def area(self):
        return P.map_box(self.view.matrix(self.page), *self.box)

    def _key(self, _, e):
        k = Gdk.keyval_name(e.keyval)
        if k in ("Tab", "ISO_Left_Tab"):
            self.view.next_field(self.page, self.f, k != "Tab")
        elif k == "Escape" or (k in ("Return", "KP_Enter") and not self.many):
            self.view.commit()
        else:
            return False
        return True

    def finish(self):
        if self.many:
            b = self.w.get_buffer()
            t = b.get_text(*b.get_bounds(), False)
        else:
            t = self.w.get_text()
        self.close()
        if t != self.was:
            self.view.answer(self.view.session.pages[self.page].src, self.f, t)
