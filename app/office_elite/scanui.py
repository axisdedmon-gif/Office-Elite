"""The scan window: paper from a scanner or photos of it, straightened and cleaned, into PDF pages."""
import io
import os
import threading

import cairo
from gi.repository import Gdk, GLib, Gtk

from . import core, icons, scan as S, theme
from .widgets import Canvas, css, label, message, text_button, tool_button


class Sheet:
    """One page being prepared."""

    def __init__(self, data, dpi=None):
        self.raw = S.to_array(data)
        self.dpi = dpi                                     # known for scans, not for photos
        self.photo = dpi is None
        self.corners = S.find_corners(self.raw) if self.photo else [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
        self.lean = 0.0 if self.photo else S.tilt(self.raw)
        self.look, self.turned = "paper" if self.photo else "photo", 0
        self._view = self._thumb = None

    def turn(self, d):
        self.raw = S.turn(self.raw, d)
        k = (d // 90) % 4
        for _ in range(k):
            c = [(1 - y, x) for x, y in self.corners]
            self.corners = c[-1:] + c[:-1]
        self._view = self._thumb = None

    def flat(self):
        a = S.straighten(self.raw, self.corners)
        return S.level(a, self.lean) if self.lean else a

    def result(self):
        return S.clean(self.flat(), self.look)

    def size(self, a):
        """The page's size in points."""
        h, w = a.shape[:2]
        if self.dpi:
            return w / self.dpi * 72, h / self.dpi * 72
        r = w / h
        for pw, ph in (S.PAPERS["Letter"], S.PAPERS["A4"], S.PAPERS["Legal"]):
            for x, y in ((pw, ph), (ph, pw)):
                if abs(r / (x / y) - 1) < .035:
                    return x, y
        return (612, 612 / r) if r <= 1 else (792 * min(1, r), 792 * min(1, r) / r)


def surf(a, limit=1100):
    """A picture as a cairo surface, reduced for the screen."""
    import numpy as np
    k = max(1, max(a.shape[:2]) // limit)
    if k > 1:
        h, w = a.shape[0] // k * k, a.shape[1] // k * k
        a = a[:h, :w].reshape(h // k, k, w // k, k, 3).mean((1, 3)).astype(np.uint8)
    h, w = a.shape[:2]
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    buf = np.ndarray((h, w, 4), np.uint8, s.get_data(), strides=(s.get_stride(), 4, 1))
    buf[..., :3] = a[..., ::-1]
    buf[..., 3] = 255
    s.mark_dirty()
    return s


class ScanDialog:
    def __init__(self, win, ok="Make PDF", words=True):
        self.win, self.sheets, self.at, self.job, self.grip = win, [], 0, None, None
        d = self.d = css(Gtk.Dialog(title="Scan", transient_for=win, modal=True), "oe")
        d.set_default_size(980, 760)
        d.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.ok = css(d.add_button(ok, Gtk.ResponseType.OK), "suggested-action")
        area = d.get_content_area()
        area.set_property("margin", 12)
        area.set_spacing(8)
        top = Gtk.Box(spacing=8)
        self.dev = theme.round_menu(Gtk.ComboBoxText())
        self.dev.set_tooltip_text("Scanner")
        self.dev.connect("changed", lambda *_: self._sources())
        self.src = theme.round_menu(Gtk.ComboBoxText())
        self.src.set_tooltip_text("Where the paper lies")
        self.src.set_no_show_all(True)
        self.paper = self._combo("Paper size", [(k, k) for k in S.PAPERS] + [("all", "Whole glass")], win.app.prefs.get("scan-paper", "Letter"))
        self.dpi = self._combo("Detail", [("150", "150 dpi"), ("200", "200 dpi"), ("300", "300 dpi"), ("600", "600 dpi")], win.app.prefs.get("scan-dpi", "300"))
        self.color = self._combo("Color", [("color", "Color"), ("gray", "Gray")], win.app.prefs.get("scan-color", "color"))
        self.go = css(text_button("Scan", self._scan), "suggested-action")
        for w in (self.dev, self.src, self.paper, self.dpi, self.color, self.go):
            top.pack_start(w, False, False, 0)
        top.pack_end(text_button("Add Photos\u2026", self._photos), False, False, 0)
        area.add(top)
        body = Gtk.Box(spacing=8)
        area.pack_start(body, True, True, 0)
        self.strip = css(Canvas(self._paint_strip), "panel")
        self.strip.set_size_request(140, -1)
        self.strip.set_hexpand(False)
        self.strip.hbar.set_no_show_all(True)
        self.strip.area.connect("button-press-event", self._pick)
        body.pack_start(self.strip, False, False, 0)
        self.view = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self.view.set_size_request(420, 380)
        self.view.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.BUTTON1_MOTION_MASK)
        self.view.connect("draw", self._draw)
        self.view.connect("button-press-event", self._down)
        self.view.connect("motion-notify-event", self._move)
        self.view.connect("button-release-event", self._up)
        body.pack_start(self.view, True, True, 0)
        low = Gtk.Box(spacing=8)
        self.look = self._combo("Look", S.LOOKS, "paper")
        self.look.connect("changed", lambda *_: self._set_look())
        self.crop = Gtk.CheckButton(label="Show the corners")
        self.crop.connect("toggled", lambda *_: self._show())
        self.tools = [self.look, self.crop, tool_button("rotate-left", "Turn left", lambda: self._turn(270)),
                      tool_button("rotate-right", "Turn right", lambda: self._turn(90)), tool_button("up", "Earlier", lambda: self._shift(-1)),
                      tool_button("down", "Later", lambda: self._shift(1)), tool_button("delete", "Remove this page", self._remove)]
        for w in self.tools:
            low.pack_start(w, False, False, 0)
        self.words = Gtk.CheckButton(label="Read the words, so they can be searched and copied", active=True)
        if words:
            low.pack_end(self.words, False, False, 0)
        area.add(low)
        self.say = label("", "dim", wrap=True)
        area.add(self.say)
        d.connect("destroy", lambda *_: self._stop())
        d.show_all()
        self._show()
        self.found = []
        self._look()

    def _combo(self, tip, items, now):
        c = theme.round_menu(Gtk.ComboBoxText())
        for k, t in items:
            c.append(k, t)
        c.set_active_id(now) or c.set_active(0)
        c.set_tooltip_text(tip)
        c.get_accessible().set_name(tip)
        return c

    # -- scanners
    def _look(self):
        """Ask for scanners in the background; it can take several seconds."""
        self.dev.remove_all()
        self.dev.append("", "Looking for scanners\u2026")
        self.dev.set_active(0)
        self.dev.set_sensitive(False)
        self.go.set_sensitive(False)
        box = {}

        def work():
            try:
                box["got"] = S.scanners()
                for s in box["got"]:
                    s.options()
            except core.OfficeError as e:
                box["bad"] = str(e)
            GLib.idle_add(done)

        def done():
            if not self.d:
                return False
            self.found = box.get("got", [])
            self.dev.remove_all()
            for i, s in enumerate(self.found):
                self.dev.append(str(i), s.title)
            for w in (self.paper, self.dpi, self.color, self.dev):
                w.set_visible(bool(self.found))
            if self.found:
                self.dev.set_active(0)
                self.dev.set_sensitive(True)
                self.go.set_label("Scan")
            else:
                self.go.set_label("Look for a Scanner")
                self.say.set_text(box.get("bad") or "No scanner was found. Turn it on or plug it in and look again, or add photos of the pages.")
            self.go.set_sensitive(True)
            return False
        threading.Thread(target=work, daemon=True).start()

    def _sources(self):
        i = self.dev.get_active_id()
        self.src.remove_all()
        v = self.found[int(i)].sources if i and self.found else []
        for s in v:
            self.src.append(s, s)
        self.src.set_visible(len(v) > 1)
        if v:
            self.src.set_active(0)

    def _scan(self):
        if not self.found:
            return self._look()
        if self.job:
            return self._stop(True)
        p = self.win.app.prefs
        for k, w in (("scan-paper", self.paper), ("scan-dpi", self.dpi), ("scan-color", self.color)):
            p.set(k, w.get_active_id())
        try:
            self.job = S.Scan(self.found[int(self.dev.get_active_id())], int(self.dpi.get_active_id()), self.color.get_active_id() == "color",
                              self.paper.get_active_id(), self.src.get_active_id())
        except (core.OfficeError, OSError) as e:
            return message(self.d, "The scan did not start", str(e))
        self.go.set_label("Stop")
        self.say.set_text("Scanning\u2026")
        GLib.timeout_add(200, self._poll)

    def _poll(self):
        j = self.job
        if not j or not self.d:
            return False
        pages, going = j.poll()
        for data in pages:
            self._add(Sheet(data, j.dpi))
        if going:
            return True
        self._stop(True)
        self.say.set_text(j.problem or "Done. Put in the next page and press Scan, or make the PDF.")
        return False

    def _stop(self, still=False):
        j, self.job = self.job, None
        if j:
            j.close()
        if still:
            self.go.set_label("Scan")
            self.say.set_text("")

    # -- photos
    def _photos(self):
        for path in self.win.choose_open("Photos of the pages", [("Pictures", ["*.png", "*.jpg", "*.jpeg", "*.webp", "*.tif", "*.tiff", "*.bmp"])], multiple=True):
            self.add_file(path)

    def add_file(self, path):
        try:
            with open(path, "rb") as f:
                self._add(Sheet(f.read()))
        except (OSError, core.OfficeError) as e:
            message(self.d, f"\u201c{os.path.basename(path)}\u201d could not be opened", str(e))

    def _add(self, sheet):
        self.sheets.append(sheet)
        self.at = len(self.sheets) - 1
        self._show()

    # -- the pages
    @property
    def sheet(self):
        return self.sheets[self.at] if self.sheets else None

    def _show(self):
        s = self.sheet
        for w in self.tools:
            w.set_sensitive(bool(s))
        self.ok.set_sensitive(bool(s))
        if s:
            self.look.set_active_id(s.look)
        self.strip.set_size(110, 10 + len(self.sheets) * 150)
        self.strip.area.queue_draw()
        self.view.queue_draw()

    def _changed(self):
        self.sheet._view = self.sheet._thumb = None
        self._show()

    def _set_look(self):
        if self.sheet and self.sheet.look != self.look.get_active_id():
            self.sheet.look = self.look.get_active_id()
            self._changed()

    def _turn(self, d):
        self.sheet.turn(d)
        self._show()

    def _shift(self, d):
        j = self.at + d
        if 0 <= j < len(self.sheets):
            self.sheets[self.at], self.sheets[j] = self.sheets[j], self.sheets[self.at]
            self.at = j
            self._show()

    def _remove(self):
        del self.sheets[self.at]
        self.at = max(0, min(self.at, len(self.sheets) - 1))
        self._show()

    def _place(self, pic):
        """(x, y, scale) of the picture in the view."""
        w, h = self.view.get_allocated_width(), self.view.get_allocated_height()
        k = min((w - 40) / pic.get_width(), (h - 40) / pic.get_height())
        return (w - pic.get_width() * k) / 2, (h - pic.get_height() * k) / 2, k

    def _picture(self):
        s = self.sheet
        raw = self.crop.get_active()
        if s._view is None or s._view[0] != raw:
            s._view = raw, surf(s.raw if raw else s.result())
        return s._view[1]

    def _draw(self, w, cr):
        cr.set_source_rgb(.702, .725, .737)
        cr.paint()
        s = self.sheet
        if not s:
            cr.set_source_rgb(*theme.rgb(theme.INK))
            cr.select_font_face("Inter")
            cr.set_font_size(14)
            for i, t in enumerate(("Scan a page, or add photos of paper from your phone.", "The edges are found, and the page is straightened and cleaned.")):
                e = cr.text_extents(t)
                cr.move_to((w.get_allocated_width() - e.width) / 2, w.get_allocated_height() / 2 + i * 24)
                cr.show_text(t)
            return
        pic = self._picture()
        x, y, k = self._place(pic)
        cr.save()
        cr.translate(x, y)
        cr.scale(k, k)
        cr.set_source_surface(pic)
        cr.paint()
        cr.restore()
        if self.crop.get_active():
            pts = [(x + a * pic.get_width() * k, y + b * pic.get_height() * k) for a, b in s.corners]
            cr.set_source_rgba(.1, .15, .2, .45)
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(x, y, pic.get_width() * k, pic.get_height() * k)
            cr.move_to(*pts[0])
            for p in pts[1:]:
                cr.line_to(*p)
            cr.close_path()
            cr.fill()
            cr.move_to(*pts[0])
            for p in pts[1:]:
                cr.line_to(*p)
            cr.close_path()
            cr.set_source_rgb(.35, .85, .72)
            cr.set_line_width(2)
            cr.stroke()
            for p in pts:
                cr.arc(*p, 8, 0, 7)
                cr.set_source_rgb(.94, .98, .97)
                cr.fill_preserve()
                cr.set_source_rgb(*icons.ACCENT)
                cr.stroke()

    def _down(self, w, e):
        if self.sheet and self.crop.get_active():
            pic = self._picture()
            x, y, k = self._place(pic)
            pts = [(x + a * pic.get_width() * k, y + b * pic.get_height() * k) for a, b in self.sheet.corners]
            n = min(range(4), key=lambda i: (pts[i][0] - e.x) ** 2 + (pts[i][1] - e.y) ** 2)
            if (pts[n][0] - e.x) ** 2 + (pts[n][1] - e.y) ** 2 < 900:
                self.grip = n
        return True

    def _move(self, w, e):
        if self.grip is not None:
            pic = self._picture()
            x, y, k = self._place(pic)
            self.sheet.corners[self.grip] = (max(0.0, min(1.0, (e.x - x) / (pic.get_width() * k))), max(0.0, min(1.0, (e.y - y) / (pic.get_height() * k))))
            self.view.queue_draw()
        return True

    def _up(self, w, e):
        if self.grip is not None:
            self.grip = None
            self.sheet._thumb = None
            self.strip.area.queue_draw()
        return True

    def _paint_strip(self, cr, w, h):
        cr.set_source_rgb(.773, .788, .796)
        cr.paint()
        for i, s in enumerate(self.sheets):
            y = 8 + i * 150 - self.strip.sy
            if y > h or y < -150:
                continue
            if s._thumb is None:
                s._thumb = surf(s.result(), 260)
            t = s._thumb
            k = min(96 / t.get_width(), 132 / t.get_height())
            tw, th = t.get_width() * k, t.get_height() * k
            x = 12 + (96 - tw) / 2
            if i == self.at:
                cr.set_source_rgb(*icons.ACCENT)
                cr.rectangle(x - 3, y - 3, tw + 6, th + 6)
                cr.fill()
            cr.save()
            cr.translate(x, y)
            cr.scale(k, k)
            cr.set_source_surface(t)
            cr.paint()
            cr.restore()

    def _pick(self, w, e):
        i = int((e.y + self.strip.sy - 4) // 150)
        if 0 <= i < len(self.sheets):
            self.at = i
            self._show()
        return True

    # -- result
    def pages(self):
        """[(picture bytes, width, height in points)]"""
        out = []
        for s in self.sheets:
            a = s.result()
            out.append((S.encode(a, s.look), *s.size(a)))
        return out

    def run(self):
        r = self.d.run()
        got = self.pages() if r == Gtk.ResponseType.OK and self.sheets else None
        words = self.words.get_active()
        d, self.d = self.d, None
        self._stop()
        d.destroy()
        return got, words


def session_of(pages):
    from .pdfdoc import Page, PdfSession, pdf_of_pictures
    s = PdfSession()
    s.main = s.add_blob(pdf_of_pictures(pages))
    s.pages = tuple(Page(s.main, i) for i in range(len(pages)))
    return s


def scan_pages(win, ok="Make PDF"):
    """Run the scan window. A PDF session with the pages, or None."""
    from .pdfdoc import libs
    libs()
    pages, words = ScanDialog(win, ok).run()
    if not pages:
        return None
    s = session_of(pages)
    if words:
        got = recognize(win, s, range(len(s.pages)))
        s.pages = tuple(p.but(words=got.get(i)) for i, p in enumerate(s.pages))
    return s


def scan_picture(win):
    """Run the scan window for a picture in another kind of file. Picture bytes, or None."""
    pages, _ = ScanDialog(win, "Insert", False).run()
    return [p[0] for p in pages] if pages else []


def recognize(win, session, which):
    """Read the words on some pages, with a progress window. {page number: words}; what was read before Stop is kept."""
    which = list(which)
    d = css(Gtk.Dialog(title="Reading the words", transient_for=win, modal=True), "oe")
    d.set_default_size(380, -1)
    d.add_button("Stop", Gtk.ResponseType.CANCEL)
    area = d.get_content_area()
    area.set_property("margin", 16)
    area.set_spacing(10)
    say = label("")
    bar = Gtk.ProgressBar()
    area.add(say)
    area.add(bar)
    d.show_all()
    got, state = {}, {"n": 0, "stop": False, "bad": None}

    def step():
        """Draw the next page here, read it on a thread."""
        n = state["n"]
        if state["stop"] or n >= len(which):
            d.response(Gtk.ResponseType.OK)
            return False
        i = which[n]
        say.set_text(f"Page {n + 1} of {len(which)}")
        bar.set_fraction(n / len(which))
        page = session.pages[i]
        s = session.picture(page, 300, marks=False)
        buf = io.BytesIO()
        s.write_to_png(buf)

        def work():
            try:
                w = S.words_on(session, page, buf.getvalue())
            except core.OfficeError as e:
                w, state["bad"] = None, str(e)
            GLib.idle_add(done, i, w)
        threading.Thread(target=work, daemon=True).start()
        return False

    def done(i, w):
        if state["stop"]:
            return False
        if w is None:
            d.response(Gtk.ResponseType.OK)
            return False
        got[i] = w
        state["n"] += 1
        GLib.idle_add(step)
        return False
    GLib.idle_add(step)
    d.run()
    state["stop"] = True
    d.destroy()
    if state["bad"]:
        message(win, "The words could not be read", state["bad"])
    return got
