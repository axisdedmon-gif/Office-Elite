"""A drop-down list with live previews: a glass tile that shows about eight choices at a time and scrolls.

The rows are drawn, not built from widgets, so a list of several hundred typefaces opens at once and only loads the
few that can be seen."""

from gi.repository import Gdk, GLib, GObject, Gtk, Pango, PangoCairo

from . import theme
from .widgets import css

ROW, VISIBLE = 33, 8


class PickList(Gtk.Box):
    """A field with a list. Signal "picked" carries the id chosen from the list or typed in.

    entry=True lets people type. preview(id, layout) may change how a row's text looks; it returns extra row height."""
    __gsignals__ = {"picked": (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    def __init__(self, tip, entry=False, chars=9, preview=None, width=0):
        super().__init__()
        css(self, "linked", "picklist")
        self.items, self.active, self.preview, self.hover, self.width = [], None, preview, -1, width
        self.arrow = Gtk.Image.new_from_icon_name("pan-down-symbolic", Gtk.IconSize.BUTTON)
        self.entry = None
        if entry:
            self.entry = Gtk.Entry(width_chars=chars, max_width_chars=chars)
            self.entry.get_accessible().set_name(tip)
            self.entry.connect("activate", lambda e: self.emit("picked", e.get_text().strip()))
            self.entry.connect("key-press-event", self._entry_key)
            self.pack_start(self.entry, True, True, 0)
            inside = self.arrow
        else:
            self.label = Gtk.Label(xalign=0, width_chars=chars)
            inside = Gtk.Box(spacing=6)
            inside.pack_start(self.label, True, True, 0)
            inside.pack_end(self.arrow, False, False, 0)
        self.button = css(Gtk.Button(), "pick")
        self.button.add(inside)
        self.button.set_focus_on_click(False)
        self.button.get_accessible().set_name(tip + " list")
        self.button.connect("clicked", lambda *_: self.open())
        self.pack_start(self.button, not entry, True, 0)
        self.set_tooltip_text(tip)
        self.pop = css(Gtk.Popover(relative_to=self, position=Gtk.PositionType.BOTTOM), "oe", "glass")
        self.area = Gtk.DrawingArea(can_focus=True)
        self.area.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.BUTTON_PRESS_MASK
                             | Gdk.EventMask.LEAVE_NOTIFY_MASK | Gdk.EventMask.KEY_PRESS_MASK)
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, overlay_scrolling=False)
        self.scroll.add(self.area)
        tile = css(Gtk.Box(), "glass-tile")
        tile.pack_start(self.scroll, True, True, 0)
        self.pop.add(tile)
        tile.show_all()
        self.area.connect("draw", self._draw)
        self.area.connect("motion-notify-event", lambda _, e: self._point(self._at(e.y)))
        self.area.connect("leave-notify-event", lambda *_: self._point(-1))
        self.area.connect("button-release-event", lambda _, e: self._choose(self._at(e.y)))
        self.area.connect("key-press-event", self._key)
        self.pop.connect("closed", lambda *_: css_off(self.button, "open"))
        self._typed, self._typed_at = "", 0

    # -- content
    def append(self, key, text=None):
        self.items.append((key, text or key))

    def set_active_id(self, key):
        self.active = key
        text = next((t for k, t in self.items if k == key), None)
        if self.entry is None:
            self.label.set_text(text or "")

    def get_active_id(self):
        return self.active

    def set_text(self, text):
        """What the field shows, without choosing anything."""
        if self.entry and self.entry.get_text() != text:
            self.entry.set_text(text)
        self.active = next((k for k, _ in self.items if k.lower() == text.lower()), None)

    # -- list
    def _layout(self, i):
        l = self.area.create_pango_layout(self.items[i][1])
        d = Pango.FontDescription("Inter Bold 10")
        l.set_font_description(d)
        if self.preview:
            self.preview(self.items[i][0], l)
        return l

    def open(self):
        if not self.items:
            return
        w = max(self.width, self.get_allocated_width() - 24, 90)
        n = min(VISIBLE, len(self.items))
        self.area.set_size_request(w, ROW * len(self.items))
        self.scroll.set_min_content_height(ROW * n)
        self.scroll.set_max_content_height(ROW * n)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.ALWAYS if len(self.items) > n else Gtk.PolicyType.NEVER)
        self.hover = next((i for i, (k, _) in enumerate(self.items) if k == self.active), -1)
        css(self.button, "open")
        self.pop.popup()
        self.area.grab_focus()
        GLib.idle_add(self._reveal, max(0, self.hover), True)

    def _reveal(self, i, center=False):
        a = self.scroll.get_vadjustment()
        page = a.get_page_size()
        y = i * ROW
        if center:
            a.set_value(y - (page - ROW) / 2)
        elif y < a.get_value():
            a.set_value(y)
        elif y + ROW > a.get_value() + page:
            a.set_value(y + ROW - page)
        return False

    def _at(self, y):
        i = int(y // ROW)
        return i if 0 <= i < len(self.items) else -1

    def _point(self, i):
        if i != self.hover:
            self.hover = i
            self.area.queue_draw()
        return False

    def _choose(self, i):
        if i >= 0:
            self.pop.popdown()
            self.set_active_id(self.items[i][0])
            if self.entry:
                self.entry.set_text(self.items[i][1])
            self.emit("picked", self.items[i][0])
        return True

    def _entry_key(self, _, e):
        if e.keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down):
            self.open()
            return True
        return False

    def _key(self, _, e):
        k = Gdk.keyval_name(e.keyval) or ""
        n = len(self.items)
        go = {"Down": 1, "Up": -1, "Page_Down": VISIBLE, "Page_Up": -VISIBLE, "Home": -n, "End": n}.get(k.replace("KP_", ""))
        if go:
            self.hover = max(0, min(n - 1, self.hover + go))
        elif k in ("Return", "KP_Enter", "space"):
            return self._choose(self.hover)
        else:
            c = chr(Gdk.keyval_to_unicode(e.keyval) or 0)
            if not c.isalnum():
                return False
            self._typed = (self._typed if e.time - self._typed_at < 900 else "") + c.lower()
            self._typed_at = e.time
            self.hover = next((i for i, (_, t) in enumerate(self.items) if t.lower().startswith(self._typed)), self.hover)
        self._reveal(self.hover)
        self.area.queue_draw()
        return True

    def _draw(self, w, cr):
        width = w.get_allocated_width()
        ok, r = Gdk.cairo_get_clip_rectangle(cr)
        top, bottom = (r.y, r.y + r.height) if ok else (0, ROW * len(self.items))
        for i in range(max(0, int(top // ROW)), min(len(self.items), int(bottom // ROW) + 1)):
            y = i * ROW + 1
            on = i == self.hover
            theme.draw_pill(cr, "teal" if on else "clear", 1, y, width - 3, ROW - 4)
            l = self._layout(i)
            l.set_ellipsize(Pango.EllipsizeMode.END)
            l.set_width((width - 28) * Pango.SCALE)
            _, lo = l.get_pixel_extents()
            cr.save()
            cr.rectangle(0, y + 1, width, ROW - 6)
            cr.clip()
            cr.set_source_rgb(*theme.rgb(theme.INK))
            cr.move_to(14, y + (ROW - 4 - lo.height) / 2 - lo.y)
            PangoCairo.show_layout(cr, l)
            cr.restore()
        return True


def css_off(w, name):
    w.get_style_context().remove_class(name)


_reads = {}


def font_preview(family, layout):
    """Show a typeface's name in that typeface, or in the interface type when it has no letters of its own."""
    if family not in _reads:
        d = Pango.FontDescription()
        d.set_family(family)
        d.set_size(12 * Pango.SCALE)
        f = layout.get_context().load_font(d)
        cov = f.get_coverage(Pango.Language.get_default()) if f else None
        _reads[family] = bool(cov) and all(cov.get(ord(c)) == Pango.CoverageLevel.EXACT for c in set(family) if c.isalnum())
    if _reads[family]:
        d = Pango.FontDescription()
        d.set_family(family)
        d.set_size(12 * Pango.SCALE)
        layout.set_font_description(d)


def style_preview(look, name, layout):
    """Show a paragraph style's name the way that style writes."""
    st = look().styles.get(name, {})
    d = Pango.FontDescription()
    d.set_family(st.get("font") or look().font)
    d.set_size(int(max(9, min(16, st.get("size", 11) * .85)) * Pango.SCALE))
    d.set_weight(Pango.Weight.BOLD if st.get("b") else Pango.Weight.NORMAL)
    d.set_style(Pango.Style.ITALIC if st.get("i") else Pango.Style.NORMAL)
    layout.set_font_description(d)


