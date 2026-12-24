"""Presentations editor view and full-screen slideshow."""
import math
import time

import cairo
from gi.repository import Gdk, GLib, Gtk

from . import core, icons, textmodel as tm
from .editor import EditorView, form
from .slides import LAYOUTS, SIZES, THEMES, layout_objects, new_slide, obj_from_json, obj_to_json, text_object
from .textctl import TextController
from .textlayout import families, load_pixbuf, simple_layout, size_of, PangoCairo
from .widgets import Canvas, css, label, message, section

PAD = 26
CTRL, SHIFT = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK
_clip = {}
HANDLES = [(0, 0), (.5, 0), (1, 0), (1, .5), (1, 1), (.5, 1), (0, 1), (0, .5)]
CURSORS = ["nw-resize", "n-resize", "ne-resize", "e-resize", "se-resize", "s-resize", "sw-resize", "w-resize"]


class BoxHost:
    """Lets the shared text controller edit the text of one slide object."""

    def __init__(self, view, oid):
        self.view, self.oid, self.session = view, oid, view.session

    @property
    def obj(self):
        return next((o for o in self.session.slide["objects"] if o["id"] == self.oid), None)

    @property
    def blocks(self):
        o = self.obj
        return o["paras"] if o else (tm.Para(),)

    @property
    def frags(self):
        return self.session.text_of(self.obj)

    @property
    def look(self):
        return self.frags.look

    @property
    def media(self):
        return self.session.media

    def page_lines(self):
        return 5

    def open_link(self, url):
        self.view.open_link(url)

    def commit(self, blocks, label, merge, before, after):
        blocks = tuple(b for b in blocks if isinstance(b, tm.Para)) or (tm.Para(),)
        o = {**self.obj, "paras": blocks}
        if o["type"] == "text" and not o.get("role"):       # a free text box grows with its text
            from .slides import BoxText, MARGIN
            o["h"] = max(24.0, BoxText(o, self.session.colors, self.session.font).height + 2 * MARGIN)

        def restore(which):
            t = self.view.text
            if t and self.view.host and self.view.host.oid == self.oid and self.obj:
                t.restore((before, after)[which])
        self.view.replace({self.oid: o}, label, merge and merge + self.oid, restore)
        self.view.text and self.view.text.fix()
        self.refresh(True)

    def refresh(self, reveal=False):
        self.view.refresh(sync=reveal)


class SlideView(EditorView):
    icon = "textbox"

    def __init__(self, app, window, session):
        super().__init__(app, window, session)
        self.zoom, self.fit = 1.0, True
        self.sel = []                       # ids of selected objects, last one is primary
        self.text = self.host = None
        self.drag = None
        self.preview = None                 # objects as they look mid-drag
        self.guides = []
        self.insert = None
        self.thumbs = {}
        self._toolbar()
        body = Gtk.Paned()
        self.pack_start(body, True, True, 0)
        self.list = Canvas(self._paint_list)
        self.list.set_size_request(190, -1)
        self.list.hbar.set_no_show_all(True)
        css(self.list, "panel")
        body.pack1(self.list, False, False)
        body.set_position(200)
        right = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        body.pack2(right, True, False)
        self.canvas = Canvas(self.paint)
        self.area = self.canvas.area
        right.pack1(self.canvas, True, False)
        nb = css(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "panel")
        head = section("Speaker notes")
        head.set_margin_start(10)
        nb.pack_start(head, False, False, 6)
        sw = Gtk.ScrolledWindow(min_content_height=60)
        self.notes = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=8, right_margin=8, top_margin=4)
        self.notes.get_accessible().set_name("Speaker notes")
        self.notes.get_buffer().connect("changed", self._notes_changed)
        sw.add(self.notes)
        nb.pack_start(sw, True, True, 0)
        right.pack2(nb, False, True)
        a = self.area
        a.connect("key-press-event", self._key)
        a.connect("key-release-event", lambda _, e: self.text.im.filter_keypress(e) if self.text else False)
        a.connect("button-press-event", self._press)
        a.connect("motion-notify-event", self._motion)
        a.connect("button-release-event", self._release)
        a.connect("focus-in-event", lambda *_: self.text and self.text.focus(True))
        a.connect("focus-out-event", lambda *_: self.text and self.text.focus(False))
        a.connect("size-allocate", lambda *_: self.fit and GLib.idle_add(self._fit))
        self.canvas.on_zoom = lambda d, x, y: self.set_zoom(self.zoom * (1.1 if d > 0 else 1 / 1.1))
        l = self.list.area
        l.connect("button-press-event", self._list_press)
        l.connect("motion-notify-event", self._list_motion)
        l.connect("button-release-event", self._list_release)
        l.connect("key-press-event", self._list_key)
        self.list_drag = None
        session.on_reset = self._reset
        self._load_notes()
        self._list_size()
        self._sync_toolbar()

    # -- toolbar
    def _toolbar(self):
        self.add_common()
        self.tool("add", "New slide (Ctrl+M)", "new-slide")
        self.tool("play", "Start slideshow (F5)", "slideshow")
        self.sep()
        self.font_controls(self._set_font, self._set_size, 125)
        for i, t, n in (("bold", "Bold (Ctrl+B)", "bold"), ("italic", "Italic (Ctrl+I)", "italic"),
                        ("underline", "Underline (Ctrl+U)", "underline")):
            self.tool(i, t, n, True)
        self.fg = self.color_button("A", "Text color", lambda c: self._text_style({"color": c}))
        self.fill = self.color_button("bucket", "Fill color", lambda c: self.set_props({"fill": c}, "Fill"))
        self.line = self.color_button("O", "Outline color", lambda c: self.set_props({"stroke": c}, "Outline"))
        self.sep()
        for i, t, n in (("left", "Align left", "align-left"), ("center", "Center", "align-center"), ("right", "Align right", "align-right"),
                        ("bullets", "Bulleted list", "bullets")):
            self.tool(i, t, n, True)
        self.sep()
        for i, t, n in (("textbox", "Text box", "insert-textbox"), ("image", "Insert picture", "insert-image"),
                        ("rect", "Rectangle", "shape-rect"), ("round", "Rounded rectangle", "shape-round"), ("ellipse", "Ellipse", "shape-ellipse"),
                        ("triangle", "Triangle", "shape-triangle"), ("star", "Star", "shape-star"), ("line", "Line", "shape-line"),
                        ("arrow", "Arrow", "shape-arrow")):
            self.tool(i, t, n)
        self.sep()
        for i, t, n in (("front", "Bring forward", "bring-forward"), ("back", "Send backward", "send-backward")):
            self.tool(i, t, n)

    # -- state
    @property
    def slide(self):
        return self.session.slide

    def objects(self):
        return self.preview if self.preview is not None else self.slide["objects"]

    def selected(self):
        return [o for o in self.slide["objects"] if o["id"] in self.sel]

    def replace(self, changes, label, merge=None, restore=None):
        obs = tuple(changes.get(o["id"], o) for o in self.slide["objects"])
        self.session.set_slide(self.session.current, {"objects": tuple(o for o in obs if o)}, label, merge, restore)
        self.refresh()

    def set_props(self, props, label):
        if self.selected():
            self.replace({o["id"]: {**o, **props} for o in self.selected() if o["type"] != "image"}, label)

    def _reset(self):
        """After undo, redo or a deck change."""
        self.thumbs.clear()
        ids = {o["id"] for o in self.slide["objects"]}
        self.sel = [i for i in self.sel if i in ids]
        if self.host and not self.host.obj:
            self.end_text()
        self._load_notes()
        self._list_size()
        self._fit() if self.fit else self._size()
        self.refresh()

    def focus_canvas(self):
        self.area.grab_focus()

    def refresh(self, sync=True):
        if sync:
            self._sync_toolbar()
            self.win.sync_state()
            self.list.area.queue_draw()
        self.area.queue_draw()

    def _sync_toolbar(self):
        o = self.selected()[-1] if self.selected() else None
        t = self.text
        if t and self.host.obj:
            eff = t.effective
            for n, k in (("bold", "b"), ("italic", "i"), ("underline", "u")):
                self.set_toggle(n, eff(k))
            self.show_font(eff("font") or self.host.look.font, eff("size"))
            para = tm.get(t.blocks, t.caret[0])
            self.fg.set_color(eff("color"))
        elif o and o.get("paras"):
            para = o["paras"][0]
            st = para.runs[0][1] if para.runs else {}
            for n, k in (("bold", "b"), ("italic", "i"), ("underline", "u")):
                self.set_toggle(n, st.get(k, k == "b" and o.get("bold")))
            self.show_font(st.get("font") or o.get("font") or self.session.font, st.get("size", o.get("size")))
            self.fg.set_color(st.get("color"))
        else:
            para = None
            self.show_font(self.session.font, None)
        for a in ("left", "center", "right"):
            self.set_toggle("align-" + a, para is not None and para.attrs.get("align", "left") == a)
        self.set_toggle("bullets", para is not None and para.attrs.get("list") == "bullet")
        c = self.session.colors
        self.fill.set_color(o and c.get(o.get("fill"), o.get("fill")))
        self.line.set_color(o and c.get(o.get("stroke"), o.get("stroke")))

    def status(self):
        s = f"Slide {self.session.current + 1} of {len(self.session.slides)}    {self.session.theme} theme    {round(self.zoom * 100)}%"
        return s + ("    Drag on the slide to draw" if self.insert else "")

    # -- geometry
    def _size(self):
        s = self.session
        self.canvas.set_size(s.w * self.zoom + 2 * PAD, s.h * self.zoom + 2 * PAD)

    def _fit(self):
        vw, vh = self.canvas.view
        if vw > 60 and vh > 60:
            self.zoom = max(.15, min((vw - 2 * PAD) / self.session.w, (vh - 2 * PAD) / self.session.h))
            self._size()
        return False

    def set_zoom(self, z):
        self.fit = False
        self.zoom = max(.2, min(6, z))
        self._size()
        self.refresh()

    def _origin(self):
        vw, vh = self.canvas.view
        s, z = self.session, self.zoom
        return max(PAD, (vw - s.w * z) / 2) - self.canvas.sx, max(PAD, (vh - s.h * z) / 2) - self.canvas.sy

    def to_slide(self, x, y):
        ox, oy = self._origin()
        return (x - ox) / self.zoom, (y - oy) / self.zoom

    @staticmethod
    def local(o, x, y, back=False):
        """Point into (or out of) the object's unrotated frame."""
        a = math.radians(o.get("rot", 0)) * (1 if back else -1)
        cx, cy = o["x"] + o["w"] / 2, o["y"] + o["h"] / 2
        dx, dy = x - cx, y - cy
        return cx + dx * math.cos(a) - dy * math.sin(a), cy + dx * math.sin(a) + dy * math.cos(a)

    def hit(self, x, y):
        for o in reversed(self.slide["objects"]):
            lx, ly = self.local(o, x, y)
            m = 5 / self.zoom
            if o["type"] in ("line", "arrow"):
                ya, yb = (o["y"] + o["h"], o["y"]) if o.get("flip") else (o["y"], o["y"] + o["h"])
                dx, dy = o["w"], yb - ya
                t = max(0, min(1, ((lx - o["x"]) * dx + (ly - ya) * dy) / ((dx * dx + dy * dy) or 1)))
                if math.hypot(lx - o["x"] - t * dx, ly - ya - t * dy) < m + o.get("sw", 1.5):
                    return o
            elif o["x"] - m <= lx <= o["x"] + o["w"] + m and o["y"] - m <= ly <= o["y"] + o["h"] + m:
                return o
        return None

    # -- drawing
    def paint(self, cr, w, h):
        cr.set_source_rgb(.702, .725, .737)
        cr.paint()
        ox, oy = self._origin()
        s, z = self.session, self.zoom
        cr.set_source_rgba(.1, .15, .2, .25)
        cr.rectangle(ox + 3, oy + 4, s.w * z, s.h * z)
        cr.fill()
        cr.translate(round(ox), round(oy))
        cr.scale(z, z)
        s.draw_slide(cr, {**self.slide, "objects": self.objects()}, prompts=not self.host)
        if self.host and self.host.obj:
            o = self.host.obj
            cr.save()
            if o.get("rot"):
                cx, cy = o["x"] + o["w"] / 2, o["y"] + o["h"] / 2
                cr.translate(cx, cy)
                cr.rotate(math.radians(o["rot"]))
                cr.translate(-cx, -cy)
            cr.set_source_rgb(*icons.ACCENT)
            cr.set_line_width(1 / z)
            cr.set_dash([4 / z, 3 / z])
            cr.rectangle(o["x"], o["y"], o["w"], o["h"])
            cr.stroke()
            cr.set_dash([])
            self.text.draw_selection(cr, 0)
            if self.area.has_focus():
                self.text.draw_caret(cr, 0, z)
            cr.restore()
        else:
            for o in self.objects():
                if o["id"] in self.sel:
                    self._paint_frame(cr, o, len(self.sel) == 1)
        cr.set_source_rgb(.93, .35, .1)
        cr.set_line_width(1 / z)
        for ax, p in self.guides:
            cr.move_to(*((p, 0) if ax == "x" else (0, p)))
            cr.line_to(*((p, s.h) if ax == "x" else (s.w, p)))
        cr.stroke()
        if self.drag and self.drag[0] in ("marquee", "draw"):
            _, x0, y0, x1, y1 = self.drag[:5]
            cr.set_dash([4 / z, 3 / z])
            cr.set_source_rgb(*icons.ACCENT)
            cr.rectangle(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
            cr.stroke()

    def _paint_frame(self, cr, o, handles):
        z = self.zoom
        cr.save()
        cx, cy = o["x"] + o["w"] / 2, o["y"] + o["h"] / 2
        cr.translate(cx, cy)
        cr.rotate(math.radians(o.get("rot", 0)))
        cr.translate(-cx, -cy)
        cr.set_source_rgb(*icons.ACCENT)
        cr.set_line_width(1.3 / z)
        cr.rectangle(o["x"], o["y"], o["w"], o["h"])
        cr.stroke()
        if handles:
            cr.move_to(cx, o["y"])
            cr.line_to(cx, o["y"] - 20 / z)
            cr.stroke()
            for hx, hy in HANDLES:
                r = 4 / z
                cr.rectangle(o["x"] + hx * o["w"] - r, o["y"] + hy * o["h"] - r, 2 * r, 2 * r)
                cr.set_source_rgb(1, 1, 1)
                cr.fill_preserve()
                cr.set_source_rgb(*icons.ACCENT)
                cr.stroke()
            cr.arc(cx, o["y"] - 20 / z, 4.5 / z, 0, 7)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(*icons.ACCENT)
            cr.stroke()
        cr.restore()

    # -- pointer
    def _handle_at(self, x, y):
        if len(self.sel) != 1 or self.host:
            return None
        o = self.selected()[0]
        lx, ly = self.local(o, x, y)
        m = 7 / self.zoom
        if math.hypot(lx - o["x"] - o["w"] / 2, ly - o["y"] + 20 / self.zoom) < m:
            return "rotate"
        for i, (hx, hy) in enumerate(HANDLES):
            if abs(lx - o["x"] - hx * o["w"]) < m and abs(ly - o["y"] - hy * o["h"]) < m:
                return i
        return None

    def _press(self, w, e):
        w.grab_focus()
        x, y = self.to_slide(e.x, e.y)
        double = e.type == Gdk.EventType._2BUTTON_PRESS
        if self.insert and e.button == 1:
            self.drag = ["draw", x, y, x, y]
            return True
        if self.host:
            o = self.host.obj
            lx, ly = self.local(o, x, y)
            if o["x"] <= lx <= o["x"] + o["w"] and o["y"] <= ly <= o["y"] + o["h"]:
                if e.button == 3:
                    self.win.popup_context(self, e)
                else:
                    self.text.press(0, lx, ly, e)
                return True
            self.end_text()
        if e.type == Gdk.EventType._3BUTTON_PRESS:
            return True
        h = self._handle_at(x, y)
        if h is not None and e.button == 1:
            self.drag = ["rotate" if h == "rotate" else "resize", x, y, self.selected()[0], h]
            return True
        o = self.hit(x, y)
        if e.button == 3:
            if o and o["id"] not in self.sel:
                self.sel = [o["id"]]
                self.refresh()
            self.win.popup_context(self, e)
            return True
        if o is None:
            if not e.state & SHIFT:
                self.sel = []
            self.drag = ["marquee", x, y, x, y]
        elif e.state & SHIFT:
            self.sel = [i for i in self.sel if i != o["id"]] if o["id"] in self.sel else self.sel + [o["id"]]
        else:
            empty_role = o.get("prompt") and not any(len(p) for p in o["paras"])
            if (double or empty_role) and o.get("paras") is not None and o["type"] not in ("line", "arrow"):
                self.start_text(o["id"])
                lx, ly = self.local(o, x, y)
                self.text.press(0, lx, ly, e)
                return True
            if o["id"] not in self.sel:
                self.sel = [o["id"]]
            self.drag = ["move", x, y, {q["id"]: q for q in self.selected()}, False]
        self.refresh()
        return True

    def _motion(self, w, e):
        x, y = self.to_slide(e.x, e.y)
        d = self.drag
        if self.text and self.text.drag:
            self.text.motion(0, *self.local(self.host.obj, x, y))
            return True
        if not d:
            h = self._handle_at(x, y)
            name = "crosshair" if self.insert or h == "rotate" else CURSORS[h] if h is not None else "text" if self.host else \
                "move" if self.hit(x, y) else "default"
            if name != getattr(self, "_cur", None):
                self._cur = name
                w.get_window().set_cursor(Gdk.Cursor.new_from_name(w.get_display(), name))
            return False
        if d[0] in ("marquee", "draw"):
            if d[0] == "draw" and e.state & SHIFT and self.insert not in ("line", "arrow"):
                n = max(abs(x - d[1]), abs(y - d[2]))
                x, y = d[1] + math.copysign(n, x - d[1]), d[2] + math.copysign(n, y - d[2])
            d[3], d[4] = x, y
        elif d[0] == "move":
            dx, dy = x - d[1], y - d[2]
            if not d[4] and math.hypot(dx, dy) * self.zoom < 4:
                return True
            d[4] = True
            if e.state & SHIFT:
                dx, dy = (dx, 0) if abs(dx) > abs(dy) else (0, dy)
            dx, dy = self._snap(d[3], dx, dy, bool(e.state & CTRL))
            moved = {i: {**o, "x": o["x"] + dx, "y": o["y"] + dy} for i, o in d[3].items()}
            self.preview = tuple(moved.get(o["id"], o) for o in self.slide["objects"])
        elif d[0] == "resize":
            n = self._resized(d[3], d[4], x, y, bool(e.state & SHIFT))
            self.preview = tuple(n if o["id"] == n["id"] else o for o in self.slide["objects"])
        elif d[0] == "rotate":
            o = d[3]
            a = math.degrees(math.atan2(y - o["y"] - o["h"] / 2, x - o["x"] - o["w"] / 2)) + 90
            near = round(a / 15) * 15
            a = near if e.state & SHIFT or abs(a - near) < 3 and near % 90 == 0 else a
            n = {**o, "rot": round(a % 360, 1)}
            self.preview = tuple(n if q["id"] == n["id"] else q for q in self.slide["objects"])
        self.refresh(sync=False)
        return True

    def _snap(self, objs, dx, dy, off):
        self.guides = []
        if off:
            return dx, dy
        s = self.session
        x0 = min(o["x"] for o in objs.values()) + dx
        x1 = max(o["x"] + o["w"] for o in objs.values()) + dx
        y0 = min(o["y"] for o in objs.values()) + dy
        y1 = max(o["y"] + o["h"] for o in objs.values()) + dy
        xs, ys = [0, s.w / 2, s.w], [0, s.h / 2, s.h]
        for o in self.slide["objects"]:
            if o["id"] not in objs:
                xs += [o["x"], o["x"] + o["w"] / 2, o["x"] + o["w"]]
                ys += [o["y"], o["y"] + o["h"] / 2, o["y"] + o["h"]]
        tol = 6 / self.zoom
        for ax, lines, pts in (("x", xs, (x0, (x0 + x1) / 2, x1)), ("y", ys, (y0, (y0 + y1) / 2, y1))):
            best = min(((abs(l - p), l - p, l) for l in lines for p in pts), default=None)
            if best and best[0] < tol:
                self.guides.append((ax, best[2]))
                if ax == "x":
                    dx += best[1]
                else:
                    dy += best[1]
        return dx, dy

    def _resized(self, o, h, x, y, shift):
        hx, hy = HANDLES[h]
        lx, ly = self.local(o, x, y)
        x0, y0, x1, y1 = o["x"], o["y"], o["x"] + o["w"], o["y"] + o["h"]
        small = 0 if o["type"] in ("line", "arrow") else 8
        if hx == 0:
            x0 = min(lx, x1 - small)
        elif hx == 1:
            x1 = max(lx, x0 + small)
        if hy == 0:
            y0 = min(ly, y1 - small)
        elif hy == 1:
            y1 = max(ly, y0 + small)
        if h in (0, 2, 4, 6) and (o["type"] == "image") != shift and o["w"] and o["h"]:     # keep proportions
            k = max((x1 - x0) / o["w"], (y1 - y0) / o["h"])
            w, hh = o["w"] * k, o["h"] * k
            x0, x1 = (x1 - w, x1) if hx == 0 else (x0, x0 + w)
            y0, y1 = (y1 - hh, y1) if hy == 0 else (y0, y0 + hh)
        n = {**o, "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}
        if o.get("rot"):                     # keep the opposite edge where it was on screen
            px, py = (o["x"] + (1 - hx) * o["w"], o["y"] + (1 - hy) * o["h"])
            qx, qy = (n["x"] + (1 - hx) * n["w"], n["y"] + (1 - hy) * n["h"])
            a, b = self.local(o, px, py, True), self.local(n, qx, qy, True)
            n["x"] += a[0] - b[0]
            n["y"] += a[1] - b[1]
        return n

    def _release(self, w, e):
        if self.text:
            self.text.release()
        d, self.drag, self.guides = self.drag, None, []
        prev, self.preview = self.preview, None
        if not d:
            return False
        if d[0] == "draw":
            self._draw_done(*d[1:5])
        elif d[0] == "marquee":
            x0, x1 = sorted((d[1], d[3]))
            y0, y1 = sorted((d[2], d[4]))
            if x1 - x0 > 3 or y1 - y0 > 3:
                got = [o["id"] for o in self.slide["objects"] if o["x"] >= x0 and o["y"] >= y0 and o["x"] + o["w"] <= x1 and o["y"] + o["h"] <= y1]
                self.sel = self.sel + [i for i in got if i not in self.sel]
        elif prev is not None:
            self.replace({o["id"]: o for o in prev if o["id"] in self.sel},
                         {"move": "Move", "resize": "Resize", "rotate": "Rotate"}[d[0]])
        self.refresh()
        return True

    # -- text editing
    def start_text(self, oid):
        self.end_text()
        self.sel = [oid]
        self.host = BoxHost(self, oid)
        self.text = TextController(self.host, self.area)
        self.text.move(tm.end_pos(self.host.blocks))
        self.area.grab_focus()
        self.text.focus(True)

    def end_text(self):
        if self.text:
            o = self.host.obj
            self.text.focus(False)
            self.text.close()
            self.text = self.host = None
            if o and o["type"] == "text" and not o.get("role") and not any(len(p) for p in o["paras"]):
                self.replace({o["id"]: None}, "Remove empty text box")
                self.sel = []
        self.refresh()

    def ready_to_save(self):
        self.end_text()

    def _text_style(self, changes):
        if self.text:
            return self.text.set_style(changes)
        new = {}
        for o in self.selected():
            if o.get("paras"):
                b = o["paras"]
                n = {**o, "paras": tm.style_range(b, tm.start_pos(b), tm.end_pos(b), changes)}
                if "size" in changes:
                    n["size"] = changes["size"]
                new[o["id"]] = n
        if new:
            self.replace(new, "Format text")

    def _set_font(self, f):
        self._text_style({"font": f})

    def _set_size(self, s):
        self._text_style({"size": s})

    def _toggle(self, k):
        if self.text:
            return self.text.toggle(k)
        o = next((o for o in self.selected() if o.get("paras")), None)
        if o:
            st = o["paras"][0].runs[0][1] if o["paras"][0].runs else {}
            on = not st.get(k, k == "b" and o.get("bold"))
            self._text_style({k: on})

    def cmd_bold(self):
        self._toggle("b")

    def cmd_italic(self):
        self._toggle("i")

    def cmd_underline(self):
        self._toggle("u")

    def _para(self, changes):
        if self.text:
            return self.text.set_para(changes)
        new = {o["id"]: {**o, "paras": tuple(p.with_attrs(changes) for p in o["paras"])} for o in self.selected() if o.get("paras")}
        if new:
            self.replace(new, "Format paragraph")

    def cmd_align_left(self):
        self._para({"align": None})

    def cmd_align_center(self):
        self._para({"align": "center"})

    def cmd_align_right(self):
        self._para({"align": "right"})

    def _list(self, kind):
        o = self.host.obj if self.host else next((o for o in self.selected() if o.get("paras")), None)
        if o:
            p = tm.get(self.text.blocks, self.text.caret[0]) if self.text else o["paras"][0]
            self._para({"list": None if p.attrs.get("list") == kind else kind})

    def cmd_bullets(self):
        self._list("bullet")

    def cmd_numbers(self):
        self._list("number")

    # -- inserting
    def _arm(self, kind):
        self.end_text()
        self.insert = kind
        self.sel = []
        self._cur = None
        self.refresh()

    def _draw_done(self, x0, y0, x1, y1):
        kind, self.insert = self.insert, None
        self._cur = None
        x, y, w, h = min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)
        if w < 6 and h < 6:                  # a plain click places a sensible size
            w, h = (260, 40) if kind == "textbox" else (170, 0) if kind in ("line", "arrow") else (170, 110)
            x0, x1, y0, y1 = x, x + w, y, y + h
        self.add_shape(kind, x, y, w, h, flip=(x1 - x0) * (y1 - y0) < 0)

    def add_shape(self, kind, x, y, w, h, flip=False):
        if kind == "textbox":
            o = text_object(x, y, max(w, 60), max(h, 36), size=20)
        elif kind in ("line", "arrow"):
            o = text_object(x, y, w, h, kind=kind, stroke="accent", sw=2.5)
            del o["paras"]
            if flip:
                o["flip"] = True
        else:
            o = text_object(x, y, max(w, 8), max(h, 8), kind=kind, size=18, valign="middle", align="center", fill="accent")
        self._add([o], "Insert " + ("text box" if kind == "textbox" else kind))
        if kind == "textbox":
            self.start_text(o["id"])

    def _add(self, objs, label):
        self.session.set_slide(self.session.current, {"objects": self.slide["objects"] + tuple(objs)}, label)
        self.sel = [o["id"] for o in objs]
        self.refresh()

    def cmd_insert_textbox(self):
        self._arm("textbox")

    def cmd_shape_rect(self):
        self._arm("rect")

    def cmd_shape_round(self):
        self._arm("round")

    def cmd_shape_ellipse(self):
        self._arm("ellipse")

    def cmd_shape_triangle(self):
        self._arm("triangle")

    def cmd_shape_star(self):
        self._arm("star")

    def cmd_shape_line(self):
        self._arm("line")

    def cmd_shape_arrow(self):
        self._arm("arrow")

    def cmd_insert_image(self):
        self.end_text()
        got = self.pick_image()
        if got:
            self.add_image(*got)

    def cmd_insert_scan(self):
        from .scanui import scan_picture
        self.end_text()
        for data in scan_picture(self.win):
            pb = load_pixbuf(data)
            self.add_image(self.session.media.add(data), pb.get_width(), pb.get_height())

    def add_image(self, key, w, h):
        s = self.session
        k = min(1.0, s.w * .6 / w, s.h * .6 / h)
        w, h = w * k, h * k
        self._add([{"id": core.new_id(), "type": "image", "m": key, "x": (s.w - w) / 2, "y": (s.h - h) / 2, "w": w, "h": h, "rot": 0.0}],
                  "Insert picture")

    # -- arranging
    def _order(self, fn, label):
        obs = list(self.slide["objects"])
        new = fn(obs)
        if new != obs:
            self.session.set_slide(self.session.current, {"objects": tuple(new)}, label)
            self.refresh()

    def cmd_bring_forward(self):
        def f(o):
            o = list(o)
            for i in range(len(o) - 2, -1, -1):
                if o[i]["id"] in self.sel and o[i + 1]["id"] not in self.sel:
                    o[i], o[i + 1] = o[i + 1], o[i]
            return o
        self._order(f, "Bring forward")

    def cmd_send_backward(self):
        def f(o):
            o = list(o)
            for i in range(1, len(o)):
                if o[i]["id"] in self.sel and o[i - 1]["id"] not in self.sel:
                    o[i], o[i - 1] = o[i - 1], o[i]
            return o
        self._order(f, "Send backward")

    def cmd_bring_front(self):
        self._order(lambda o: [q for q in o if q["id"] not in self.sel] + [q for q in o if q["id"] in self.sel], "Bring to front")

    def cmd_send_back(self):
        self._order(lambda o: [q for q in o if q["id"] in self.sel] + [q for q in o if q["id"] not in self.sel], "Send to back")

    def _align(self, axis, at):
        """One object aligns to the slide, several align to each other."""
        q = self.selected()
        if not q:
            return
        p, n = ("x", "w") if axis == "x" else ("y", "h")
        lo, hi = (0, self.session.w if axis == "x" else self.session.h) if len(q) == 1 else (
            min(o[p] for o in q), max(o[p] + o[n] for o in q))
        self.replace({o["id"]: {**o, p: lo + (hi - lo - o[n]) * at} for o in q}, "Align")

    def cmd_obj_left(self):
        self._align("x", 0)

    def cmd_obj_center(self):
        self._align("x", .5)

    def cmd_obj_right(self):
        self._align("x", 1)

    def cmd_obj_top(self):
        self._align("y", 0)

    def cmd_obj_middle(self):
        self._align("y", .5)

    def cmd_obj_bottom(self):
        self._align("y", 1)

    def cmd_object_size(self):
        q = self.selected()
        if not q:
            return message(self.win, "Nothing selected", "Click an object on the slide first.")
        o = q[-1]
        f = [(k, n, "float", o[k], (-3000 if k in "xy" else 0, 3000, 1)) for k, n in (("x", "Left"), ("y", "Top"), ("w", "Width"), ("h", "Height"))]
        f.append(("rot", "Rotation (\u00b0)", "float", o.get("rot", 0), (0, 360, 1)))
        if o["type"] != "image":
            f.append(("sw", "Outline width", "float", o.get("sw", 1.5), (0, 40, 1)))
        if o.get("paras"):
            f.append(("valign", "Text position", "choice", o.get("valign", "top"), [("top", "Top"), ("middle", "Middle"), ("bottom", "Bottom")]))
        v = form(self.win, "Size and position", f)
        if v:
            self.end_text()
            self.replace({o["id"]: {**o, **v}}, "Size and position")

    # -- clipboard and deleting
    def cmd_copy(self):
        if self.text:
            return self.text.copy()
        if self.selected():
            text = "\n".join(tm.plain_text(o["paras"]) for o in self.selected() if o.get("paras")) or " "
            _clip.clear()
            _clip.update(text=text, objs=[obj_to_json(o) for o in self.selected()],
                         media={o["m"]: self.session.media.get(o["m"]) for o in self.selected() if o["type"] == "image"}, n=0)
            cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            cb.set_text(text, -1)
            cb.store()

    def cmd_cut(self):
        if self.text:
            return self.text.cut()
        self.cmd_copy()
        self.cmd_delete()

    def cmd_paste(self):
        if self.text:
            return self.text.paste()
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        text = cb.wait_for_text()
        if _clip and text == _clip["text"]:
            _clip["n"] += 1
            self.session.media.items.update({k: v for k, v in _clip["media"].items() if v})
            d = 14 * _clip["n"]
            objs = []
            for j in _clip["objs"]:
                o = obj_from_json(j)
                objs.append({**o, "id": core.new_id(), "x": o["x"] + d, "y": o["y"] + d})
            self._add(objs, "Paste")
        elif text is None and cb.wait_is_image_available():
            pb = cb.wait_for_image()
            ok, data = pb.save_to_bufferv("png", [], [])
            if ok:
                self.add_image(self.session.media.add(bytes(data)), pb.get_width(), pb.get_height())
        elif text and text.strip():
            o = text_object(self.session.w * .2, self.session.h * .3, self.session.w * .6, 60,
                            paras=tuple(tm.Para([(t, {})]) for t in text.splitlines()))
            self._add([o], "Paste")

    def cmd_delete(self):
        if self.text:
            return self.text.delete(1)
        if self.selected():
            self.replace({i: None for i in self.sel}, "Delete")
            self.sel = []
            self.refresh()

    def cmd_duplicate(self):
        if self.text or not self.selected():
            return self.cmd_duplicate_slide()
        self._add([{**o, "id": core.new_id(), "x": o["x"] + 16, "y": o["y"] + 16} for o in self.selected()], "Duplicate")

    def cmd_select_all(self):
        if self.text:
            return self.text.select_all()
        self.sel = [o["id"] for o in self.slide["objects"]]
        self.refresh()

    # -- keyboard
    def _key(self, w, e):
        k = Gdk.keyval_name(e.keyval) or ""
        if self.text:
            if k == "Escape":
                self.end_text()
                return True
            return self.text.key(e)
        d = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.get(k)
        if d and self.selected():
            n = .5 if e.state & CTRL else 10 if e.state & SHIFT else 2
            self.replace({o["id"]: {**o, "x": o["x"] + d[0] * n, "y": o["y"] + d[1] * n} for o in self.selected()}, "Nudge", "nudge")
        elif k in ("Delete", "BackSpace"):
            self.cmd_delete()
        elif k == "Escape":
            self.insert, self.sel, self._cur = None, [], None
            self.refresh()
        elif k in ("Page_Down", "Page_Up") and not e.state & CTRL:
            self.go(self.session.current + (1 if k == "Page_Down" else -1))
        elif k == "Tab" and self.slide["objects"]:
            ids = [o["id"] for o in self.slide["objects"]]
            i = ids.index(self.sel[-1]) + 1 if self.sel and self.sel[-1] in ids else 0
            self.sel = [ids[i % len(ids)]]
            self.refresh()
        elif (k == "Return" or k == "F2") and len(self.sel) == 1 and self.selected()[0].get("paras"):
            self.start_text(self.sel[0])
        else:
            u = Gdk.keyval_to_unicode(e.keyval)
            if len(self.sel) == 1 and u >= 32 and not e.state & (CTRL | Gdk.ModifierType.MOD1_MASK) and self.selected()[0].get("paras"):
                self.start_text(self.sel[0])
                return self.text.key(e)
            return False
        return True

    # -- slides
    def go(self, i):
        i = max(0, min(len(self.session.slides) - 1, i))
        self.end_text()
        self.session.current = i
        self.sel = []
        self._load_notes()
        th = self._thumb_h()
        self.list.reveal(0, i * th, 10, th, 8)
        self.refresh()

    def _notes_changed(self, buf):
        if not self._sync_guard:
            t = buf.get_text(*buf.get_bounds(), False)
            s = self.slide
            self.session.set_slide(self.session.current, {"notes": t}, "Notes", "notes" + s["id"])

    def _load_notes(self):
        buf = self.notes.get_buffer()
        t = self.slide.get("notes", "")
        if buf.get_text(*buf.get_bounds(), False) != t:
            self._sync_guard = True
            buf.set_text(t)
            self._sync_guard = False

    def cmd_new_slide(self, layout=None):
        self.end_text()
        s = self.session
        n = new_slide(layout or ("content" if s.slide["layout"] in ("title", "section", "blank") else s.slide["layout"]), s.w, s.h)
        i = s.current + 1
        s.set_slides(s.slides[:i] + (n,) + s.slides[i:], "New slide", current=i)
        self._after_slides()

    def _after_slides(self):
        self.sel = []
        self._load_notes()
        self._list_size()
        self.go(self.session.current)

    def cmd_duplicate_slide(self):
        self.end_text()
        s = self.session
        n = {**s.slide, "id": core.new_id(), "objects": tuple({**o, "id": core.new_id()} for o in s.slide["objects"])}
        i = s.current + 1
        s.set_slides(s.slides[:i] + (n,) + s.slides[i:], "Duplicate slide", current=i)
        self._after_slides()

    def cmd_delete_slide(self):
        self.end_text()
        s = self.session
        if len(s.slides) == 1:
            s.set_slides((new_slide("title", s.w, s.h),), "Delete slide", current=0)
        else:
            i = s.current
            s.set_slides(s.slides[:i] + s.slides[i + 1:], "Delete slide", current=min(i, len(s.slides) - 2))
        self._after_slides()

    def move_slide(self, a, b):
        s = self.session
        q = list(s.slides)
        if a != b and 0 <= b < len(q):
            q.insert(b, q.pop(a))
            s.set_slides(q, "Move slide", current=b)
            self._after_slides()

    def cmd_slide_up(self):
        self.move_slide(self.session.current, self.session.current - 1)

    def cmd_slide_down(self):
        self.move_slide(self.session.current, self.session.current + 1)

    def cmd_layout(self):
        v = form(self.win, "Slide layout", [("l", "Layout", "choice", self.slide["layout"], LAYOUTS)], "Apply",
                 note="Text you already typed moves into the new layout.")
        if v:
            self.set_layout(v["l"])

    def set_layout(self, name):
        self.end_text()
        s = self.session
        fresh = layout_objects(name, s.w, s.h)
        old = list(self.slide["objects"])
        out = []
        for ph in fresh:
            kind = lambda o: "title" if o.get("role") == "title" else "body" if o.get("role") else None
            src = next((o for o in old if kind(o) == kind(ph)), None)
            if src:
                old.remove(src)
                ph = {**ph, "id": src["id"], "paras": src["paras"] if any(len(p) for p in src["paras"]) else ph["paras"]}
            out.append(ph)
        keep = [{k: v for k, v in o.items() if k not in ("role", "prompt")} if o.get("role") else o for o in old
                if not (o.get("role") and not any(len(p) for p in o["paras"]))]
        s.set_slide(s.current, {"layout": name, "objects": tuple(out + keep)}, "Change layout")
        self.sel = []
        self.refresh()

    def cmd_theme(self):
        s = self.session
        v = form(self.win, "Theme", [("theme", "Theme", "choice", s.theme, list(THEMES)),
                                     ("font", "Font", "choice", s.font, families()),
                                     ("fade", "Fade between slides in the slideshow", "check", s.fade)], "Apply")
        if v:
            self.end_text()
            s.set_deck("Theme", theme=v["theme"], font=v["font"] or s.font, fade=v["fade"])

    def cmd_background(self):
        d = Gtk.ColorChooserDialog(title="Slide background", transient_for=self.win, use_alpha=False)
        css(d, "oe")
        d.add_button("Use Theme", 5)
        r = d.run()
        c = d.get_rgba()
        d.destroy()
        from .widgets import rgba_hex
        if r in (5, Gtk.ResponseType.OK):
            self.session.set_slide(self.session.current, {"bg": None if r == 5 else rgba_hex(c)}, "Background")
            self.refresh()

    def cmd_slide_size(self):
        s = self.session
        cur = next((k for k, v in SIZES.items() if tuple(v) == (s.w, s.h)), "16:9")
        v = form(self.win, "Slide size", [("s", "Size", "choice", cur, list(SIZES))], "Apply")
        if v:
            self.end_text()
            w, h = SIZES[v["s"]]
            s.set_deck("Slide size", w=w, h=h)

    # -- thumbnails
    TW = 146

    def _thumb_h(self):
        return self.TW * self.session.h / self.session.w + 16

    def _list_size(self):
        self.list.set_size(self.TW + 30, len(self.session.slides) * self._thumb_h() + 10)

    def _paint_list(self, cr, w, h):
        cr.set_source_rgb(.773, .788, .796)
        cr.paint()
        s, th = self.session, self._thumb_h()
        ih = th - 16
        first = max(0, int(self.list.sy // th))
        for i in range(first, len(s.slides)):
            y = 8 + i * th - self.list.sy
            if y > h:
                break
            sl = s.slides[i]
            key = id(sl)
            hit = self.thumbs.get(key)
            if hit is None or hit[0] is not sl:
                k = self.TW / s.w
                surf = cairo.ImageSurface(cairo.FORMAT_RGB24, self.TW, max(1, int(ih)))
                c = cairo.Context(surf)
                c.scale(k, k)
                s.draw_slide(c, sl, prompts=True)
                if len(self.thumbs) > 200:
                    self.thumbs.clear()
                hit = self.thumbs[key] = (sl, surf)
            if i == s.current:
                cr.set_source_rgb(*icons.ACCENT)
                cr.rectangle(25, y - 3, self.TW + 6, ih + 6)
                cr.fill()
            cr.set_source_surface(hit[1], 28, y)
            cr.paint()
            cr.set_source_rgb(.6, .66, .72)
            cr.set_line_width(1)
            cr.rectangle(28.5, y + .5, self.TW - 1, ih - 1)
            cr.stroke()
            l = simple_layout(str(i + 1), 10, bold=i == s.current)
            cr.set_source_rgb(.15, .2, .25)
            cr.move_to(20 - size_of(l)[0], y)
            PangoCairo.show_layout(cr, l)
        if self.list_drag and self.list_drag[2] is not None:
            y = 4 + self.list_drag[2] * th - self.list.sy
            cr.set_source_rgb(.93, .35, .1)
            cr.rectangle(24, y - 1.5, self.TW + 8, 3)
            cr.fill()

    def _list_press(self, w, e):
        w.grab_focus()
        i = int((e.y + self.list.sy - 4) // self._thumb_h())
        if 0 <= i < len(self.session.slides):
            self.go(i)
            self.list_drag = [i, e.y, None]
        w.grab_focus()
        return True

    def _list_motion(self, w, e):
        d = self.list_drag
        if d and e.state & Gdk.ModifierType.BUTTON1_MASK and abs(e.y - d[1]) > 8:
            d[2] = max(0, min(len(self.session.slides), round((e.y + self.list.sy - 4) / self._thumb_h())))
            w.queue_draw()
        return True

    def _list_release(self, w, e):
        d, self.list_drag = self.list_drag, None
        if d and d[2] is not None:
            self.move_slide(d[0], d[2] - 1 if d[2] > d[0] else d[2])
        w.queue_draw()
        return True

    def _list_key(self, w, e):
        k = Gdk.keyval_name(e.keyval)
        n = {"Up": -1, "Down": 1, "Page_Up": -5, "Page_Down": 5, "Home": -10 ** 6, "End": 10 ** 6}.get(k)
        if n:
            self.go(self.session.current + n)
        elif k in ("Delete", "BackSpace"):
            self.cmd_delete_slide()
        elif k == "Return":
            self.cmd_new_slide()
        else:
            return False
        w.grab_focus()
        return True

    # -- view and show
    def cmd_zoom_in(self):
        self.set_zoom(self.zoom * 1.15)

    def cmd_zoom_out(self):
        self.set_zoom(self.zoom / 1.15)

    def cmd_zoom_reset(self):
        self.set_zoom(1.0)

    def cmd_zoom_fit(self):
        self.fit = True
        self._fit()
        self.refresh()

    def cmd_slideshow(self):
        self.end_text()
        return Slideshow(self, 0)

    def cmd_slideshow_here(self):
        self.end_text()
        return Slideshow(self, self.session.current)

    def cmd_undo(self):
        self.session.undo.undo()
        self.refresh()

    def cmd_redo(self):
        self.session.undo.redo()
        self.refresh()

    def closed(self):
        if self.text:
            self.text.close()


class Slideshow(Gtk.Window):
    """Full screen, drawn by the same renderer as the editor and the PDF. Escape returns to the editor."""

    def __init__(self, view, start):
        super().__init__(title="Slideshow", transient_for=view.win, decorated=False)
        self.view, self.s, self.i = view, view.session, start
        self.blank, self.prev, self.t0 = False, None, 0.0
        self.area = Gtk.DrawingArea(can_focus=True)
        self.area.connect("draw", self._draw)
        self.add(self.area)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
        self.connect("key-press-event", self._key)
        self.connect("button-press-event", lambda _, e: self.go(1 if e.button == 1 else -1))
        self.connect("motion-notify-event", self._moved)
        self.connect("destroy", self._closed)
        mon = view.win.get_display().get_monitor_at_window(view.win.get_window()).get_geometry()
        self.move(mon.x, mon.y)
        self.set_default_size(mon.width, mon.height)
        self.fullscreen()
        self.show_all()
        self.present()
        self._hide = GLib.timeout_add(1500, self._hide_cursor)

    def _hide_cursor(self):
        self._hide = 0
        if self.get_window():
            self.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), "none"))
        return False

    def _moved(self, *_):
        self.get_window().set_cursor(None)
        if self._hide:
            GLib.source_remove(self._hide)
        self._hide = GLib.timeout_add(1500, self._hide_cursor)
        return False

    def go(self, d):
        if self.blank:
            self.blank = False
        elif self.i + d > len(self.s.slides) and d > 0:
            pass
        elif self.i >= len(self.s.slides) and d > 0:
            self.destroy()
            return True
        else:
            old = self.i
            self.i = max(0, min(len(self.s.slides), self.i + d))
            if self.s.fade and old != self.i and old < len(self.s.slides):
                self.prev, self.t0 = old, time.monotonic()
                self.area.add_tick_callback(self._tick)
        self.area.queue_draw()
        return True

    def _tick(self, *_):
        self.area.queue_draw()
        if time.monotonic() - self.t0 > .35:
            self.prev = None
            return False
        return True

    def _key(self, w, e):
        k = Gdk.keyval_name(e.keyval)
        if k in ("Escape", "q"):
            self.destroy()
        elif k in ("Right", "Down", "space", "Page_Down", "Return", "n", "KP_Enter"):
            self.go(1)
        elif k in ("Left", "Up", "Page_Up", "BackSpace", "p"):
            self.go(-1)
        elif k == "Home":
            self.go(-self.i)
        elif k == "End":
            self.go(len(self.s.slides) - 1 - self.i)
        elif k in ("b", "period"):
            self.blank = not self.blank
            self.area.queue_draw()
        return True

    def _slide(self, cr, i, w, h):
        k = min(w / self.s.w, h / self.s.h)
        cr.save()
        cr.translate((w - self.s.w * k) / 2, (h - self.s.h * k) / 2)
        cr.scale(k, k)
        self.s.draw_slide(cr, self.s.slides[i])
        cr.restore()

    def _draw(self, a, cr):
        w, h = a.get_allocated_width(), a.get_allocated_height()
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        if self.blank:
            return True
        if self.i >= len(self.s.slides):
            l = simple_layout("End of slideshow. Press Esc or click to return.", 16)
            cr.set_source_rgb(.8, .84, .88)
            cr.move_to((w - size_of(l)[0]) / 2, h * .45)
            PangoCairo.show_layout(cr, l)
            return True
        f = min(1.0, (time.monotonic() - self.t0) / .35) if self.prev is not None else 1.0
        if f < 1:
            self._slide(cr, self.prev, w, h)
            cr.push_group()
            self._slide(cr, self.i, w, h)
            cr.pop_group_to_source()
            cr.paint_with_alpha(f)
        else:
            self._slide(cr, self.i, w, h)
        return True

    def _closed(self, *_):
        if self._hide:
            GLib.source_remove(self._hide)
        self.view.go(min(self.i, len(self.s.slides) - 1))
        self.view.win.present()
        self.view.focus_canvas()
