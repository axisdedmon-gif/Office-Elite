"""Signatures: draw one, type one, or take it from a photo. They are kept on this PC only, readable by you alone."""
import io
import os

import cairo
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from . import core
from .widgets import css, message, section, text_button, tool_button

INKS = [("#15191e", "Black"), ("#173a8a", "Blue")]
SCRIPTS = ["Dancing Script", "Great Vibes", "Allura", "Pacifico", "Caveat", "Segoe Script", "Z003", "URW Chancery L", "TeX Gyre Chorus"]


def folder():
    return core.config_dir() / "signatures"


def saved():
    try:
        return sorted(folder().glob("*.png"), key=lambda p: -p.stat().st_mtime)
    except OSError:
        return []


def keep(data):
    d = folder()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    p = d / (core.new_id() + ".png")
    core.atomic_write(p, data)
    os.chmod(p, 0o600)
    return p


def trimmed(s):
    """PNG of the inked part of a picture."""
    import numpy as np
    s.flush()
    a = np.ndarray((s.get_height(), s.get_width(), 4), np.uint8, s.get_data(), strides=(s.get_stride(), 4, 1))[..., 3]
    ys, xs = np.nonzero(a > 8)
    if not len(ys):
        return None
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(x1 - x0) + 8, int(y1 - y0) + 8)
    cr = cairo.Context(out)
    cr.set_source_surface(s, 4 - int(x0), 4 - int(y0))
    cr.paint()
    b = io.BytesIO()
    out.write_to_png(b)
    return b.getvalue()


def from_strokes(strokes, color, w, h, k=4):
    from .pdfdoc import _path, rgb
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(w * k), int(h * k))
    cr = cairo.Context(s)
    cr.scale(k, k)
    cr.set_source_rgb(*rgb(color))
    cr.set_line_width(2.6)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for p in strokes:
        _path(cr, p, True)
        cr.stroke()
    return trimmed(s)


def from_name(name, color):
    from .pdfdoc import rgb, text_layout, text_size
    from .textlayout import families
    from gi.repository import PangoCairo
    f = next((f for f in SCRIPTS if f in families()), None)
    m = {"text": name, "font": f or "Liberation Serif", "size": 120, "i": not f, "auto": True}
    w, h = text_size(m)
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(w) + 120, int(h) + 80)
    cr = cairo.Context(s)
    cr.set_source_rgb(*rgb(color))
    cr.move_to(60, 40)
    PangoCairo.show_layout(cr, text_layout(cr, m))
    return trimmed(s)


def from_photo(data, color):
    """Ink on paper becomes ink on nothing."""
    import numpy as np
    from . import scan
    from .pdfdoc import rgb
    a = scan.to_array(data, 1800)
    g = a.astype(np.float32).min(2)
    paper = scan._box(np.maximum(g, scan._box(g, 30)), 30)
    ink = np.clip((paper - g - 28) / 70, 0, 1)
    if ink.mean() > .4:
        return None
    r, gr, b = rgb(color)
    al = (ink * 255).astype(np.uint8)
    h, w = al.shape
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    st = s.get_stride()
    buf = np.ndarray((h, w, 4), np.uint8, s.get_data(), strides=(st, 4, 1))
    for i, v in enumerate((b, gr, r)):
        buf[..., i] = (al * v).astype(np.uint8)
    buf[..., 3] = al
    s.mark_dirty()
    return trimmed(s)


class SignDialog:
    W, H = 520, 190

    def __init__(self, parent):
        self.parent, self.result, self.strokes, self.color = parent, None, [], INKS[0][0]
        d = self.d = css(Gtk.Dialog(title="Signature", transient_for=parent, modal=True), "oe")
        d.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.ok = css(d.add_button("Use this", Gtk.ResponseType.OK), "suggested-action")
        area = d.get_content_area()
        area.set_property("margin", 14)
        area.set_spacing(10)
        self.old = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        area.add(self.old)
        area.add(section("New signature"))
        self.pad = Gtk.DrawingArea()
        self.pad.set_size_request(self.W, self.H)
        self.pad.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.BUTTON1_MOTION_MASK)
        self.pad.connect("draw", self._draw)
        self.pad.connect("button-press-event", lambda _, e: self._down(e))
        self.pad.connect("motion-notify-event", lambda _, e: self._move(e))
        self.pad.get_accessible().set_name("Draw your signature here")
        area.add(self.pad)
        row = Gtk.Box(spacing=8)
        self.name = Gtk.Entry(placeholder_text="Or type your name", width_chars=24)
        self.name.connect("changed", lambda *_: self._typed())
        row.pack_start(self.name, True, True, 0)
        row.add(text_button("From a photo\u2026", self._photo))
        row.add(text_button("Clear", self._clear))
        for c, n in INKS:
            b = Gtk.Button()
            css(b, "tool")
            a = Gtk.DrawingArea()
            a.set_size_request(18, 18)
            a.connect("draw", self._swatch, c)
            b.add(a)
            b.set_tooltip_text(n + " ink")
            b.get_accessible().set_name(n + " ink")
            b.connect("clicked", lambda _, c=c: self._ink(c))
            row.add(b)
        area.add(row)
        self.save = Gtk.CheckButton(label="Keep it on this PC for next time", active=True)
        area.add(self.save)
        self.pic = None
        self._list()
        d.show_all()
        self._state()

    def _list(self):
        for c in self.old.get_children():
            c.destroy()
        got = saved()[:4]
        if not got:
            return
        self.old.add(section("Your signatures"))
        row = Gtk.Box(spacing=8)
        for p in got:
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(p), 110, 46, True)
            except GLib.Error:
                continue
            v = Gtk.Box(spacing=2)
            b = css(Gtk.Button(), "look")
            img = Gtk.Image.new_from_pixbuf(pb)
            img.set_size_request(112, 50)
            b.add(img)
            b.get_accessible().set_name("Use this signature")
            b.set_tooltip_text("Use this signature")
            b.connect("clicked", lambda _, p=p: self._use(p))
            v.add(b)
            x = tool_button("close", "Forget this signature", lambda p=p: self._forget(p))
            x.set_valign(Gtk.Align.START)
            v.add(x)
            row.add(v)
        self.old.add(row)
        self.old.show_all()

    def _use(self, p):
        self.result = p.read_bytes()
        os.utime(p)
        self.d.response(Gtk.ResponseType.APPLY)

    def _forget(self, p):
        try:
            p.unlink()
        except OSError:
            pass
        self._list()

    def _swatch(self, w, cr, c):
        from .pdfdoc import rgb
        cr.arc(9, 9, 7, 0, 7)
        cr.set_source_rgb(*rgb(c))
        cr.fill()
        if c == self.color:
            cr.arc(9, 9, 8.4, 0, 7)
            cr.set_source_rgb(.18, .5, .44)
            cr.set_line_width(1.2)
            cr.stroke()

    def _ink(self, c):
        self.color = c
        if self.name.get_text().strip():
            self._typed()
        self.d.queue_draw()

    def _state(self):
        self.ok.set_sensitive(bool(self.strokes or self.pic))
        self.pad.queue_draw()

    def _down(self, e):
        if self.pic:
            self._clear()
        self.strokes.append([(e.x, e.y)])
        self._state()
        return True

    def _move(self, e):
        if self.strokes:
            self.strokes[-1].append((e.x, e.y))
            self.pad.queue_draw()
        return True

    def _clear(self):
        self.strokes, self.pic = [], None
        self.name.set_text("")
        self._state()

    def _typed(self):
        t = self.name.get_text().strip()
        if t:
            self.strokes, self.pic = [], from_name(t, self.color)
        elif self.pic:
            self.pic = None
        self._state()

    def _photo(self):
        p = self.parent.choose_open("Photo of your signature", [("Pictures", ["*.png", "*.jpg", "*.jpeg", "*.webp"])])
        if not p:
            return
        try:
            with open(p, "rb") as f:
                pic = from_photo(f.read(), self.color)
        except (OSError, core.OfficeError) as e:
            return message(self.d, "That picture could not be opened", str(e))
        if not pic:
            return message(self.d, "No signature was found", "Use a photo of dark ink on plain light paper, with little else in it.")
        self.name.set_text("")
        self.strokes, self.pic = [], pic
        self._state()

    def _draw(self, w, cr):
        from .pdfdoc import _path, rgb, surface_of
        ww, h = w.get_allocated_width(), w.get_allocated_height()
        cr.set_source_rgb(.99, 1, 1)
        cr.rectangle(0, 0, ww, h)
        cr.fill_preserve()
        cr.set_source_rgb(.55, .6, .64)
        cr.set_line_width(1)
        cr.stroke()
        cr.set_source_rgb(.72, .77, .79)
        cr.move_to(30, h * .76)
        cr.line_to(ww - 30, h * .76)
        cr.stroke()
        if self.pic:
            s = surface_of(self.pic)
            k = min((ww - 60) / s.get_width(), (h - 40) / s.get_height(), 1)
            cr.translate((ww - s.get_width() * k) / 2, (h - s.get_height() * k) / 2)
            cr.scale(k, k)
            cr.set_source_surface(s)
            cr.paint()
            return
        cr.set_source_rgb(*rgb(self.color))
        cr.set_line_width(2.6)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for p in self.strokes:
            _path(cr, p, True)
            cr.stroke()
        if not self.strokes:
            cr.set_source_rgb(.55, .6, .64)
            cr.select_font_face("Inter")
            cr.set_font_size(13)
            cr.move_to(30, h * .76 + 20)
            cr.show_text("Draw here with the mouse, or type your name below")

    def run(self):
        r = self.d.run()
        if r == Gtk.ResponseType.OK:
            self.result = self.pic or from_strokes(self.strokes, self.color, self.pad.get_allocated_width(), self.pad.get_allocated_height())
            if self.result and self.save.get_active():
                try:
                    keep(self.result)
                except (OSError, core.OfficeError):
                    pass
        elif r != Gtk.ResponseType.APPLY:
            self.result = None
        self.d.destroy()
        return self.result


def choose_signature(parent):
    return SignDialog(parent).run()
