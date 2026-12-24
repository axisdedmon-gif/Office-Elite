"""Small shared GTK 3 widgets. Their look is in theme.py."""
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import icons, theme  # noqa: E402

def css(widget, *classes):
    for c in classes:
        widget.get_style_context().add_class(c)
    return widget


def icon_image(name, size=20, scale=None):
    img = Gtk.Image()

    def fill(w):
        w.set_from_surface(icons.surface(name, size, w.get_scale_factor()))
    fill(img)
    img.connect("notify::scale-factor", lambda w, _: fill(w))
    return img


def tool_button(icon, tip, callback, toggle=False, cls=None):
    b = (Gtk.ToggleButton if toggle else Gtk.Button)()
    b.add(icon_image(icon))
    b.set_tooltip_text(tip)
    b.get_accessible().set_name(tip)
    b.set_focus_on_click(False)
    if cls:
        css(b, cls)
    if callback:
        b.connect("clicked", lambda *_: callback())
    return b


def text_button(label, callback, *classes):
    b = Gtk.Button(label=label)
    css(b, *(classes or ("plain-button",)))
    b.connect("clicked", lambda *_: callback())
    return b


def section(text):
    """Small capital heading. Screen readers still get the ordinary words."""
    w = css(Gtk.Label(label=text.upper(), xalign=0), "section")
    w.get_accessible().set_name(text)
    return w


def label(text, *classes, xalign=0.0, wrap=False):
    w = Gtk.Label(label=text, xalign=xalign)
    if wrap:
        w.set_line_wrap(True)
    return css(w, *classes)


def rgba_hex(c):
    return "#%02x%02x%02x" % tuple(round(max(0, min(1, v)) * 255) for v in (c.red, c.green, c.blue))


def hex_rgba(h):
    c = Gdk.RGBA()
    if not (h and c.parse(h)):
        c.parse("#000000")
    return c


PALETTE = ["#15191e", "#4a5561", "#8b97a5", "#ffffff", "#c62828", "#e07b00", "#f2c230", "#2e7d32",
           "#00897b", "#1a5fb4", "#3f51b5", "#7b1fa2", "#fde2e2", "#fdeccf", "#fff7b8", "#dcefdc",
           "#d3efec", "#d7e6f7", "#dfe1f5", "#ecdcf3"]


class ColorButton(Gtk.MenuButton):
    """Palette popover with a No color choice and a full chooser."""

    def __init__(self, caption, tip, callback, allow_none=True, color=None):
        super().__init__()
        self.callback, self.color, self.caption = callback, color, caption
        self.set_focus_on_click(False)
        self.set_tooltip_text(tip)
        self.get_accessible().set_name(tip)
        self.area = Gtk.DrawingArea()
        self.area.set_size_request(20, 20)
        self.area.connect("draw", self._draw)
        self.add(self.area)
        pop = Gtk.Popover()
        css(pop, "oe")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        g = Gtk.FlowBox(max_children_per_line=8, min_children_per_line=8, selection_mode=Gtk.SelectionMode.NONE)
        for c in PALETTE:
            b = Gtk.Button()
            css(b, "tool")
            a = Gtk.DrawingArea()
            a.set_size_request(18, 18)
            a.connect("draw", self._swatch, c)
            b.add(a)
            b.set_tooltip_text(c)
            b.connect("clicked", lambda _, c=c: self.pick(c))
            g.add(b)
        box.add(g)
        row = Gtk.Box(spacing=6)
        if allow_none:
            row.add(text_button("None", lambda: self.pick(None)))
        row.add(text_button("More\u2026", self._more))
        box.add(row)
        pop.add(box)
        box.show_all()
        self.set_popover(pop)

    def _swatch(self, w, cr, c):
        Gdk.cairo_set_source_rgba(cr, hex_rgba(c))
        cr.rectangle(1, 1, 16, 16)
        cr.fill_preserve()
        cr.set_source_rgb(.55, .6, .65)
        cr.set_line_width(1)
        cr.stroke()

    def _draw(self, w, cr):
        cr.set_source_rgb(*icons.INK)
        if self.caption == "A":
            icons._text(cr, "A", bold=True, size=13, y=13)
        elif self.caption == "H":
            cr.rectangle(3, 2, 14, 12)
            cr.set_source_rgb(*((1, .93, .45) if not self.color else (1, 1, 1)))
            cr.fill()
            cr.set_source_rgb(*icons.INK)
            icons._text(cr, "ab", size=9, y=11, bold=True)
        elif self.caption == "O":
            cr.rectangle(4, 3, 12, 9)
            cr.set_line_width(2)
            cr.stroke()
        else:
            icons.draw(cr, self.caption)
        cr.rectangle(2, 15.5, 16, 3.5)
        if self.color:
            Gdk.cairo_set_source_rgba(cr, hex_rgba(self.color))
            cr.fill()
        else:
            cr.set_source_rgb(.5, .55, .6)
            cr.set_line_width(.8)
            cr.stroke()

    def set_color(self, c):
        self.color = c
        self.area.queue_draw()

    def pick(self, c):
        self.get_popover().popdown()
        self.set_color(c)
        self.callback(c)

    def _more(self):
        self.get_popover().popdown()
        d = Gtk.ColorChooserDialog(title="Choose a color", transient_for=self.get_toplevel(), use_alpha=False)
        css(d, "oe")
        if self.color:
            d.set_rgba(hex_rgba(self.color))
        if d.run() == Gtk.ResponseType.OK:
            c = rgba_hex(d.get_rgba())
            d.destroy()
            self.pick(c)
        else:
            d.destroy()


class Canvas(Gtk.Grid):
    """Drawing area with its own scrollbars. Large pages and sheets are drawn, never built from widgets."""

    def __init__(self, painter):
        super().__init__()
        self.area = Gtk.DrawingArea(can_focus=True, hexpand=True, vexpand=True)
        self.area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                             | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK
                             | Gdk.EventMask.SMOOTH_SCROLL_MASK | Gdk.EventMask.KEY_PRESS_MASK
                             | Gdk.EventMask.KEY_RELEASE_MASK | Gdk.EventMask.FOCUS_CHANGE_MASK
                             | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.h, self.v = Gtk.Adjustment(), Gtk.Adjustment()
        self.hbar = Gtk.Scrollbar(orientation=Gtk.Orientation.HORIZONTAL, adjustment=self.h)
        self.vbar = Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL, adjustment=self.v)
        self.overlay = Gtk.Overlay()
        self.overlay.add(self.area)
        self.attach(self.overlay, 0, 0, 1, 1)
        self.attach(self.vbar, 1, 0, 1, 1)
        self.attach(self.hbar, 0, 1, 1, 1)
        self.size = (100, 100)
        self.area.connect("draw", lambda w, cr: painter(cr, w.get_allocated_width(), w.get_allocated_height()) or False)
        self.area.connect("size-allocate", lambda *_: GLib.idle_add(self._sync))
        self.area.connect("scroll-event", self._scroll)
        self.on_zoom = None
        for a in (self.h, self.v):
            a.connect("value-changed", lambda *_: self.area.queue_draw())

    @property
    def sx(self):
        return self.h.get_value()

    @property
    def sy(self):
        return self.v.get_value()

    @property
    def view(self):
        return self.area.get_allocated_width(), self.area.get_allocated_height()

    def set_size(self, w, h):
        self.size = (w, h)
        self._sync()

    def _sync(self):
        vw, vh = self.view
        for a, total, page in ((self.h, self.size[0], vw), (self.v, self.size[1], vh)):
            upper = max(total, page)
            val = max(0, min(a.get_value(), upper - page))
            a.configure(val, 0, upper, 48, page * .9, page)
        self.hbar.set_sensitive(self.size[0] > vw)
        self.area.queue_draw()
        return False

    def _scroll(self, w, e):
        dx, dy = 0, 0
        ok, x, y = e.get_scroll_deltas()
        if ok:
            dx, dy = x, y
        elif e.direction == Gdk.ScrollDirection.UP:
            dy = -1
        elif e.direction == Gdk.ScrollDirection.DOWN:
            dy = 1
        elif e.direction == Gdk.ScrollDirection.LEFT:
            dx = -1
        elif e.direction == Gdk.ScrollDirection.RIGHT:
            dx = 1
        if e.state & Gdk.ModifierType.CONTROL_MASK and self.on_zoom:
            if dy:
                self.on_zoom(-dy, e.x, e.y)
            return True
        if e.state & Gdk.ModifierType.SHIFT_MASK and not dx:
            dx, dy = dy, 0
        self.h.set_value(self.sx + dx * 60)
        self.v.set_value(self.sy + dy * 60)
        return True

    def reveal(self, x, y, w, h, margin=24):
        vw, vh = self.view
        for a, p, s, page in ((self.h, x, w, vw), (self.v, y, h, vh)):
            m = min(margin, max(0, (page - s) / 2))
            if p - m < a.get_value():
                a.set_value(max(0, p - m))
            elif p + s + m > a.get_value() + page:
                a.set_value(p + s + m - page)


def keep_clip(cr):
    x0, y0, x1, y1 = cr.clip_extents()
    return x0, y0, x1, y1


# ---------------------------------------------------------------- dialogs

def message(parent, title, text="", kind=Gtk.MessageType.INFO):
    d = Gtk.MessageDialog(transient_for=parent, modal=True, message_type=kind, buttons=Gtk.ButtonsType.CLOSE, text=title)
    css(d, "oe")
    if text:
        d.format_secondary_text(text)
    d.run()
    d.destroy()


def ask(parent, title, text, choices, default=0):
    """choices: labels in button order. Returns the index chosen or None."""
    d = Gtk.MessageDialog(transient_for=parent, modal=True, message_type=Gtk.MessageType.QUESTION,
                          buttons=Gtk.ButtonsType.NONE, text=title)
    css(d, "oe")
    d.format_secondary_text(text)
    for i, c in enumerate(choices):
        d.add_button(c, i)
    d.set_default_response(default)
    r = d.run()
    d.destroy()
    return r if r >= 0 else None


class Form:
    """Small modal form. fields: (key, label, kind, value, options)."""

    def __init__(self, parent, title, fields, ok="OK", note=None, on_change=None):
        self.d = Gtk.Dialog(title=title, transient_for=parent, modal=True)
        css(self.d, "oe")
        self.d.add_button("Cancel", Gtk.ResponseType.CANCEL)
        b = self.d.add_button(ok, Gtk.ResponseType.OK)
        b.set_can_default(True)
        css(b, "suggested-action")
        self.d.set_default(b)
        area = self.d.get_content_area()
        area.set_property("margin", 14)
        area.set_spacing(10)
        if note:
            n = label(note, "dim", wrap=True)
            n.set_max_width_chars(52)
            area.add(n)
        grid = Gtk.Grid(row_spacing=8, column_spacing=12)
        area.add(grid)
        self.get = {}
        self.widgets = {}
        for i, f in enumerate(fields):
            key, cap, kind, value = f[:4]
            opt = f[4] if len(f) > 4 else None
            if kind == "check":
                w = Gtk.CheckButton(label=cap, active=bool(value))
                self.get[key] = w.get_active
                sig = "toggled"
            elif kind == "int" or kind == "float":
                lo, hi = opt[:2]
                dg = 0 if kind == "int" else (opt[2] if len(opt) > 2 else 2)
                w = Gtk.SpinButton.new_with_range(lo, hi, 1 if dg == 0 else 10 ** -dg * (5 if dg > 1 else 1))
                w.set_digits(dg)
                w.set_value(value)
                w.set_activates_default(True)
                self.get[key] = (w.get_value_as_int if dg == 0 else w.get_value)
                sig = "value-changed"
            elif kind == "scale":
                lo, hi = opt[:2]
                w = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, opt[2] if len(opt) > 2 else 1)
                w.set_value(value)
                w.set_size_request(260, -1)
                w.set_value_pos(Gtk.PositionType.RIGHT)
                self.get[key] = w.get_value
                sig = "value-changed"
            elif kind == "choice":
                w = theme.round_menu(Gtk.ComboBoxText())
                for o in opt:
                    w.append(o[0], o[1]) if isinstance(o, tuple) else w.append(o, o)
                w.set_active_id(value)
                self.get[key] = w.get_active_id
                sig = "changed"
            elif kind == "text":
                w = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN, min_content_height=130, min_content_width=380)
                tv = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
                buf = tv.get_buffer()
                buf.set_text(value or "")
                w.add(tv)
                self.get[key] = lambda buf=buf: buf.get_text(*buf.get_bounds(), False)
                sig = None
            else:
                w = Gtk.Entry(text=value or "", activates_default=True, width_chars=32)
                self.get[key] = w.get_text
                sig = "changed"
            self.widgets[key] = w
            if kind == "check":
                grid.attach(w, 1, i, 1, 1)
            else:
                lb = label(cap, xalign=1.0)
                lb.set_mnemonic_widget(w)
                grid.attach(lb, 0, i, 1, 1)
                grid.attach(w, 1, i, 1, 1)
            if on_change and sig:
                w.connect(sig, lambda *_: on_change(self.values()))
        self.d.show_all()

    def values(self):
        return {k: g() for k, g in self.get.items()}

    def run(self):
        r = self.d.run()
        v = self.values() if r == Gtk.ResponseType.OK else None
        self.d.destroy()
        return v


def debounce(ms):
    """Decorator: run the method once, ms after the last call."""
    def wrap(fn):
        name = "_deb_" + fn.__name__

        def go(self, *a):
            old = getattr(self, name, 0)
            if old:
                GLib.source_remove(old)

            def fire():
                setattr(self, name, 0)
                fn(self, *a)
                return False
            setattr(self, name, GLib.timeout_add(ms, fire))
        return go
    return wrap
