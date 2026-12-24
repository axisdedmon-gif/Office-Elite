"""Images editor view: layers, painting, selections, transforms, adjustments and filters."""
import math
import threading
import time

import cairo
from gi.repository import Gdk, GLib, Gtk

from . import core, icons, theme
from . import pixels as px
from .editor import EditorView, form
from .raster import BLENDS, ImageSession, Layer, check_size, surface_from_bytes
from .textlayout import PangoCairo, default_font, families, rgb, simple_layout, size_of
from .widgets import Canvas, ColorButton, Form, ask, css, icon_image, label, message, section, tool_button

CTRL, SHIFT, ALT = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK, Gdk.ModifierType.MOD1_MASK
TOOLS = [("move", "Move (V)", "v"), ("sel-rect", "Rectangle select (M)", "m"), ("sel-ellipse", "Ellipse select (Shift+M)", "M"),
         ("lasso", "Lasso select (L)", "l"), ("wand", "Magic wand (W)", "w"), ("crop", "Crop (C)", "c"), ("brush", "Brush (B)", "b"),
         ("eraser", "Eraser (E)", "e"), ("clone", "Clone stamp (S): Ctrl+click sets the source", "s"), ("bucket", "Fill (G)", "g"),
         ("gradient", "Gradient (Shift+G)", "G"), ("text", "Text (T)", "t"), ("rect", "Draw a rectangle (U)", "u"),
         ("ellipse", "Draw an ellipse (Shift+U)", "U"), ("line", "Draw a line (Shift+L)", "L"),
         ("picker", "Pick a color (I)", "i"), ("hand", "Move around (H)", "h")]
SIZED = ("brush", "eraser", "clone", "line")
CLICK_TOL = 3


def new_image_form(win):
    v = form(win, "New image", [
        ("preset", "Size", "choice", "custom", [("custom", "Custom (below)"), ("1920x1080", "Full HD 1920 \u00d7 1080"),
                                                ("1080x1080", "Square 1080 \u00d7 1080"), ("1080x1920", "Phone 1080 \u00d7 1920"),
                                                ("2550x3300", "Letter page, 300 dpi"), ("3000x2000", "Photo 3000 \u00d7 2000")]),
        ("w", "Width (px)", "int", 1600, (1, 20000)), ("h", "Height (px)", "int", 1000, (1, 20000)),
        ("bg", "Background", "choice", "white", [("white", "White"), ("clear", "Transparent"), ("black", "Black")])], "Create")
    if not v:
        return None
    w, h = (v["w"], v["h"]) if v["preset"] == "custom" else map(int, v["preset"].split("x"))
    try:
        return ImageSession(w, h, {"white": "#ffffff", "clear": None, "black": "#000000"}[v["bg"]])
    except core.OfficeError as e:
        message(win, "That size is too large", str(e))
        return None


def text_surface(t):
    """Rasterise a text layer record."""
    l = simple_layout(t["text"], t["size"] * .96, t["font"], t.get("b"), t.get("width"), t.get("align", "left"), t.get("i"))
    ink, _ = l.get_pixel_extents()
    w, h = size_of(l)
    pad = int(t["size"] * .3) + 2
    s = px.new(max(1, math.ceil(max(w, ink.x + ink.width)) + 2 * pad), max(1, math.ceil(h) + 2 * pad))
    cr = cairo.Context(s)
    cr.set_source_rgb(*rgb(t["color"]))
    cr.move_to(pad, pad)
    PangoCairo.show_layout(cr, l)
    return s, pad


class ImageView(EditorView):
    icon = "image"

    def __init__(self, app, window, session):
        super().__init__(app, window, session)
        self.zoom, self.fit = 1.0, True
        self.tool_name = "brush"
        self.fg, self.bg = "#1a5fb4", "#ffffff"
        self.size, self.hard, self.flow, self.tol, self.contig = 30, .8, 1.0, 32, True
        self.drag = None
        self.stroke = None
        self.clone_from = self.clone_off = None
        self.crop = None
        self.tf = None                       # free transform in progress
        self.mask_mode = False               # paint on the layer mask
        self.ants = 0
        self._outline = (None, None)
        self.pointer = None
        self.space = False
        self.saving = False
        self.last_auto = 0
        self._toolbar()
        self._optionbar()
        body = Gtk.Box()
        self.pack_start(body, True, True, 0)
        body.pack_start(self._toolbox(), False, False, 0)
        self.canvas = Canvas(self.paint)
        self.area = self.canvas.area
        body.pack_start(self.canvas, True, True, 0)
        body.pack_start(self._layer_panel(), False, False, 0)
        a = self.area
        a.connect("button-press-event", self._press)
        a.connect("motion-notify-event", self._motion)
        a.connect("button-release-event", self._release)
        a.connect("key-press-event", self._key)
        a.connect("key-release-event", self._key_up)
        a.connect("leave-notify-event", lambda *_: (setattr(self, "pointer", None), a.queue_draw())[0])
        a.connect("size-allocate", lambda *_: self.fit and GLib.idle_add(self._fit))
        self.canvas.on_zoom = lambda d, x, y: self.set_zoom(self.zoom * (1.2 if d > 0 else 1 / 1.2), x, y)
        session.on_reset = self._reset
        session.on_damage = self._damaged
        session.damage()
        self._timer = GLib.timeout_add(140, self._march)
        self._layers_changed()
        self.set_tool("brush")

    # -- toolbars
    def _toolbar(self):
        self.add_common()
        for i, t, n in (("image", "Place a picture as a layer", "insert-image"), ("textbox", "Free transform (Ctrl+T)", "free-transform"),
                        ("sel-rect", "Deselect (Ctrl+D)", "deselect")):
            self.tool(i, t, n)
        self.sep()
        self.fg_btn = self.color_button("brush", "Paint color (X swaps)", lambda c: setattr(self, "fg", c), False, self.fg)
        self.bg_btn = self.color_button("bucket", "Second color", lambda c: setattr(self, "bg", c), False, self.bg)
        self.sep()
        self.opt = Gtk.Box(spacing=6)
        self.toolbar.pack_start(self.opt, False, False, 4)

    def _scale(self, cap, lo, hi, val, setter, width=110):
        box = Gtk.Box(spacing=3)
        box.add(label(cap, "dim"))
        s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, 1)
        s.set_value(val)
        s.set_size_request(width, -1)
        s.set_value_pos(Gtk.PositionType.RIGHT)
        s.get_accessible().set_name(cap)
        s.connect("value-changed", lambda w: (setter(w.get_value()), self.area.queue_draw()))
        box.add(s)
        return box, s

    def _optionbar(self):
        o = self.options = {}
        b, self.size_scale = self._scale("Size", 1, 400, self.size, lambda v: setattr(self, "size", v), 150)
        o["size"] = b
        o["hard"], _ = self._scale("Hardness", 0, 100, 80, lambda v: setattr(self, "hard", v / 100))
        o["flow"], _ = self._scale("Opacity", 1, 100, 100, lambda v: setattr(self, "flow", v / 100))
        o["tol"], _ = self._scale("Tolerance", 0, 200, self.tol, lambda v: setattr(self, "tol", v))
        c = Gtk.CheckButton(label="Connected only", active=True)
        c.connect("toggled", lambda w: setattr(self, "contig", w.get_active()))
        o["contig"] = c
        self.sel_mode = theme.round_menu(Gtk.ComboBoxText())
        for k, n in (("new", "New selection"), ("add", "Add"), ("subtract", "Subtract"), ("intersect", "Intersect")):
            self.sel_mode.append(k, n)
        self.sel_mode.set_active(0)
        o["mode"] = self.sel_mode
        self.fade_to = Gtk.CheckButton(label="Fade to transparent")
        o["fade"] = self.fade_to
        self.radial = Gtk.CheckButton(label="Round")
        o["radial"] = self.radial
        o["apply"] = Gtk.Box(spacing=4)
        for t, f in (("Apply (Enter)", self.apply_pending), ("Cancel (Esc)", self.cancel_pending)):
            b = css(Gtk.Button.new_with_label(t), "plain-button")
            b.connect("clicked", lambda _, f=f: (f(), self.focus_canvas()))
            o["apply"].add(b)
        o["hint"] = label("", "dim")
        for w in o.values():
            self.opt.pack_start(w, False, False, 0)
            w.show_all()
            w.set_no_show_all(True)

    def _toolbox(self):
        box = css(Gtk.Grid(row_spacing=4, column_spacing=4), "panel", "toolbox")
        box.set_property("margin", 0)
        self.tool_buttons = {}
        for i, (n, tip, _) in enumerate(TOOLS):
            b = tool_button(n, tip, lambda n=n: self._sync_guard or self.set_tool(n), True, "tool")
            self.tool_buttons[n] = b
            box.attach(b, i % 2, i // 2, 1, 1)
        return box

    def set_tool(self, n):
        self.apply_pending()
        self.tool_name = n
        self._sync_guard = True
        for k, b in self.tool_buttons.items():
            b.set_active(k == n)
        self._sync_guard = False
        self._show_options()
        self._cur = None
        self.area.queue_draw()

    def _show_options(self):
        n = self.tool_name
        show = {"brush": ("size", "hard", "flow"), "eraser": ("size", "hard", "flow"), "clone": ("size", "hard", "flow", "hint"),
                "bucket": ("tol", "contig", "flow"), "wand": ("mode", "tol", "contig"), "gradient": ("flow", "fade", "radial"),
                "line": ("size", "flow"), "rect": ("flow",), "ellipse": ("flow",)}.get(n, ("hint",))
        if n in ("sel-rect", "sel-ellipse", "lasso"):
            show = ("mode", "hint")
        if self.tf or self.crop:
            show = ("apply", "hint")
        for k, w in self.options.items():
            w.set_visible(k in show)
        self.options["hint"].set_text(
            "Drag corners to scale (Shift frees proportions), outside to rotate" if self.tf else "Adjust, then apply" if self.crop else
            {"move": "Drag the active layer, or the selected part of it", "crop": "Drag the area to keep",
             "clone": "Ctrl+click to choose what to copy" if not self.clone_from else "", "text": "Click to add text, or click text to edit it",
             "picker": "Click for the paint color, Shift+click for the second color", "hand": "Drag to move around",
             "sel-rect": "Shift adds, Alt subtracts", "sel-ellipse": "Shift adds, Alt subtracts", "lasso": "Shift adds, Alt subtracts"}.get(n, ""))

    # -- layer panel
    def _layer_panel(self):
        p = css(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), "panel")
        p.set_size_request(230, -1)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        p.pack_start(inner, True, True, 0)
        inner.pack_start(section("Layers"), False, False, 0)
        self.blend_box = theme.round_menu(Gtk.ComboBoxText())
        for k, n, _ in BLENDS:
            self.blend_box.append(k, n)
        self.blend_box.set_tooltip_text("Blend mode")
        self.blend_box.connect("changed", lambda b: self._sync_guard or self._set_layer(blend=b.get_active_id()))
        inner.pack_start(self.blend_box, False, False, 0)
        b, self.op_scale = self._scale("Opacity", 0, 100, 100, self._opacity, 120)
        inner.pack_start(b, False, False, 0)
        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, shadow_type=Gtk.ShadowType.IN)
        self.rows = Gtk.ListBox()
        self.rows.connect("row-selected", self._row_selected)
        self.rows.connect("row-activated", lambda *_: None)
        self.rows.connect("button-press-event", self._row_press)
        sw.add(self.rows)
        inner.pack_start(sw, True, True, 0)
        bar = Gtk.Box(spacing=2)
        for i, t, n in (("add", "New layer", "new-layer"), ("duplicate", "Duplicate layer", "layer-duplicate"), ("mask", "Mask from selection", "mask-add"),
                        ("up", "Move layer up", "layer-up"), ("down", "Move layer down", "layer-down"), ("delete", "Delete layer", "layer-delete")):
            bar.add(tool_button(i, t, lambda n=n: self.win.run_command(n), cls="tool"))
        inner.pack_start(bar, False, False, 0)
        return p

    def _layers_changed(self):
        if getattr(self, "_rows_busy", False):
            return
        self._rows_busy = True
        s = self.session
        for r in self.rows.get_children():
            r.destroy()
        for i in reversed(range(len(s.layers))):
            l = s.layers[i]
            row = Gtk.ListBoxRow()
            row.index = i
            h = Gtk.Box(spacing=6, margin=4)
            eye = tool_button("eye" if l.visible else "eye-off", "Show or hide", lambda i=i: self._toggle_eye(i), cls="tool")
            h.pack_start(eye, False, False, 0)
            h.pack_start(self._thumb(l.surf), False, False, 0)
            if l.mask:
                h.pack_start(self._thumb(l.mask, self.mask_mode and i == s.active), False, False, 0)
            n = label(l.name)
            n.set_ellipsize(3)
            h.pack_start(n, True, True, 0)
            if l.text:
                h.pack_start(icon_image("text", 14), False, False, 0)
            row.add(h)
            row.show_all()
            self.rows.add(row)
            if i == s.active:
                self.rows.select_row(row)
        self._rows_busy = False
        self._sync_layer()

    def _sync_layer(self):
        l = self.session.layer
        self._sync_guard = True
        self.blend_box.set_active_id(l.blend)
        self.op_scale.set_value(l.opacity * 100)
        self._sync_guard = False

    @staticmethod
    def _thumb(s, hot=False):
        w, h = s.get_width(), s.get_height()
        k = min(34 / w, 28 / h)
        while w > 160 and h > 160:
            s = px.halve(s)
            w, h = s.get_width(), s.get_height()
        t = px.new(36, 30)
        cr = cairo.Context(t)
        cr.set_source_rgb(.82, .85, .88)
        cr.paint()
        if s.get_format() == cairo.FORMAT_A8:
            cr.set_source_rgb(0, 0, 0)
            cr.paint()
        tw, th = max(1, w * min(34 / w, 28 / h)), max(1, h * min(34 / w, 28 / h))
        cr.save()
        cr.translate((36 - tw) / 2, (30 - th) / 2)
        cr.scale(tw / w, th / h)
        if s.get_format() == cairo.FORMAT_A8:
            cr.set_source_rgb(1, 1, 1)
            cr.mask_surface(s, 0, 0)
        else:
            cr.set_source_surface(s, 0, 0)
            cr.paint()
        cr.restore()
        cr.set_source_rgb(*((.85, .3, .1) if hot else (.5, .56, .62)))
        cr.set_line_width(2 if hot else 1)
        cr.rectangle(.5, .5, 35, 29)
        cr.stroke()
        del k
        return Gtk.Image.new_from_surface(t)

    def _row_selected(self, lb, row):
        if row and not self._rows_busy and row.index != self.session.active:
            self.apply_pending()
            self.session.active = row.index
            self.mask_mode = False
            self._sync_layer()
            self.area.queue_draw()

    def _row_press(self, w, e):
        if e.type == Gdk.EventType._2BUTTON_PRESS:
            self.win.run_command("layer-options")
            return True
        return False

    def _toggle_eye(self, i):
        l = self.session.layers[i]
        self.session.change("Show or hide layer", lambda: self.session.layers.__setitem__(i, l.clone(visible=not l.visible)))

    def _set_layer(self, merge=None, **kw):
        i, l = self.session.active, self.session.layer
        self.session.change("Layer settings", lambda: self.session.layers.__setitem__(i, l.clone(**kw)), merge)

    def _opacity(self, v):
        if not self._sync_guard:
            self._keep_rows = True
            self._set_layer(merge="opacity" + self.session.layer.id, opacity=v / 100)
            self._keep_rows = False

    # -- state
    def _reset(self):
        if not getattr(self, "_keep_rows", False):
            self._layers_changed()
        if self.session.layer.mask is None:
            self.mask_mode = False
        self._size()
        self.win.sync_state()
        self.area.queue_draw()

    def _damaged(self, box):
        z = self.zoom
        ox, oy = self._origin()
        self.area.queue_draw_area(int(ox + box[0] * z) - 3, int(oy + box[1] * z) - 3, int((box[2] - box[0]) * z) + 7, int((box[3] - box[1]) * z) + 7)

    def focus_canvas(self):
        self.area.grab_focus()

    def ready_to_save(self):
        self.apply_pending()

    def status(self):
        s = self.session
        t = f"{s.w:,} \u00d7 {s.h:,} px    {len(s.layers)} layer{'' if len(s.layers) == 1 else 's'}    {round(self.zoom * 100)}%"
        if self.mask_mode:
            t += "    Painting on the mask: white shows, black hides"
        if self.session.selection is not None:
            b = self._sel_bounds()
            if b:
                t += f"    Selected {b[2] - b[0]:,} \u00d7 {b[3] - b[1]:,}"
        return t

    def _sel_bounds(self):
        m = self.session.selection
        if getattr(self, "_sb", (None,))[0] is not m:
            self._sb = (m, px.bounds(m) if m is not None else None)
        return self._sb[1]

    def session_autosave(self):
        """Copy the pixels here, compress and write them on a worker thread."""
        s = self.session
        if self.saving or not s.dirty or s.autosaved_state == s.undo.state or time.monotonic() - self.last_auto < 45 or self.stroke:
            return
        snap = ImageSession(1, 1, blank=False)
        snap.id, snap.path, snap.name, snap.w, snap.h, snap.dpi, snap.active = s.id, s.path, s.name, s.w, s.h, s.dpi, s.active
        snap.layers = [l.clone(surf=px.copy(l.surf), mask=px.copy(l.mask) if l.mask else None) for l in s.layers]
        snap.undo.state, snap.saved_state = s.undo.state, -1
        self.saving, state = True, s.undo.state

        def work():
            try:
                core.autosave(snap)
                ok = True
            except (core.OfficeError, OSError):
                ok = False

            def done():
                self.saving, self.last_auto = False, time.monotonic()
                if ok:
                    s.autosaved_state = state
                    if getattr(self, "gone", False) or not s.dirty:
                        core.drop_recovery(s)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()

    # -- geometry
    def _size(self):
        s = self.session
        self.canvas.set_size(s.w * self.zoom + 60, s.h * self.zoom + 60)

    def _fit(self):
        vw, vh = self.canvas.view
        if vw > 80 and vh > 80 and self.fit:
            self.zoom = max(.01, min((vw - 50) / self.session.w, (vh - 50) / self.session.h, 4))
            self._size()
            self.win.sync_state()
        return False

    def _origin(self):
        vw, vh = self.canvas.view
        s, z = self.session, self.zoom
        return round(max(30, (vw - s.w * z) / 2) - self.canvas.sx), round(max(30, (vh - s.h * z) / 2) - self.canvas.sy)

    def to_image(self, x, y):
        ox, oy = self._origin()
        return (x - ox) / self.zoom, (y - oy) / self.zoom

    def set_zoom(self, z, x=None, y=None):
        self.fit = False
        z = max(.02, min(32, z))
        vw, vh = self.canvas.view
        x, y = vw / 2 if x is None else x, vh / 2 if y is None else y
        ix, iy = self.to_image(x, y)
        self.zoom = z
        self._size()
        ox, oy = self._origin()
        self.canvas.h.set_value(self.canvas.sx + ox + ix * z - x)
        self.canvas.v.set_value(self.canvas.sy + oy + iy * z - y)
        self.win.sync_state()
        self.area.queue_draw()

    # -- drawing
    def paint(self, cr, w, h):
        s, z = self.session, self.zoom
        cr.set_source_rgb(.557, .588, .604)
        cr.paint()
        ox, oy = self._origin()
        cr.save()
        cr.rectangle(ox, oy, math.ceil(s.w * z), math.ceil(s.h * z))
        cr.clip()
        if not hasattr(self, "_check"):
            t = px.new(16, 16)
            c = cairo.Context(t)
            c.set_source_rgb(1, 1, 1)
            c.paint()
            c.set_source_rgb(.85, .87, .89)
            c.rectangle(0, 0, 8, 8)
            c.rectangle(8, 8, 8, 8)
            c.fill()
            self._check = cairo.SurfacePattern(t)
            self._check.set_extend(cairo.EXTEND_REPEAT)
        cr.set_source(self._check)
        cr.paint()
        src, k = s.comp, 1
        for m in s.mips:
            if z * k > .5:
                break
            src, k = m, k * 2
        cr.translate(ox, oy)
        cr.scale(z * k, z * k)
        cr.set_source_surface(src, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_NEAREST if z >= 2 else cairo.FILTER_BILINEAR)
        cr.paint()
        cr.restore()
        cr.save()
        cr.translate(ox, oy)
        self._overlay(cr, z)
        cr.restore()

    def _two_tone(self, cr, dash=0):
        """A line that shows on light and dark pictures."""
        cr.set_line_width(1)
        cr.set_source_rgb(1, 1, 1)
        cr.set_dash([])
        cr.stroke_preserve()
        cr.set_source_rgb(0, 0, 0)
        cr.set_dash([4, 4], dash)
        cr.stroke()
        cr.set_dash([])

    def _overlay(self, cr, z):
        s = self.session
        if s.selection is not None and not self.tf:
            for path in self._ants_path():
                cr.move_to(path[0][0] * z, path[0][1] * z)
                for p in path[1:]:
                    cr.line_to(p[0] * z, p[1] * z)
            self._two_tone(cr, self.ants)
        d = self.drag
        if d and d[0] in ("sel-rect", "sel-ellipse", "rect", "ellipse", "crop-new"):
            x0, y0, x1, y1 = self._drag_box(d)
            if d[0].endswith("ellipse"):
                cr.save()
                cr.translate((x0 + x1) / 2 * z, (y0 + y1) / 2 * z)
                cr.scale(max(.5, (x1 - x0) / 2 * z), max(.5, (y1 - y0) / 2 * z))
                cr.arc(0, 0, 1, 0, 7)
                cr.restore()
            else:
                cr.rectangle(x0 * z + .5, y0 * z + .5, (x1 - x0) * z, (y1 - y0) * z)
            self._two_tone(cr)
        elif d and d[0] == "lasso" and len(d[1]) > 1:
            for p in d[1]:
                cr.line_to(p[0] * z, p[1] * z)
            self._two_tone(cr)
        elif d and d[0] in ("line", "gradient"):
            cr.move_to(d[1] * z, d[2] * z)
            cr.line_to(d[3] * z, d[4] * z)
            self._two_tone(cr)
        if self.crop:
            x0, y0, x1, y1 = self.crop
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(0, 0, s.w * z, s.h * z)
            cr.rectangle(x0 * z, y0 * z, (x1 - x0) * z, (y1 - y0) * z)
            cr.set_source_rgba(0, 0, 0, .5)
            cr.fill()
            cr.rectangle(x0 * z, y0 * z, (x1 - x0) * z, (y1 - y0) * z)
            self._two_tone(cr)
            self._knobs(cr, [(x * z, y * z) for x, y in self._crop_points()])
        if self.tf:
            pts = [self._tf_point(u, v) for u, v in ((0, 0), (1, 0), (1, 1), (0, 1))]
            for p in pts:
                cr.line_to(p[0] * z, p[1] * z)
            cr.close_path()
            self._two_tone(cr)
            self._knobs(cr, [(x * z, y * z) for x, y in (self._tf_point(u, v) for u, v in self.TFH)])
        if self.pointer and self.tool_name in ("brush", "eraser", "clone") and not self.space:
            cr.arc(self.pointer[0] * z, self.pointer[1] * z, max(1.5, self.size / 2 * z), 0, 7)
            self._two_tone(cr)
        if self.tool_name == "clone" and self.clone_from:
            x, y = self.clone_from
            if self.clone_off and self.pointer:
                x, y = self.pointer[0] + self.clone_off[0], self.pointer[1] + self.clone_off[1]
            for a, b in ((7, 0), (0, 7)):
                cr.move_to(x * z - a, y * z - b)
                cr.line_to(x * z + a, y * z + b)
            self._two_tone(cr)

    def _knobs(self, cr, pts):
        for x, y in pts:
            cr.rectangle(x - 4, y - 4, 8, 8)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(*icons.ACCENT)
            cr.set_line_width(1.4)
            cr.stroke()

    def _march(self):
        if self.session.selection is not None and self.area.get_mapped():
            self.ants = (self.ants + 1) % 8
            self.area.queue_draw()
        return True

    def _ants_path(self):
        """Selection outline as polylines, traced on a reduced mask when the picture is large."""
        import numpy as np
        m = self.session.selection
        if self._outline[0] is not m:
            f, t = 1, m
            while t.get_width() > 1400 or t.get_height() > 1400:
                t, f = px.halve(t), f * 2
            a = np.pad(px.view(t) > 127, 1)
            segs = []
            v = a[:, 1:] != a[:, :-1]
            for x in np.flatnonzero(v.any(0)):
                e = np.flatnonzero(np.diff(np.concatenate(([0], v[:, x].view(np.int8), [0]))))
                segs += [((x * f, (p - 1) * f), (x * f, (q - 1) * f)) for p, q in zip(e[::2], e[1::2])]
            hz = a[1:] != a[:-1]
            for y in np.flatnonzero(hz.any(1)):
                e = np.flatnonzero(np.diff(np.concatenate(([0], hz[y].view(np.int8), [0]))))
                segs += [(((p - 1) * f, y * f), ((q - 1) * f, y * f)) for p, q in zip(e[::2], e[1::2])]
            self._outline = (m, segs[:60000])
        return self._outline[1]

    # -- pointer
    @staticmethod
    def _drag_box(d):
        x0, y0, x1, y1 = d[1:5]
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)

    def _mode(self, state):
        a, b = bool(state & SHIFT), bool(state & ALT)
        return "intersect" if a and b else "add" if a else "subtract" if b else self.sel_mode.get_active_id()

    def _press(self, w, e):
        w.grab_focus()
        if e.type != Gdk.EventType.BUTTON_PRESS:
            return True
        x, y = self.to_image(e.x, e.y)
        t = self.tool_name
        if e.button == 2 or (e.button == 1 and (self.space or t == "hand")):
            self.drag = ["pan", e.x_root, e.y_root, self.canvas.sx, self.canvas.sy]
            return True
        if e.button == 3:
            self.win.popup_context(self, e)
            return True
        if self.tf:
            return self._tf_press(x, y)
        if self.crop:
            pts = self._crop_points()
            i = min(range(8), key=lambda i: math.hypot(pts[i][0] - x, pts[i][1] - y))
            inside = self.crop[0] < x < self.crop[2] and self.crop[1] < y < self.crop[3]
            if math.hypot(pts[i][0] - x, pts[i][1] - y) * self.zoom < 9:
                self.drag = ["crop-size", i, x, y, self.crop]
            elif inside:
                self.drag = ["crop-move", 0, x, y, self.crop]
            return True
        try:
            if t in ("brush", "eraser", "clone"):
                if t == "clone" and e.state & (CTRL | ALT):
                    self.clone_from, self.clone_off = (x, y), None
                    self._show_options()
                elif t == "clone" and not self.clone_from:
                    self.win.status.set_text("Ctrl+click first to choose what to copy")
                else:
                    self._stroke_begin(x, y, bool(e.state & SHIFT))
            elif t in ("sel-rect", "sel-ellipse"):
                self.drag = [t, x, y, x, y, self._mode(e.state)]
            elif t == "lasso":
                self.drag = ["lasso", [(x, y)], self._mode(e.state)]
            elif t == "wand":
                if 0 <= x < self.session.w and 0 <= y < self.session.h:
                    m = px.similar(self.session.flat(), int(x), int(y), self.tol, self.contig)
                    self._select(m, self._mode(e.state), "Magic wand")
            elif t == "crop":
                self.drag = ["crop-new", x, y, x, y]
            elif t == "bucket":
                self._bucket(x, y)
            elif t in ("rect", "ellipse", "line", "gradient"):
                self.drag = [t, x, y, x, y]
            elif t == "picker":
                self._pick(x, y, bool(e.state & SHIFT))
            elif t == "text":
                self._text(x, y)
            elif t == "move":
                self._move_begin(x, y)
        except core.OfficeError as err:
            message(self.win, "That did not work", str(err))
        return True

    def _motion(self, w, e):
        x, y = self.to_image(e.x, e.y)
        self.pointer = (x, y)
        d = self.drag
        if self.stroke:
            self._stroke_to(x, y)
        elif d:
            k = d[0]
            if k == "pan":
                self.fit = False
                self.canvas.h.set_value(d[3] - (e.x_root - d[1]))
                self.canvas.v.set_value(d[4] - (e.y_root - d[2]))
            elif k in ("sel-rect", "sel-ellipse", "crop-new", "rect", "ellipse", "line", "gradient"):
                if e.state & CTRL or (k in ("rect", "ellipse", "line", "gradient") and e.state & SHIFT):
                    dx, dy = x - d[1], y - d[2]
                    if k in ("line", "gradient"):
                        a, n = round(math.atan2(dy, dx) / (math.pi / 4)) * math.pi / 4, math.hypot(dx, dy)
                        x, y = d[1] + n * math.cos(a), d[2] + n * math.sin(a)
                    else:
                        n = max(abs(dx), abs(dy))
                        x, y = d[1] + math.copysign(n, dx), d[2] + math.copysign(n, dy)
                d[3], d[4] = x, y
            elif k == "lasso":
                if math.hypot(x - d[1][-1][0], y - d[1][-1][1]) * self.zoom > 2:
                    d[1].append((x, y))
            elif k == "move":
                l = self.session.layer
                nx, ny = d[3] + round(x - d[1]), d[4] + round(y - d[2])
                if e.state & SHIFT:
                    nx, ny = (nx, d[4]) if abs(x - d[1]) > abs(y - d[2]) else (d[3], ny)
                old = l.rect
                l.x, l.y = nx, ny
                n = l.rect
                self.session.damage((min(old[0], n[0]), min(old[1], n[1]), max(old[2], n[2]), max(old[3], n[3])))
            elif k.startswith("crop"):
                self._crop_drag(d, x, y)
            elif k.startswith("tf"):
                self._tf_drag(d, x, y, bool(e.state & SHIFT))
        n = "none" if self.tool_name in ("brush", "eraser", "clone") and not self.space and self.size * self.zoom > 5 else \
            {"hand": "grab", "move": "move", "text": "text"}.get(self.tool_name, "crosshair")
        if self.space:
            n = "grab"
        if n != getattr(self, "_cur", None):
            self._cur = n
            w.get_window().set_cursor(Gdk.Cursor.new_from_name(w.get_display(), n))
        w.queue_draw()
        return True

    def _release(self, w, e):
        d, self.drag = self.drag, None
        if self.stroke:
            self._stroke_end()
            return True
        if not d:
            return True
        k = d[0]
        if k in ("sel-rect", "sel-ellipse"):
            x0, y0, x1, y1 = self._drag_box(d)
            if (x1 - x0) * self.zoom < CLICK_TOL and (y1 - y0) * self.zoom < CLICK_TOL:
                if d[5] == "new":
                    self.session.set_selection(None, "Deselect")
            else:
                self.select_shape("ellipse" if k == "sel-ellipse" else "rect", (x0, y0, x1, y1), d[5])
        elif k == "lasso":
            if len(d[1]) > 2:
                m = px.new(self.session.w, self.session.h, cairo.FORMAT_A8)
                cr = cairo.Context(m)
                for p in d[1]:
                    cr.line_to(*p)
                cr.close_path()
                cr.fill()
                self._select(m, d[2], "Lasso")
            elif d[2] == "new":
                self.session.set_selection(None, "Deselect")
        elif k == "crop-new":
            x0, y0, x1, y1 = self._drag_box(d)
            s = self.session
            box = [max(0, round(x0)), max(0, round(y0)), min(s.w, round(x1)), min(s.h, round(y1))]
            if box[2] - box[0] >= 2 and box[3] - box[1] >= 2:
                self.crop = box
                self._show_options()
        elif k in ("rect", "ellipse", "line"):
            self._shape(k, d)
        elif k == "gradient":
            self._gradient(d)
        elif k == "move":
            self._move_end(d)
        self.area.queue_draw()
        return True

    # -- selection helpers
    def select_shape(self, kind, box, mode="new"):
        m = px.new(self.session.w, self.session.h, cairo.FORMAT_A8)
        cr = cairo.Context(m)
        x0, y0, x1, y1 = box
        if kind == "ellipse":
            cr.translate((x0 + x1) / 2, (y0 + y1) / 2)
            cr.scale(max(.5, (x1 - x0) / 2), max(.5, (y1 - y0) / 2))
            cr.arc(0, 0, 1, 0, 7)
        else:
            x0, y0 = round(x0), round(y0)
            cr.rectangle(x0, y0, max(1, round(x1) - x0), max(1, round(y1) - y0))
        cr.fill()
        self._select(m, mode, "Select")

    def _select(self, m, mode, name):
        old = self.session.selection
        if mode != "new" and old is not None:
            m = px.combine(old, m, mode)
        elif mode in ("subtract", "intersect"):
            return
        self.session.set_selection(m, name)

    # -- target of painting
    def _target(self):
        """Active layer ready for in-place painting. Returns (layer, painting on mask)."""
        s = self.session
        l = s.layer
        if not l.visible:
            raise core.OfficeError("The active layer is hidden. Show it or choose another layer.")
        if self.mask_mode and l.mask is not None:
            s.cover_canvas(l)
            return l, True
        if l.text:
            if ask(self.win, "Turn this text into pixels?", "Painting on a text layer makes its words no longer editable.", ["Cancel", "Continue"], 1) != 1:
                raise core.OfficeError("The text layer was left as it is.")
            i = s.active
            s.change("Rasterise text", lambda: s.layers.__setitem__(i, l.clone(text=None, surf=px.copy(l.surf))))
            l = s.layer
        if l.rect[0] > 0 or l.rect[1] > 0 or l.rect[2] < s.w or l.rect[3] < s.h:
            def go():
                n = s.layer.clone()
                s.cover_canvas(n)
                s.layers[s.active] = n
            s.change("Extend layer", go)
            l = s.layer
        return l, False

    # -- brush, eraser, clone stamp
    def _stroke_begin(self, x, y, line):
        l, mask = self._target()
        surf = l.mask if mask else l.surf
        self.stroke = dict(layer=l, mask=mask, before=px.copy(surf), cover=px.new(surf.get_width(), surf.get_height(), cairo.FORMAT_A8),
                           box=None, last=None, left=0.0, sel=self.session.selection_for(l))
        self.stroke["cr"] = cairo.Context(self.stroke["cover"])
        if self.tool_name == "clone":
            if self.clone_off is None:
                self.clone_off = (self.clone_from[0] - x, self.clone_from[1] - y)
        if line and getattr(self, "_last_point", None):
            self.stroke["last"] = self._last_point          # Shift+click joins with a straight line
        self._stamp = None
        self._stroke_to(x, y)

    def _tip(self):
        """Soft round brush tip as an A8 picture."""
        if self._stamp is None:
            n = max(3, math.ceil(self.size) + 2)
            t = px.new(n, n, cairo.FORMAT_A8)
            c = cairo.Context(t)
            r = self.size / 2
            g = cairo.RadialGradient(n / 2, n / 2, r * min(self.hard, .98), n / 2, n / 2, r)
            for i in range(9):
                q = i / 8
                g.add_color_stop_rgba(q, 0, 0, 0, (1 - q * q * (3 - 2 * q)))
            c.set_source(g)
            c.paint()
            self._stamp = t
        return self._stamp

    def _stroke_to(self, x, y):
        k = self.stroke
        l, cr = k["layer"], k["cr"]
        last = k["last"] or (x, y)
        if self.hard > .97 or self.size < 3:
            cr.set_line_width(max(1, self.size))
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.move_to(last[0] - l.x, last[1] - l.y)
            cr.line_to(x - l.x + .001, y - l.y)
            cr.stroke()
        else:
            tip = self._tip()
            n = tip.get_width() / 2
            gap = max(1.0, self.size * (.08 + .1 * self.hard))
            dist = math.hypot(x - last[0], y - last[1])
            t = k["left"] if k["last"] else 0.0
            while t <= dist:
                q = t / dist if dist else 0
                cr.set_source_rgba(0, 0, 0, 1)
                cr.mask_surface(tip, last[0] + (x - last[0]) * q - l.x - n, last[1] + (y - last[1]) * q - l.y - n)
                t += gap
            k["left"] = t - dist
        k["last"] = (x, y)
        r = self.size / 2 + 3
        b = (math.floor(min(last[0], x) - r) - l.x, math.floor(min(last[1], y) - r) - l.y,
             math.ceil(max(last[0], x) + r) - l.x, math.ceil(max(last[1], y) + r) - l.y)
        o = k["box"]
        k["box"] = b if o is None else (min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3]))
        self._stroke_render(b)
        self.session.damage((b[0] + l.x, b[1] + l.y, b[2] + l.x, b[3] + l.y))

    def _stroke_render(self, b):
        """Rebuild the touched area: untouched pixels plus one even coat of the whole stroke so far."""
        k = self.stroke
        l = k["layer"]
        cr = cairo.Context(l.mask if k["mask"] else l.surf)
        cr.rectangle(b[0], b[1], b[2] - b[0], b[3] - b[1])
        cr.clip()
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_surface(k["before"], 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.push_group_with_content(cairo.CONTENT_COLOR_ALPHA)
        if self.tool_name == "clone" and not k["mask"]:
            cr.set_source_surface(k["before"], -self.clone_off[0], -self.clone_off[1])
        else:
            cr.set_source_rgb(*rgb(self.fg))
        cr.mask_surface(k["cover"], 0, 0)
        if k["sel"] is not None:
            cr.set_operator(cairo.OPERATOR_DEST_IN)
            cr.set_source_surface(k["sel"], 0, 0)
            cr.paint()
        cr.pop_group_to_source()
        dark = sum(rgb(self.fg)) < 1.5
        if self.tool_name == "eraser" or k["mask"] and dark:
            cr.set_operator(cairo.OPERATOR_DEST_OUT)
        cr.paint_with_alpha(self.flow)

    def _stroke_end(self):
        k, self.stroke = self.stroke, None
        self._last_point = k["last"]
        self.session.patch({"brush": "Brush", "eraser": "Eraser", "clone": "Clone stamp"}[self.tool_name], k["layer"], k["before"], k["box"], k["mask"])
        self._reset()

    # -- one-shot painting
    def _paint_layer(self, name, draw):
        """draw(cr) in image coordinates onto the active layer, limited to the selection."""
        l, mask = self._target()
        surf = l.mask if mask else l.surf
        before = px.copy(surf)
        cr = cairo.Context(surf)
        cr.push_group_with_content(cairo.CONTENT_COLOR_ALPHA)
        cr.translate(-l.x, -l.y)
        draw(cr)
        cr.pop_group_to_source()
        sel = self.session.selection_for(l)
        if sel is not None:
            cr.mask_surface(sel, 0, 0)
        else:
            cr.paint()
        self.session.patch(name, l, before, (0, 0, surf.get_width(), surf.get_height()), mask)
        self.session.damage()
        self._reset()

    def _bucket(self, x, y):
        s = self.session
        if not (0 <= x < s.w and 0 <= y < s.h):
            return
        l, mask = self._target()
        m = px.similar(l.surf, int(x) - l.x, int(y) - l.y, self.tol, self.contig)
        color, flow = rgb(self.fg), self.flow

        def draw(cr):
            cr.set_source_rgba(*color, flow)
            cr.mask_surface(m, l.x, l.y)
        self._paint_layer("Fill", draw)

    def _gradient(self, d):
        x0, y0, x1, y1 = d[1:5]
        if math.hypot(x1 - x0, y1 - y0) * self.zoom < CLICK_TOL:
            return
        g = cairo.RadialGradient(x0, y0, 0, x0, y0, math.hypot(x1 - x0, y1 - y0)) if self.radial.get_active() else cairo.LinearGradient(x0, y0, x1, y1)
        a, b = rgb(self.fg), rgb(self.bg)
        fade = self.fade_to.get_active()
        g.add_color_stop_rgba(0, *a, self.flow)
        g.add_color_stop_rgba(1, *(a if fade else b), 0 if fade else self.flow)

        def draw(cr):
            cr.set_source(g)
            cr.paint()
        self._paint_layer("Gradient", draw)

    def _shape(self, kind, d):
        s = self.session
        x0, y0, x1, y1 = self._drag_box(d)
        if max(x1 - x0, y1 - y0) * self.zoom < CLICK_TOL:
            return
        surf = px.new(s.w, s.h)
        cr = cairo.Context(surf)
        cr.set_source_rgba(*rgb(self.fg), self.flow)
        if kind == "line":
            cr.set_line_width(self.size)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.move_to(d[1], d[2])
            cr.line_to(d[3], d[4])
            cr.stroke()
        elif kind == "ellipse":
            cr.save()
            cr.translate((x0 + x1) / 2, (y0 + y1) / 2)
            cr.scale(max(.5, (x1 - x0) / 2), max(.5, (y1 - y0) / 2))
            cr.arc(0, 0, 1, 0, 7)
            cr.restore()
            cr.fill()
        else:
            cr.rectangle(round(x0), round(y0), round(x1 - x0), round(y1 - y0))
            cr.fill()
        self.add_layer(Layer({"rect": "Rectangle", "ellipse": "Ellipse", "line": "Line"}[kind], surf), "Draw shape")

    def _pick(self, x, y, second):
        s = self.session
        if 0 <= x < s.w and 0 <= y < s.h:
            c, a = px.straight(px.view(s.comp)[int(y):int(y) + 1, int(x):int(x) + 1])
            if a[0, 0]:
                h = "#%02x%02x%02x" % tuple(int(v) for v in c[0, 0][::-1])
                if second:
                    self.bg = h
                    self.bg_btn.set_color(h)
                else:
                    self.fg = h
                    self.fg_btn.set_color(h)
                self.win.status.set_text(f"Picked {h}")

    # -- text layers
    def _text(self, x, y):
        s = self.session
        for i in reversed(range(len(s.layers))):
            l = s.layers[i]
            r = l.rect
            if l.text and l.visible and r[0] <= x < r[2] and r[1] <= y < r[3]:
                s.active = i
                self._layers_changed()
                return self._edit_text(l.text, i, None)
        self._edit_text({"text": "", "font": default_font(), "size": max(12, round(s.h / 14)), "color": self.fg, "b": False, "i": False,
                         "align": "left"}, None, (x, y))

    def _edit_text(self, t, i, at):
        def color_row(f):
            b = ColorButton("A", "Text color", lambda c: None, False, t["color"])
            g = f.d.get_content_area()
            r = Gtk.Box(spacing=8)
            r.add(label("Color"))
            r.add(b)
            g.add(r)
            r.show_all()
            return b
        f = Form(self.win, "Text", [("text", "Text", "text", t["text"]), ("font", "Font", "choice", t["font"], families()),
                                    ("size", "Size (px)", "int", t["size"], (4, 3000)), ("b", "Bold", "check", t.get("b")),
                                    ("i", "Italic", "check", t.get("i")),
                                    ("align", "Lines", "choice", t.get("align", "left"), [("left", "Left"), ("center", "Center"), ("right", "Right")])])
        c = color_row(f)
        v = f.run()
        if v and v["text"].strip():
            self.place_text({**v, "font": v["font"] or default_font(), "color": c.color or "#000000"}, i, at)

    def place_text(self, t, i=None, at=None):
        s = self.session
        surf, pad = text_surface(t)
        check_size(surf.get_width(), surf.get_height())
        name = t["text"].strip().split("\n")[0][:24]
        if i is None:
            l = Layer(name, surf, round(at[0]) - pad, round(at[1]) - pad)
            l.text = t
            self.add_layer(l, "Add text")
        else:
            old = s.layers[i]
            s.change("Edit text", lambda: s.layers.__setitem__(i, old.clone(surf=surf, text=t, name=name, mask=None)))

    # -- moving
    def _move_begin(self, x, y):
        s = self.session
        if s.selection is not None:
            self._lift()
        l = s.layer
        self.drag = ["move", x, y, l.x, l.y]

    def _lift(self, cut=True):
        """Put the selected pixels on a layer of their own."""
        s = self.session
        l = s.layer
        sel = s.selection_for(l)
        part = px.copy(l.surf)
        cr = cairo.Context(part)
        cr.set_operator(cairo.OPERATOR_DEST_IN)
        cr.set_source_surface(sel, 0, 0)
        cr.paint()
        b = px.bounds(part)
        if b is None:
            raise core.OfficeError("The selection has no pixels on this layer.")
        small = px.new(b[2] - b[0], b[3] - b[1])
        cairo.Context(small).set_source_surface(part, -b[0], -b[1])
        c2 = cairo.Context(small)
        c2.set_source_surface(part, -b[0], -b[1])
        c2.paint()
        n = Layer("Moved part" if cut else l.name + " copy", small, l.x + b[0], l.y + b[1])
        n.blend, n.opacity = l.blend, l.opacity

        def go():
            if cut:
                rest = px.copy(l.surf)
                c = cairo.Context(rest)
                c.set_operator(cairo.OPERATOR_DEST_OUT)
                c.set_source_surface(sel, 0, 0)
                c.paint()
                s.layers[s.active] = l.clone(surf=rest, text=None)
            s.layers.insert(s.active + 1, n)
            s.active += 1
            s.selection = None
        s.change("Cut to new layer" if cut else "Copy to new layer", go)

    def _move_end(self, d):
        l = self.session.layer
        nx, ny = l.x, l.y
        if (nx, ny) == (d[3], d[4]):
            return
        l.x, l.y = d[3], d[4]
        i = self.session.active
        self.session.change("Move layer", lambda: self.session.layers.__setitem__(i, l.clone(x=nx, y=ny)))

    # -- crop
    def _crop_points(self):
        x0, y0, x1, y1 = self.crop
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        return [(x0, y0), (mx, y0), (x1, y0), (x1, my), (x1, y1), (mx, y1), (x0, y1), (x0, my)]

    def _crop_drag(self, d, x, y):
        s = self.session
        x0, y0, x1, y1 = d[4] if d[0] != "crop-new" else self._drag_box(d)
        if d[0] == "crop-move":
            dx, dy = max(-x0, min(s.w - x1, round(x - d[2]))), max(-y0, min(s.h - y1, round(y - d[3])))
            self.crop = [x0 + dx, y0 + dy, x1 + dx, y1 + dy]
        elif d[0] == "crop-size":
            i = d[1]
            if i in (0, 6, 7):
                x0 = max(0, min(x1 - 1, round(x)))
            if i in (2, 3, 4):
                x1 = min(s.w, max(x0 + 1, round(x)))
            if i in (0, 1, 2):
                y0 = max(0, min(y1 - 1, round(y)))
            if i in (4, 5, 6):
                y1 = min(s.h, max(y0 + 1, round(y)))
            self.crop = [x0, y0, x1, y1]

    def crop_to(self, box, label_="Crop"):
        s = self.session
        x0, y0, x1, y1 = box

        def go():
            s.layers = [l.clone(x=l.x - x0, y=l.y - y0) for l in s.layers]
            s.w, s.h, s.selection = x1 - x0, y1 - y0, None
        s.change(label_, go)
        self.fit = True
        self._fit()

    def cmd_crop_selection(self):
        b = self._sel_bounds() if self.session.selection is not None else None
        if not b:
            return message(self.win, "Nothing is selected", "Select an area first, or use the crop tool.")
        self.crop_to(b)

    # -- free transform
    TFH = [(0, 0), (.5, 0), (1, 0), (1, .5), (1, 1), (.5, 1), (0, 1), (0, .5)]

    def cmd_free_transform(self):
        if self.tf:
            return
        s = self.session
        if s.selection is not None:
            self._lift()
        l = s.layer
        b = px.bounds(l.surf)
        if b is None:
            return message(self.win, "This layer is empty", "Choose a layer with something on it.")
        self.tf = dict(layer=l, box=(l.x + b[0], l.y + b[1], l.x + b[2], l.y + b[3]), cx=l.x + (b[0] + b[2]) / 2, cy=l.y + (b[1] + b[3]) / 2,
                       sx=1.0, sy=1.0, rot=0.0)
        self._show_options()
        self.area.queue_draw()

    def _tf_matrix(self):
        t = self.tf
        x0, y0, x1, y1 = t["box"]
        m = cairo.Matrix()
        m.translate(t["cx"], t["cy"])
        m.rotate(t["rot"])
        m.scale(t["sx"], t["sy"])
        m.translate(-(x0 + x1) / 2, -(y0 + y1) / 2)
        return m

    def _tf_point(self, u, v):
        x0, y0, x1, y1 = self.tf["box"]
        return self._tf_matrix().transform_point(x0 + (x1 - x0) * u, y0 + (y1 - y0) * v)

    def _tf_press(self, x, y):
        t = self.tf
        pts = [self._tf_point(u, v) for u, v in self.TFH]
        i = min(range(8), key=lambda i: math.hypot(pts[i][0] - x, pts[i][1] - y))
        base = {k: t[k] for k in ("cx", "cy", "sx", "sy", "rot")}
        if math.hypot(pts[i][0] - x, pts[i][1] - y) * self.zoom < 10:
            u, v = self.TFH[i]
            self.drag = ["tf-scale", i, x, y, base, self._tf_point(1 - u, 1 - v)]
            return True
        inv = self._tf_matrix()
        inv.invert()
        px_, py_ = inv.transform_point(x, y)
        x0, y0, x1, y1 = t["box"]
        self.drag = ["tf-move" if x0 <= px_ <= x1 and y0 <= py_ <= y1 else "tf-rotate", 0, x, y, base]
        return True

    def _tf_drag(self, d, x, y, shift):
        t, b = self.tf, d[4]
        if d[0] == "tf-move":
            t["cx"], t["cy"] = b["cx"] + x - d[2], b["cy"] + y - d[3]
        elif d[0] == "tf-rotate":
            a = math.atan2(y - b["cy"], x - b["cx"]) - math.atan2(d[3] - b["cy"], d[2] - b["cx"]) + b["rot"]
            if shift:
                a = round(a / (math.pi / 12)) * math.pi / 12
            t["rot"] = a
        else:
            u, v = self.TFH[d[1]]
            fx_, fy_ = d[5]                          # the opposite handle stays put
            c, s = math.cos(-b["rot"]), math.sin(-b["rot"])
            dx, dy = x - fx_, y - fy_
            lx, ly = dx * c - dy * s, dx * s + dy * c
            w, h = t["box"][2] - t["box"][0], t["box"][3] - t["box"][1]
            sx, sy = b["sx"], b["sy"]
            if u != .5:
                sx = lx / (w * (1 if u else -1))
            if v != .5:
                sy = ly / (h * (1 if v else -1))
            if u != .5 and v != .5 and not shift:    # corners keep proportions
                k = max(abs(sx / b["sx"]), abs(sy / b["sy"]))
                sx, sy = math.copysign(abs(b["sx"]) * k, sx), math.copysign(abs(b["sy"]) * k, sy)
            sx = math.copysign(max(abs(sx), 1 / w), sx or 1)
            sy = math.copysign(max(abs(sy), 1 / h), sy or 1)
            t["sx"], t["sy"] = sx, sy
            t["cx"] = t["cy"] = 0.0
            q = self._tf_point(1 - u, 1 - v)
            t["cx"], t["cy"] = fx_ - q[0], fy_ - q[1]
        t["layer"].matrix = self._tf_matrix()
        self.session.damage()

    def apply_pending(self):
        if self.crop:
            box, self.crop = self.crop, None
            self.crop_to(box)
        if self.tf:
            t, m = self.tf, self._tf_matrix()
            l = t["layer"]
            self.tf, l.matrix = None, None
            if (t["sx"], t["sy"], t["rot"]) == (1, 1, 0) and m.xx == 1 and round(m.x0) == 0 and round(m.y0) == 0:
                self.session.damage()
            else:
                self.transform_layer(l, m, "Free transform")
        if hasattr(self, "options"):
            self._show_options()

    def cancel_pending(self):
        self.crop = None
        if self.tf:
            self.tf["layer"].matrix = None
            self.tf = None
            self.session.damage()
        self._show_options()
        self.area.queue_draw()

    def _warp(self, surf, x, y, m):
        """Draw surf (placed at x, y) through matrix m into a new tight surface."""
        w, h = surf.get_width(), surf.get_height()
        b = px.bounds(surf) or (0, 0, w, h)
        pts = [m.transform_point(x + a, y + c) for a, c in ((b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3]))]
        x0, y0 = math.floor(min(p[0] for p in pts) + 1e-6), math.floor(min(p[1] for p in pts) + 1e-6)
        x1, y1 = math.ceil(max(p[0] for p in pts) - 1e-6), math.ceil(max(p[1] for p in pts) - 1e-6)
        check_size(max(1, x1 - x0), max(1, y1 - y0))
        out = px.new(max(1, x1 - x0), max(1, y1 - y0), surf.get_format())
        cr = cairo.Context(out)
        cr.translate(-x0, -y0)
        cr.transform(m)
        cr.translate(x, y)
        cr.set_source_surface(surf, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BEST if w * h < 30e6 else cairo.FILTER_GOOD)
        cr.paint()
        return px.legal(out), x0, y0

    def transform_layer(self, l, m, label_):
        s = self.session
        i = s.layers.index(l)
        out, x, y = self._warp(l.surf, l.x, l.y, m)
        mask = None
        if l.mask:
            mask = px.new(out.get_width(), out.get_height(), cairo.FORMAT_A8)
            cr = cairo.Context(mask)
            cr.translate(-x, -y)
            cr.transform(m)
            cr.translate(l.x, l.y)
            cr.set_source_surface(l.mask, 0, 0)
            cr.paint()
        s.change(label_, lambda: s.layers.__setitem__(i, l.clone(surf=out, x=x, y=y, mask=mask, text=None)))

    # -- whole-image geometry
    def _all(self, label_, m, w, h):
        s = self.session
        check_size(w, h)

        def go():
            out = []
            for l in s.layers:
                surf, x, y = self._warp(l.surf, l.x, l.y, m)
                mask = None
                if l.mask:
                    mask = px.new(surf.get_width(), surf.get_height(), cairo.FORMAT_A8)
                    cr = cairo.Context(mask)
                    cr.translate(-x, -y)
                    cr.transform(m)
                    cr.translate(l.x, l.y)
                    cr.set_source_surface(l.mask, 0, 0)
                    cr.paint()
                out.append(l.clone(surf=surf, x=x, y=y, mask=mask, text=None))
            s.layers, s.w, s.h, s.selection = out, w, h, None
        s.change(label_, go)
        self.fit = True
        self._fit()

    def cmd_rotate_right(self):
        s = self.session
        self._all("Rotate", cairo.Matrix(0, 1, -1, 0, s.h, 0), s.h, s.w)

    def cmd_rotate_left(self):
        s = self.session
        self._all("Rotate", cairo.Matrix(0, -1, 1, 0, 0, s.w), s.h, s.w)

    def cmd_flip_h(self):
        s = self.session
        self._all("Flip", cairo.Matrix(-1, 0, 0, 1, s.w, 0), s.w, s.h)

    def cmd_flip_v(self):
        s = self.session
        self._all("Flip", cairo.Matrix(1, 0, 0, -1, 0, s.h), s.w, s.h)

    def cmd_image_size(self):
        s = self.session
        v = form(self.win, "Image size", [("w", "Width (px)", "int", s.w, (1, 20000)), ("h", "Height (px)", "int", s.h, (1, 20000)),
                                          ("keep", "Keep proportions (uses width)", "check", True), ("dpi", "Print resolution (dpi)", "int", s.dpi, (36, 1200))])
        if v:
            self.resize_image(v["w"], max(1, round(v["w"] * s.h / s.w)) if v["keep"] else v["h"], v["dpi"])

    def resize_image(self, w, h, dpi=None):
        s = self.session
        check_size(w, h)
        kx, ky = w / s.w, h / s.h

        def go():
            out = []
            for l in s.layers:
                nw, nh = max(1, round(l.surf.get_width() * kx)), max(1, round(l.surf.get_height() * ky))
                out.append(l.clone(surf=px.resize(l.surf, nw, nh), mask=px.resize(l.mask, nw, nh) if l.mask else None, text=None,
                                   x=round(l.x * kx), y=round(l.y * ky)))
            s.layers, s.w, s.h, s.selection = out, w, h, None
            s.dpi = dpi or s.dpi
        s.change("Image size", go)
        self.fit = True
        self._fit()

    def cmd_canvas_size(self):
        s = self.session
        v = form(self.win, "Canvas size", [("w", "Width (px)", "int", s.w, (1, 20000)), ("h", "Height (px)", "int", s.h, (1, 20000)),
                                           ("at", "Keep picture at", "choice", "c", [("c", "Center"), ("tl", "Top left"), ("t", "Top"), ("l", "Left"),
                                                                                    ("br", "Bottom right"), ("b", "Bottom"), ("r", "Right")])])
        if v:
            check_size(v["w"], v["h"])
            a = v["at"]
            x = 0 if a in ("tl", "l") else v["w"] - s.w if a in ("br", "r") else (v["w"] - s.w) // 2
            y = 0 if a in ("tl", "t") else v["h"] - s.h if a in ("br", "b") else (v["h"] - s.h) // 2
            self.crop_to((-x, -y, v["w"] - x, v["h"] - y), "Canvas size")

    # -- layers
    def add_layer(self, l, label_):
        s = self.session

        def go():
            s.layers.insert(s.active + 1, l)
            s.active += 1
        s.change(label_, go)

    def cmd_new_layer(self):
        n = sum(1 for l in self.session.layers if l.name.startswith("Layer ")) + 1
        self.add_layer(Layer(f"Layer {n}", px.new(self.session.w, self.session.h)), "New layer")

    def cmd_insert_image(self):
        path = self.win.choose_open("Place picture", [("Pictures", ["*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp", "*.gif", "*.tif", "*.tiff"])])
        if path:
            try:
                with open(path, "rb") as f:
                    self.place_picture(surface_from_bytes(f.read()), path.rsplit("/", 1)[-1])
            except OSError as e:
                message(self.win, "That picture could not be opened", str(e))

    def place_picture(self, surf, name):
        s = self.session
        k = min(1.0, s.w / surf.get_width(), s.h / surf.get_height())
        if k < 1:
            surf = px.resize(surf, max(1, round(surf.get_width() * k)), max(1, round(surf.get_height() * k)))
        self.add_layer(Layer(name[:40], surf, (s.w - surf.get_width()) // 2, (s.h - surf.get_height()) // 2), "Place picture")

    def cmd_layer_duplicate(self):
        s = self.session
        if s.selection is not None:
            return self._lift(cut=False)
        l = s.layer
        self.add_layer(l.clone(id=core.new_id(), name=l.name + " copy", surf=px.copy(l.surf), mask=px.copy(l.mask) if l.mask else None), "Duplicate layer")

    def cmd_layer_delete(self):
        s = self.session
        if len(s.layers) == 1:
            return message(self.win, "An image needs at least one layer")

        def go():
            del s.layers[s.active]
            s.active = max(0, s.active - 1)
        s.change("Delete layer", go)

    def _layer_move(self, d):
        s = self.session
        i = s.active
        if 0 <= i + d < len(s.layers):
            def go():
                s.layers[i], s.layers[i + d] = s.layers[i + d], s.layers[i]
                s.active = i + d
            s.change("Move layer", go)

    def cmd_layer_up(self):
        self._layer_move(1)

    def cmd_layer_down(self):
        self._layer_move(-1)

    def cmd_layer_options(self):
        l = self.session.layer
        v = form(self.win, "Layer", [("name", "Name", "entry", l.name), ("opacity", "Opacity (%)", "int", round(l.opacity * 100), (0, 100)),
                                     ("blend", "Blend mode", "choice", l.blend, [(k, n) for k, n, _ in BLENDS])])
        if v:
            self._set_layer(name=v["name"].strip() or l.name, opacity=v["opacity"] / 100, blend=v["blend"])

    def _merge(self, layers, name):
        s = self.session
        x0, y0 = min(l.rect[0] for l in layers), min(l.rect[1] for l in layers)
        x1, y1 = max(l.rect[2] for l in layers), max(l.rect[3] for l in layers)
        out = px.new(x1 - x0, y1 - y0)
        cr = cairo.Context(out)
        cr.translate(-x0, -y0)
        for k, l in enumerate(layers):
            if l.visible:
                s.paint_layer(cr, l, cairo.OPERATOR_OVER if k == 0 else None)
        return Layer(name, out, x0, y0)

    def cmd_merge_down(self):
        s = self.session
        i = s.active
        if i == 0:
            return message(self.win, "There is no layer below this one")
        n = self._merge(s.layers[i - 1:i + 1], s.layers[i - 1].name)
        n.blend = s.layers[i - 1].blend

        def go():
            s.layers[i - 1:i + 1] = [n]
            s.active = i - 1
        s.change("Merge down", go)

    def cmd_flatten(self):
        s = self.session

        def go():
            s.layers, s.active = [Layer("Background", s.flat())], 0
        s.change("Flatten", go)

    # -- masks
    def cmd_mask_add(self):
        s = self.session
        l = s.layer
        if l.mask is not None:
            return message(self.win, "This layer already has a mask", "Use Layer, Edit Mask or Layer to paint on it.")

        def go():
            n = l.clone()
            s.cover_canvas(n)
            m = s.selection_for(n)
            if m is None:
                m = px.new(n.surf.get_width(), n.surf.get_height(), cairo.FORMAT_A8)
                cairo.Context(m).paint()
            n.mask = m
            s.layers[s.active] = n
            s.selection = None
        self.mask_mode = True
        s.change("Add mask", go)
        self.mask_mode = True
        self._reset()

    def cmd_mask_edit(self):
        if self.session.layer.mask is None:
            return self.cmd_mask_add()
        self.mask_mode = not self.mask_mode
        self._reset()

    def cmd_mask_apply(self):
        s, l = self.session, self.session.layer
        if l.mask is None:
            return message(self.win, "This layer has no mask")
        out = px.copy(l.surf)
        cr = cairo.Context(out)
        cr.set_operator(cairo.OPERATOR_DEST_IN)
        cr.set_source_surface(l.mask, 0, 0)
        cr.paint()
        s.change("Apply mask", lambda: s.layers.__setitem__(s.active, l.clone(surf=out, mask=None, text=None)))

    def cmd_mask_delete(self):
        s, l = self.session, self.session.layer
        if l.mask is not None:
            s.change("Delete mask", lambda: s.layers.__setitem__(s.active, l.clone(mask=None)))

    # -- selection commands
    def cmd_select_all(self):
        self.select_shape("rect", (0, 0, self.session.w, self.session.h))

    def cmd_deselect(self):
        self.session.set_selection(None, "Deselect")

    def cmd_invert_selection(self):
        s = self.session
        m = px.new(s.w, s.h, cairo.FORMAT_A8)
        if s.selection is None:
            px.view(m)[...] = 255
        else:
            px.view(m)[...] = 255 - px.view(s.selection)
        m.mark_dirty()
        s.set_selection(m, "Invert selection")

    def _need_selection(self):
        if self.session.selection is None:
            message(self.win, "Nothing is selected", "Make a selection first.")
            return False
        return True

    def cmd_feather(self):
        if self._need_selection():
            v = form(self.win, "Feather selection", [("r", "Radius (px)", "float", 8, (.5, 250, 1))])
            if v:
                self.session.set_selection(px.gaussian(self.session.selection, v["r"]), "Feather")

    def cmd_grow(self):
        if self._need_selection():
            v = form(self.win, "Grow or shrink selection", [("n", "Pixels (negative shrinks)", "int", 5, (-200, 200))])
            if v:
                self.session.set_selection(px.grow(self.session.selection, v["n"]), "Grow selection")

    def cmd_fill_selection(self):
        c, a = rgb(self.fg), self.flow

        def draw(cr):
            cr.set_source_rgba(*c, a)
            cr.paint()
        self._paint_layer("Fill", draw)

    def cmd_clear(self):
        s, l = self.session, self.session.layer
        sel = s.selection_for(l)
        out = px.copy(l.surf)
        cr = cairo.Context(out)
        cr.set_operator(cairo.OPERATOR_DEST_OUT)
        if sel is not None:
            cr.set_source_surface(sel, 0, 0)
        cr.paint()
        s.change("Clear", lambda: s.layers.__setitem__(s.active, l.clone(surf=out, text=None)))

    # -- clipboard
    def cmd_copy(self):
        s, l = self.session, self.session.layer
        part = px.copy(l.surf)
        sel = s.selection_for(l)
        if sel is not None:
            cr = cairo.Context(part)
            cr.set_operator(cairo.OPERATOR_DEST_IN)
            cr.set_source_surface(sel, 0, 0)
            cr.paint()
        b = px.bounds(part)
        if b is None:
            raise core.OfficeError("There is nothing to copy here on the active layer.")
        pb = Gdk.pixbuf_get_from_surface(part, *b[:2], b[2] - b[0], b[3] - b[1])
        self.app.image_clip = (pb.get_width(), pb.get_height(), l.x + b[0], l.y + b[1])
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        cb.set_image(pb)
        cb.store()

    def cmd_cut(self):
        self.cmd_copy()
        self.cmd_clear()

    def cmd_paste(self):
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        pb = cb.wait_for_image()
        if pb is None:
            return message(self.win, "No picture on the clipboard", "Copy a picture first.")
        ok, data = pb.save_to_bufferv("png", ["compression"], ["1"])
        surf = surface_from_bytes(bytes(data))
        clip = getattr(self.app, "image_clip", None)
        s = self.session
        if clip and clip[:2] == (surf.get_width(), surf.get_height()):
            x, y = clip[2:]
            if x >= s.w or y >= s.h:
                x = y = 0
        else:
            x, y = (s.w - surf.get_width()) // 2, (s.h - surf.get_height()) // 2
        self.add_layer(Layer("Pasted", surf, x, y), "Paste")

    # -- adjustments with live preview
    def _adjust(self, title, fn, fields, params=None):
        """Preview on a reduced copy while the dialog is open, then run once on the real pixels."""
        self.apply_pending()
        s, l = self.session, self.session.layer
        small, k = l.surf, 1
        while small.get_width() * small.get_height() > 1_200_000:
            small, k = px.halve(small), k * 2
        sel = s.selection_for(l)
        for _ in range(int(math.log2(k))):
            sel = px.halve(sel) if sel is not None else None
        pending = [0]

        def show(v):
            pending[0] = 0
            out = fn(small, v, 1 / k)
            if sel is not None:
                out = px.mix(small, out, sel)
            l.proxy = (out, k)
            s.damage()
            return False

        def changed(v):
            if pending[0]:
                GLib.source_remove(pending[0])
            pending[0] = GLib.timeout_add(40, show, v)
        f = Form(self.win, title, fields, "Apply", on_change=changed)
        show(f.values())
        v = f.run()
        if pending[0]:
            GLib.source_remove(pending[0])
        l.proxy = None
        if v is None:
            s.damage()
        else:
            s.apply(title, fn, v)

    def cmd_bright_contrast(self):
        self._adjust("Brightness and contrast", px.bright_contrast, [("brightness", "Brightness", "scale", 0, (-100, 100)),
                                                                     ("contrast", "Contrast", "scale", 0, (-100, 99))])

    def cmd_levels(self):
        self._adjust("Levels", px.levels, [("black", "Black point", "scale", 0, (0, 253)), ("gamma", "Midtones", "scale", 1.0, (.1, 4, .01)),
                                           ("white", "White point", "scale", 255, (2, 255)), ("out_black", "Output black", "scale", 0, (0, 255)),
                                           ("out_white", "Output white", "scale", 255, (0, 255))])

    def cmd_exposure(self):
        self._adjust("Exposure", px.exposure, [("ev", "Exposure (stops)", "scale", 0, (-4, 4, .05)), ("offset", "Offset", "scale", 0, (-20, 20, .5))])

    def cmd_hue_sat(self):
        self._adjust("Hue and saturation", px.hue_sat, [("hue", "Hue", "scale", 0, (-180, 180)), ("saturation", "Saturation", "scale", 0, (-100, 100)),
                                                        ("lightness", "Lightness", "scale", 0, (-100, 100))])

    def cmd_color_balance(self):
        self._adjust("Color balance", px.color_balance, [("r", "Cyan to red", "scale", 0, (-100, 100)), ("g", "Magenta to green", "scale", 0, (-100, 100)),
                                                         ("b", "Yellow to blue", "scale", 0, (-100, 100))])

    def cmd_posterize(self):
        self._adjust("Posterize", px.posterize, [("levels", "Levels", "scale", 5, (2, 32))])

    def cmd_threshold(self):
        self._adjust("Threshold", px.threshold, [("level", "Level", "scale", 128, (0, 255))])

    def cmd_blur(self):
        self._adjust("Gaussian blur", px.blur, [("radius", "Radius (px)", "scale", 4, (.5, 200, .5))])

    def cmd_sharpen(self):
        self._adjust("Sharpen", px.sharpen, [("amount", "Amount (%)", "scale", 80, (0, 400)), ("radius", "Radius (px)", "scale", 1.2, (.3, 20, .1))])

    def cmd_noise(self):
        self._adjust("Add noise", px.noise, [("amount", "Amount", "scale", 10, (0, 100)), ("mono", "Grey noise", "check", False)])

    def cmd_pixelate(self):
        self._adjust("Pixelate", px.pixelate, [("size", "Block size (px)", "scale", 16, (2, 200))])

    def cmd_vignette(self):
        self._adjust("Vignette", px.vignette, [("amount", "Amount", "scale", 50, (0, 100))])

    def cmd_black_white(self):
        self.session.apply("Black and white", px.black_white)

    def cmd_sepia(self):
        self.session.apply("Sepia", px.sepia)

    def cmd_invert_colors(self):
        self.session.apply("Invert colors", px.invert)

    def cmd_median(self):
        self.session.apply("Reduce noise", px.median)

    def cmd_edges(self):
        self.session.apply("Find edges", px.edges)

    def cmd_emboss(self):
        self.session.apply("Emboss", px.emboss)

    # -- keyboard
    def _key(self, w, e):
        k = Gdk.keyval_name(e.keyval) or ""
        if e.state & (CTRL | ALT):
            return False
        d = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.get(k)
        n = 10 if e.state & SHIFT else 1
        if k == "space":
            self.space = True
            self._cur = None
        elif k in ("Return", "KP_Enter"):
            self.apply_pending()
        elif k == "Escape":
            if self.crop or self.tf:
                self.cancel_pending()
            else:
                self.drag = None
                self.cmd_deselect()
        elif self.tf and d:
            self.tf["cx"] += d[0] * n
            self.tf["cy"] += d[1] * n
            self.tf["layer"].matrix = self._tf_matrix()
            self.session.damage()
        elif d and self.tool_name == "move":
            l = self.session.layer
            i = self.session.active
            self.session.change("Nudge", lambda: self.session.layers.__setitem__(i, l.clone(x=l.x + d[0] * n, y=l.y + d[1] * n)), "nudge" + l.id)
        elif k in ("Delete", "BackSpace"):
            self.cmd_clear()
        elif k in ("bracketleft", "bracketright"):
            self.size_scale.set_value(self.size * (1.2 if k == "bracketright" else 1 / 1.2) + (1 if k == "bracketright" else -1))
        elif k in ("x", "X"):
            self.fg, self.bg = self.bg, self.fg
            self.fg_btn.set_color(self.fg)
            self.bg_btn.set_color(self.bg)
        else:
            t = next((n for n, _, key in TOOLS if key == k), None)
            if not t:
                return False
            self.set_tool(t)
        self.area.queue_draw()
        return True

    def _key_up(self, w, e):
        if Gdk.keyval_name(e.keyval) == "space":
            self.space = False
            self._cur = None
        return False

    # -- view
    def cmd_zoom_in(self):
        self.set_zoom(self.zoom * 1.25)

    def cmd_zoom_out(self):
        self.set_zoom(self.zoom / 1.25)

    def cmd_zoom_reset(self):
        self.set_zoom(1.0)

    def cmd_zoom_fit(self):
        self.fit = True
        self._fit()
        self.area.queue_draw()

    def cmd_undo(self):
        if self.tf or self.crop:
            return self.cancel_pending()
        self.session.undo.undo()

    def cmd_redo(self):
        self.session.undo.redo()

    def closed(self):
        self.gone = True
        GLib.source_remove(self._timer)


