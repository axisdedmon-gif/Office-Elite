"""Office Elite on a phone: the same program and the same windows, worked with fingers.

A tap is a click. A finger drags the page, a long press is a right click, and a long press followed by a drag selects or moves.
Two fingers zoom and pan. The phone side (keyboard, camera, printing, links, clipboard) is reached over a socket with one JSON message per line."""
import json
import math
import os
import socket
import time

from gi.repository import Gdk, Gio, GLib, Gtk

from . import core, host, picklist, scan, scanui, widgets

SLOP, HOLD, NEAR = 9, 430, 26                              # how far a finger may slip, how long is long, how close counts as on a handle
L = {"out": None, "app": None}


CSS = b""".solid-csd decoration { margin: 0; padding: 1px; border: none; border-radius: 0; box-shadow: none; background-color: #69747a; }
.phone-title { min-height: 30px; padding: 3px 6px 4px 6px; } .phone-title label { font-weight: 700; }"""


def tell(**k):
    try:
        L["out"].sendall((json.dumps(k) + "\n").encode())
    except (OSError, AttributeError):
        pass


# ---------------------------------------------------------------- what is under the finger

def up(w, kind):
    while w is not None and not isinstance(w, kind):
        w = w.get_parent()
    return w


def movable(a):
    return a is not None and a.get_upper() - a.get_lower() > a.get_page_size() + 1


def slides(w):
    """[(horizontal, vertical adjustment)] of everything around this widget that can scroll, from the inside out."""
    out = []
    while w is not None and not isinstance(w, (Gtk.Popover, Gtk.Window)):
        if isinstance(w, widgets.Canvas):
            out.append((w.h, w.v))
        elif isinstance(w, Gtk.ScrolledWindow):
            out.append((w.get_hadjustment(), w.get_vadjustment()))
        elif isinstance(w, Gtk.Viewport) and not isinstance(w.get_parent(), Gtk.ScrolledWindow):
            out.append((w.get_hadjustment(), w.get_vadjustment()))
        w = w.get_parent()
    return [p for p in out if movable(p[0]) or movable(p[1])]


def view_of(w):
    c = up(w, widgets.Canvas)
    v = c
    while v is not None and not hasattr(v, "session"):
        v = v.get_parent()
    return v if v is not None and getattr(v, "canvas", None) is c else None


def grip(w, x, y):
    """The place of a handle close to the finger, or None. Handles are small, fingers are not."""
    v = view_of(w)
    if v is None:
        return None
    pts, k = [], v.session.kind
    try:
        if k == "document":
            b = v._selected_image()
            if b:
                ox, oy = v._origin(b[0]) if hasattr(v, "_origin") else v.page_origin(b[0])
                pts.append((ox + (b[1] + b[3]) * v.zoom - v.canvas.sx, oy + (b[2] + b[4]) * v.zoom - v.canvas.sy))
        elif k == "spreadsheet":
            q, s = v.box, v.sheet
            if v.chart_sel is None:
                pts.append((v.X(q[3]) + s.col_w(q[3]) * v.zoom, v.Y(q[2]) + s.row_h(q[2]) * v.zoom))
            else:
                c = s.charts[v.chart_sel]
                a, b = v._sheet_xy(0, 0)
                pts.append(((c["x"] + c["w"] - 3 - a) * v.zoom, (c["y"] + c["h"] - 3 - b) * v.zoom))
        elif k == "pdf":
            m = v.mark()
            if m:
                pts += list(v._handles(m, v.mark_page()).values())
    except (AttributeError, TypeError, ValueError, IndexError, KeyError):
        return None
    pts = [p for p in pts if math.hypot(p[0] - x, p[1] - y) < NEAR]
    return min(pts, key=lambda p: math.hypot(p[0] - x, p[1] - y)) if pts else None


def draws(w, x, y):
    """Does dragging here do something of its own, such as drawing, resizing or moving a slider?"""
    if up(w, Gtk.Menu) or isinstance(w, (Gtk.Range, Gtk.Paned, Gtk.Switch)):
        return True
    c = up(w, widgets.Canvas)
    if c is None:                                          # a pad to draw on, but not a list of choices
        return isinstance(w, Gtk.DrawingArea) and up(w, Gtk.Popover) is None and bool(w.get_events() & Gdk.EventMask.BUTTON1_MOTION_MASK)
    v = view_of(w)
    if v is None:
        return False
    if grip(w, x, y):
        return True
    k = v.session.kind
    if k == "image":
        return True
    if k == "pdf":
        if v.mode not in ("select", "edit", "text", "note"):
            return True
        i, a, b = v.to_page(x, y)
        m, now = v.hit_mark(i, a, b), v.mark()
        return bool(m and now and m["id"] == now["id"])
    if k == "presentation":
        if v.insert:
            return True
        a, b = v.to_slide(x, y)
        o = v.hit(a, b)
        return bool(v.host) or v._handle_at(a, b) is not None or bool(o and o["id"] in v.sel)
    if k == "spreadsheet":
        i = v._chart_at(x, y)
        return v._border(x, y) is not None or (i is not None and i == v.chart_sel)
    return False


# ---------------------------------------------------------------- fingers

class Fingers:
    """Stands between the display and the toolkit, and turns finger movement into what the program expects."""

    def __init__(self):
        self.state, self.held, self.timer, self.glide, self.mouse = None, [], 0, 0, False
        self.zoom = None
        self.shift = (0, 0)

    def send(self, e):
        Gtk.main_do_event(e)

    def event(self, e):
        t = e.type
        if self.mouse or t not in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType._2BUTTON_PRESS, Gdk.EventType._3BUTTON_PRESS,
                                   Gdk.EventType.MOTION_NOTIFY, Gdk.EventType.BUTTON_RELEASE):
            return self.send(e)
        if t == Gdk.EventType.MOTION_NOTIFY:
            return self.move(e)
        if e.button.button != 1:
            return self.send(e)
        if t == Gdk.EventType.BUTTON_RELEASE:
            return self.lift(e)
        return self.press(e)

    def press(self, e):
        if self.glide:
            GLib.source_remove(self.glide)
            self.glide = 0
        if e.type != Gdk.EventType.BUTTON_PRESS:           # the second or third of quick taps
            if self.state == "wait":
                self.held.append(e.copy())
            elif self.state in ("pass", "own"):
                self.send(e)
            return
        w = Gtk.get_event_widget(e)
        self.widget, self.start, self.last = w, (e.button.x_root, e.button.y_root), (e.button.x_root, e.button.y_root)
        self.shift, self.far = (0, 0), False
        if w is None or up(w, Gtk.Menu):
            self.state = "menu" if w is not None else "pass"
            return self.send(e)
        x, y = e.button.x, e.button.y
        if draws(w, x, y):
            g = grip(w, x, y)
            if g:
                self.shift = (g[0] - x, g[1] - y)
            self.state = "own"
            self.wait_long()
            return self.send(self.moved(e))
        self.state, self.held = "wait", [e.copy()]
        self.wait_long()

    def moved(self, e):
        """The event at the handle instead of a little beside it."""
        if self.shift == (0, 0):
            return e
        c = e.copy()
        p = c.motion if e.type == Gdk.EventType.MOTION_NOTIFY else c.button
        p.x += self.shift[0]
        p.y += self.shift[1]
        return c

    def wait_long(self):
        self.stop_wait()
        self.timer = GLib.timeout_add(HOLD, self.long)

    def stop_wait(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def deliver(self):
        held, self.held = self.held, []
        for h in held:
            self.send(h)

    def long(self):
        self.timer = 0
        if self.state in ("wait", "own") and not self.far:
            tell(buzz=1)
            if self.state == "wait":
                self.deliver()
            self.state = "long"
        return False

    def move(self, e):
        x, y = e.motion.x_root, e.motion.y_root
        if self.state is None:
            return self.send(e)
        if math.hypot(x - self.start[0], y - self.start[1]) > SLOP:
            if not self.far and self.state != "menu":
                self.stop_wait()
            self.far = True
        if self.state == "menu":
            if self.far and self.slide_menu(y - self.last[1], e):
                self.last = (x, y)
                return
            return self.send(e)
        if self.state in ("pass", "own", "long"):
            if self.far or self.state == "pass":
                self.send(self.moved(e))
            return
        if self.state == "wait" and self.far:
            self.held = []
            self.pairs = slides(self.widget)
            self.state = "slide" if self.pairs else "dead"
            self.trail = [(time.monotonic(), x, y)]
            if self.state == "dead":                       # nothing to scroll: an ordinary drag, for example a tab
                self.state = "gone"
            self.last = (x, y)
            return
        if self.state == "slide":
            self.scroll(x - self.last[0], y - self.last[1])
            self.last = (x, y)
            self.trail = [p for p in self.trail if time.monotonic() - p[0] < .09] + [(time.monotonic(), x, y)]

    def scroll(self, dx, dy):
        """Moves the innermost thing that still can. Returns False when nothing moved."""
        any_ = False
        for d, i in ((dx, 0), (dy, 1)):
            for p in self.pairs:
                a = p[i]
                if d and movable(a):
                    old = a.get_value()
                    a.set_value(max(a.get_lower(), min(a.get_upper() - a.get_page_size(), old - d)))
                    if a.get_value() != old:
                        any_ = True
                        break
        return any_

    def slide_menu(self, dy, e):
        """A menu taller than the screen follows the finger."""
        m = up(self.widget, Gtk.Menu)
        tall = m and m.get_preferred_height()[1] > m.get_toplevel().get_window().get_height() + 2
        if not tall or not dy:
            return bool(tall)
        c = Gdk.Event.new(Gdk.EventType.SCROLL)
        c.scroll.window = e.motion.window
        c.scroll.time, c.scroll.x, c.scroll.y = e.motion.time, e.motion.x, e.motion.y
        c.scroll.x_root, c.scroll.y_root = e.motion.x_root, e.motion.y_root
        c.scroll.direction = Gdk.ScrollDirection.DOWN if dy < 0 else Gdk.ScrollDirection.UP
        c.set_device(e.get_device())
        self.menu_rest = getattr(self, "menu_rest", 0) + abs(dy)
        while self.menu_rest >= 15:
            self.menu_rest -= 15
            m.event(c)
        return True

    def lift(self, e):
        self.stop_wait()
        state, self.state = self.state, None
        if state == "wait":
            self.deliver()
            self.send(e)
            return GLib.idle_add(keyboard_after, self.widget)
        if state == "menu":
            if self.far and self.slide_menu(0, e):
                return
            return self.send(e)
        if state == "long":
            self.send(self.moved(e))
            if not self.far:
                tell(right=1)
            return
        if state in ("pass", "own"):
            self.send(self.moved(e))
            if not self.far:
                GLib.idle_add(keyboard_after, self.widget)
            return
        if state == "slide":
            t = self.trail
            dt = t[-1][0] - t[0][0]
            if dt > .012 and time.monotonic() - t[-1][0] < .06:
                self.speed = [max(-60, min(60, (t[-1][i] - t[0][i]) / dt / 60)) for i in (1, 2)]
                if max(map(abs, self.speed)) > 2:
                    self.glide = GLib.timeout_add(16, self.coast)

    def coast(self):
        self.speed = [s * .95 for s in self.speed]
        if max(map(abs, self.speed)) < .4 or not self.scroll(*self.speed):
            self.glide = 0
            return False
        return True

    # -- two fingers
    def pinch(self, m):
        """Two fingers: {"pinch": "begin" | "move" | "end", "x", "y": middle, "k": how far apart compared with the start}"""
        if m["pinch"] == "begin":
            self.stop_wait()
            if self.state in ("wait", "slide"):            # the first finger was not a tap after all; a line being drawn just ends
                self.held, self.state = [], "gone"
            v = L["app"].win and L["app"].win.view
            c = getattr(v, "canvas", None)
            d = Gdk.Display.get_default().get_default_seat().get_pointer()
            w = d.get_window_at_position()[0]
            if w:
                e = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
                e.motion.window = w
                c = up(Gtk.get_event_widget(e), widgets.Canvas) or c
            self.zoom = [c, view_of(c.area) if c else None, m["x"], m["y"], 1.0]
        elif m["pinch"] == "move" and self.zoom and self.zoom[0]:
            c, v, x, y, k = self.zoom
            if v and hasattr(v, "zoom") and abs(m["k"] / k - 1) > .015:
                ok, wx, wy = c.area.get_window().get_origin()
                px, py = m["x"] - wx, m["y"] - wy
                old = v.zoom
                ax, ay = c.sx + px, c.sy + py
                v.set_zoom(old * m["k"] / k)
                self.zoom[4] = m["k"]
                r = v.zoom / old
                c._sync()
                c.h.set_value(ax * r - px)
                c.v.set_value(ay * r - py)
                v._phone_fit = False
            c.h.set_value(c.sx - (m["x"] - x))
            c.v.set_value(c.sy - (m["y"] - y))
            self.zoom[2:4] = [m["x"], m["y"]]
        elif m["pinch"] == "end":
            self.zoom = None


# ---------------------------------------------------------------- the phone's keyboard

def focus():
    """(window in front, widget that gets the keys)"""
    win = next((w for w in Gtk.Window.list_toplevels() if w.is_active() and w.get_visible()), None) or (L["app"] and L["app"].win)
    return win, win and win.get_focus()


def typing_into(w):
    """The text before the caret when w takes text, else None."""
    if isinstance(w, Gtk.Entry):
        return w.get_text()[:w.get_position()][-80:] if w.get_editable() and w.get_visibility() else ("" if w.get_editable() else None)
    if isinstance(w, Gtk.TextView):
        b = w.get_buffer()
        i = b.get_iter_at_mark(b.get_insert())
        return b.get_text(b.get_start_iter(), i, False)[-80:] if w.get_editable() else None
    v = view_of(w) if w is not None else None
    if v is None or w is not v.canvas.area:
        return None
    k = v.session.kind
    t = getattr(v, "text", None)
    if k == "document" or (k == "presentation" and v.host and t):
        from . import textmodel as tm
        try:
            return tm.get(t.blocks, t.caret[0]).text[:t.caret[1]].replace(tm.OBJ, " ")[-80:]
        except (AttributeError, IndexError, TypeError):
            return ""
    return "" if k == "spreadsheet" else None


CELL = [None]


def keyboard_after(tapped):
    """After a tap: show the phone's keyboard when the tap went into text, hide it otherwise."""
    win, w = focus()
    text = typing_into(w) if w is not None else None
    on = text is not None and tapped is not None and (tapped is w or tapped.is_ancestor(w) or w.is_ancestor(tapped))
    v = view_of(w) if on and isinstance(w, Gtk.DrawingArea) else None
    if v is not None and v.session.kind == "spreadsheet":  # the first tap picks a cell, the second one writes in it
        now = (id(v.sheet), v.cur)
        on, CELL[0] = v.editing or CELL[0] == now, now
    password = isinstance(w, Gtk.Entry) and not w.get_visibility()
    number = isinstance(w, Gtk.SpinButton)
    L["typing"] = on
    tell(kb=int(on), before=text or "", kind="password" if password else "number" if number else "text")
    return False


SPECIAL = {"\n": Gdk.KEY_Return, "\t": Gdk.KEY_Tab, "\b": Gdk.KEY_BackSpace}


def key(val, mods=0):
    win, w = focus()
    g = win and win.get_window()
    if not g:
        return
    grabbed = Gtk.grab_get_current()
    if isinstance(grabbed, Gtk.Menu):
        g = grabbed.get_toplevel().get_window() or g
    keymap = Gdk.Keymap.get_for_display(Gdk.Display.get_default())
    ok, keys = keymap.get_entries_for_keyval(val)
    for t in (Gdk.EventType.KEY_PRESS, Gdk.EventType.KEY_RELEASE):
        e = Gdk.Event.new(t)
        e.key.window = g
        e.key.send_event = True
        e.key.time = Gtk.get_current_event_time()
        e.key.state = Gdk.ModifierType(mods)
        e.key.keyval = val
        e.key.hardware_keycode = keys[0].keycode if ok and keys else 0
        e.set_device(Gdk.Display.get_default().get_default_seat().get_keyboard())
        Gtk.main_do_event(e)


def type_text(s):
    for ch in s:
        key(SPECIAL.get(ch) or Gdk.unicode_to_keyval(ord(ch)), 0)


# ---------------------------------------------------------------- windows on a small screen

def screen():
    s = Gdk.Screen.get_default()
    return s.get_width(), s.get_height()


def title_bar(d):
    """The strip with the name and the X that a PC draws around every dialog."""
    if d.get_realized() or d.get_titlebar():
        return
    bar = widgets.css(Gtk.Box(spacing=6), "oe", "chrome", "phone-title")
    t = Gtk.Label(label=d.get_title() or "Office Elite", ellipsize=3)
    t.set_margin_start(34)
    bar.set_center_widget(t)
    d.connect("notify::title", lambda *_: t.set_text(d.get_title() or ""))
    x = widgets.tool_button("close", "Close", d.close)
    x.set_valign(Gtk.Align.CENTER)
    bar.pack_end(x, False, False, 2)
    bar.show_all()
    d.set_titlebar(bar)


def round_corners(m):
    """Cuts the corners of a menu's window to the menu's own shape."""
    import cairo
    top = m.get_toplevel()
    a = top.get_allocation()
    if getattr(top, "_cut", None) == (a.width, a.height) or a.width < 60 or a.height < 60:
        return
    top._cut = (a.width, a.height)
    s = cairo.ImageSurface(cairo.FORMAT_A1, a.width, a.height)
    c, r = cairo.Context(s), 17
    c.set_antialias(cairo.ANTIALIAS_NONE)
    for x, y, k in ((a.width - r, r, 3), (a.width - r, a.height - r, 0), (r, a.height - r, 1), (r, r, 2)):
        c.arc(x, y, r, k * math.pi / 2, (k + 1) * math.pi / 2)
    c.fill()
    top.shape_combine_region(Gdk.cairo_region_create_from_surface(s))


def fit_dialog(d):
    """A dialog bigger than the screen gets a scrolling middle; its buttons stay in reach."""
    if isinstance(d, Gtk.Dialog):
        title_bar(d)
    if not isinstance(d, Gtk.Dialog) or getattr(d, "_fitted", False):
        return
    W, H = screen()
    if isinstance(d, Gtk.FileChooserDialog):
        d._fitted = True
        if W < 700:
            narrow_chooser(d)
        return
    area = d.get_content_area()
    if d.get_preferred_width()[0] > W:
        for c in area.get_children():
            narrow(c, W - 30)
    if d.get_preferred_width()[0] <= W and d.get_preferred_height_for_width(W)[0] <= H:
        return
    d._fitted = True
    kids = [(c, area.child_get_property(c, "expand"), area.child_get_property(c, "fill")) for c in area.get_children()
            if c is not d.get_action_area() and not isinstance(c, Gtk.ScrolledWindow)]
    if isinstance(d.get_action_area(), Gtk.Widget):
        kids = [k for k in kids if not (isinstance(k[0], Gtk.Container) and d.get_action_area().is_ancestor(k[0]))]
    inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=area.get_spacing())
    for c, ex, fi in kids:
        area.remove(c)
        inner.pack_start(c, ex, fi, 0)
    sw = Gtk.ScrolledWindow()
    sw.set_propagate_natural_width(True)
    sw.set_propagate_natural_height(True)
    sw.add(inner)
    sw.show()
    inner.show()
    area.pack_start(sw, True, True, 0)
    area.reorder_child(sw, 0)


def narrow(w, W):
    """Rows too long for the screen continue on the next line; wide pictures get smaller."""
    if w.get_size_request()[0] >= 300:
        w.set_size_request(min(w.get_size_request()[0], W - 190), min(w.get_size_request()[1], 300))
    if not isinstance(w, Gtk.Box) or isinstance(w, Gtk.ButtonBox) or w.get_preferred_width()[0] <= W:
        return
    kids = w.get_children()
    if w.get_orientation() == Gtk.Orientation.VERTICAL or any(w.child_get_property(c, "expand") for c in kids):
        for c in kids:
            narrow(c, W)
        return
    gap, rows, used = w.get_spacing(), [], W + 1
    for c in kids:
        w.remove(c)
        if isinstance(c, Gtk.CheckButton) and isinstance(c.get_child(), Gtk.Label):
            c.get_child().set_line_wrap(True)
        need = c.get_preferred_width()[1]
        if used + need > W:
            rows.append(Gtk.Box(spacing=gap, visible=True))
            used = 0
        rows[-1].pack_start(c, False, False, 0)
        used += need + gap
    w.set_orientation(Gtk.Orientation.VERTICAL)
    for r in rows:
        w.pack_start(r, False, False, 0)


def narrow_chooser(d):
    """The list of places moves away on a narrow screen; the path buttons above the files lead there too."""
    def walk(w):
        if isinstance(w, Gtk.PlacesSidebar):
            w.hide()
            w.set_no_show_all(True)
        elif isinstance(w, Gtk.Container):
            w.forall(walk)
    walk(d)


def fit_pages(win):
    """Pages as wide as the screen, again after turning the phone, until someone zooms."""
    W, H = win.get_allocated_width(), win.get_allocated_height()
    if H < getattr(win, "_height", 0) and L.get("typing"):    # the keyboard came up: keep the line being typed above it
        GLib.timeout_add(120, show_caret, win)
    win._height = H
    if getattr(win, "_width", None) == W:
        return
    win._width = W
    for v in win.views():
        GLib.timeout_add(120, fit_view, v)


def show_caret(win):
    v = win.view
    if v is not None and v.session.kind in ("document", "spreadsheet", "presentation"):
        v.refresh(reveal=True)
    return False


def fit_view(v):
    if v.get_toplevel() is None or not getattr(v, "_phone_fit", True):
        return False
    try:
        k = v.session.kind
        if k == "document":
            if v.canvas.view[0] > 60:
                v.cmd_zoom_fit()
                v.set_zoom(min(1.25, v.zoom))
        elif k in ("presentation", "pdf", "image") and v.canvas.view[0] > 60:
            v.cmd_zoom_fit()
        v._phone_fit = True
    except (AttributeError, core.OfficeError, ZeroDivisionError):
        pass
    return False


def keep_fitted(v):
    """The space for the page settles in its own time (a slow phone, a panel stepping aside): fit again whenever it changes."""
    canvas = getattr(v, "canvas", None)
    if canvas is None:
        return
    seen = [None]

    def sized(_, a):
        if a.width != seen[0]:
            seen[0] = a.width
            GLib.timeout_add(60, fit_view, v)
    canvas.area.connect("size-allocate", sized)
    for name in ("cmd_zoom_in", "cmd_zoom_out", "cmd_zoom_reset"):
        real = getattr(v, name, None)
        if real is not None:
            def go(real=real):
                v._phone_fit = False
                return real()
            setattr(v, name, go)


# ---------------------------------------------------------------- camera, printing, links, clipboard

class Camera(scan.Scanner):
    """The phone's camera takes the place of a scanner."""

    def __init__(self):
        super().__init__("camera", "Phone camera")
        self._options = {}


class Photo:
    """One picture from the camera, with the same poll() and close() as a scan."""
    waiting = None

    def __init__(self, sc, dpi=300, color=True, paper="Letter", source=None):
        self.dpi, self.got, self.over, self.problem, self.feeder = None, None, False, None, False
        Photo.waiting = self
        tell(camera=1)

    def poll(self):
        if not self.over:
            return [], True
        if not self.got:
            return [], False
        try:
            with open(self.got, "rb") as f:
                return [f.read()], False
        except OSError as e:
            self.problem = f"The photo could not be read: {e.strerror}"
            return [], False
        finally:
            if os.path.exists(self.got):
                os.unlink(self.got)

    def cancel(self):
        self.over = True
        Photo.waiting = None

    close = cancel


def run_tool(cmd, timeout, **kw):
    """The word reader, started through the bundled loader: a phone does not start programs from its storage."""
    import subprocess
    if cmd[0] != "tesseract":
        raise core.OfficeError("That is not available on a phone.")
    env = dict(kw.pop("env", None) or os.environ, TESSDATA_PREFIX="tessdata")
    text = kw.pop("text", True)
    try:
        return subprocess.run(json.loads(os.environ["OE_LOADER"]) + [str(host.RUNTIME / "bin/tesseract")] + cmd[1:], capture_output=True,
                              timeout=timeout, text=text, env=env, cwd=str(host.RUNTIME / "share"), **kw)
    except subprocess.TimeoutExpired:
        raise core.OfficeError("The word reader did not answer in time.") from None


def read_webp(name, module):
    """Phones are full of WebP pictures; the picture library here gets them as PNG."""
    import io
    import sys
    real = getattr(module, name)

    def load(data):
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            from PIL import Image
            out = io.BytesIO()
            Image.open(io.BytesIO(data)).save(out, "PNG")
            data = out.getvalue()
        return real(data)
    for m in [m for k, m in sys.modules.items() if k.startswith("office_elite")]:
        if getattr(m, name, None) is real:
            setattr(m, name, load)


def print_cmd(win):
    from . import interchange
    v = win.view
    v.ready_to_save()
    if v.session.kind == "pdf" and "print" in getattr(v.session, "locked", ()):
        return widgets.message(win, "Printing is locked", "The owner of this file does not allow printing.")
    opt = next(o for o in interchange.exports(v.session.kind) if o and o[0] == "pdf")
    p = os.path.join(os.environ["OE_PHONE"], "print.pdf")
    core.atomic_write(p, opt[2](v.session))
    tell(print=p, title=v.session.title)


def clipboard_changed(cb, *_):
    if L.get("clip_from_phone"):
        L["clip_from_phone"] = False
        return
    cb.request_text(lambda _, t: t and t != L.get("clip") and (L.__setitem__("clip", t), tell(clip=t[:200000])))


# ---------------------------------------------------------------- messages from the phone

def back():
    win, w = focus()
    main = L["app"].win
    grabbed = Gtk.grab_get_current()
    if isinstance(grabbed, (Gtk.Menu, Gtk.Popover)) or (win is not None and win is not main):
        return key(Gdk.KEY_Escape)
    if main and main.is_full:
        return main.unfullscreen()
    v = main and main.view
    if v is not None and (getattr(v, "editing", False) or getattr(v, "host", None) or getattr(v, "insert", None)):
        return key(Gdk.KEY_Escape)
    tell(home=1)


def heard(m):
    app = L["app"]
    if "text" in m:
        type_text(m["text"])
    elif "key" in m:
        v = Gdk.keyval_from_name(m["key"]) if len(m["key"]) > 1 else Gdk.unicode_to_keyval(ord(m["key"]))
        for _ in range(min(200, m.get("n", 1))):
            key(v, m.get("mods", 0))
    elif "pinch" in m:
        k = Gdk.Display.get_default().get_monitor(0).get_scale_factor()
        m.update(x=m.get("x", 0) / k, y=m.get("y", 0) / k)
        L["fingers"].pinch(m)
    elif "mouse" in m:
        L["fingers"].mouse = bool(m["mouse"])
    elif "back" in m:
        back()
    elif "open" in m:
        if app.win:
            app.win.open_path(m["open"])
    elif "photo" in m:
        if Photo.waiting:
            Photo.waiting.got, Photo.waiting.over = m["photo"] or None, True
    elif "clip" in m:
        if m["clip"] != L.get("clip"):
            L["clip"], L["clip_from_phone"] = m["clip"], True
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(m["clip"], -1)
    elif "pause" in m:
        app.autosave()


def deserted():
    """The phone side is gone: keep what was not saved, then stop."""
    if L["out"] is None:
        L["app"].autosave()
        os._exit(0)                                        # also when a dialog is still open
    return False


def answer(server, cond):
    c, _ = server.accept()
    L["out"], buf = c, bytearray()

    def read(c, cond):
        try:
            d = c.recv(65536)
        except OSError:
            d = b""
        if not d:
            if L["out"] is c:
                L["out"] = None
                GLib.timeout_add_seconds(8, deserted)
            return False
        buf.extend(d)
        while b"\n" in buf:
            line, _, rest = bytes(buf).partition(b"\n")
            buf[:] = rest
            GLib.idle_add(lambda m=json.loads(line): heard(m) and False, priority=GLib.PRIORITY_DEFAULT)
        return True
    GLib.io_add_watch(c.fileno(), GLib.IO_IN | GLib.IO_HUP, lambda *_: read(c, None))
    if L["app"].win:
        tell(ready=1)
    return True


def install(app_module):
    """Called by run.py before the program starts."""
    run = os.environ["OE_PHONE"]
    import subprocess
    subprocess._USE_VFORK = subprocess._USE_POSIX_SPAWN = False      # these hold signals back, and Android's filter does not forgive that
    real_chmod = os.chmod

    def chmod(*a, **k):                                    # shared storage has no permissions to set
        try:
            real_chmod(*a, **k)
        except PermissionError:
            pass
    os.chmod = chmod
    host.open_address = lambda url: tell(web=url)
    scan.scanners = lambda: [Camera()]
    scan.Scan = Photo
    scan._run = run_tool
    A = app_module
    from . import pdfdoc, textlayout
    read_webp("load_pixbuf", textlayout)
    read_webp("pixbuf_of", pdfdoc)
    A.OfficeWindow.do_print_cmd = print_cmd

    def startup(self):
        L["app"] = self
        st = Gtk.Settings.get_default()
        st.set_property("gtk-double-click-time", 400)
        st.set_property("gtk-double-click-distance", 24)
        st.set_property("gtk-overlay-scrolling", False)
        st.set_property("gtk-enable-animations", False)
        Gio.Settings.new("org.gtk.Settings.FileChooser").set_boolean("show-type-column", False)
        p = Gtk.CssProvider()
        p.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), p, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        L["fingers"] = Fingers()
        Gdk.event_handler_set(L["fingers"].event)
        path = os.path.join(run, "app")
        if os.path.exists(path):
            os.unlink(path)
        s = socket.socket(socket.AF_UNIX)
        s.bind(path)
        s.listen(2)
        L["server"] = s
        GLib.io_add_watch(s.fileno(), GLib.IO_IN, lambda *_: answer(s, None))
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).connect("owner-change", clipboard_changed)

    born = A.OfficeApp.__init__

    def app_init(self):
        born(self)
        self.connect("startup", startup)
    A.OfficeApp.__init__ = app_init

    make = A.OfficeWindow.__init__

    def init(self, app):
        make(self, app)
        self.set_decorated(False)                          # the phone shows the program's name; the window fills the screen
        self.connect("size-allocate", lambda w, _: GLib.idle_add(lambda: fit_pages(w) and False))
        self.connect("map-event", lambda *_: tell(ready=1) and False)
    A.OfficeWindow.__init__ = init

    add = A.OfficeWindow.add_session

    def add_session(self, s):
        v = add(self, s)
        GLib.timeout_add(80, fit_view, v)
        keep_fitted(v)
        return v
    A.OfficeWindow.add_session = add_session

    round_ = A.theme.round_menu

    def round_menu(widget):
        round_(widget)
        for m in [widget] if isinstance(widget, Gtk.Menu) else Gtk.Menu.get_for_attach_widget(widget):
            if not hasattr(m, "_round"):
                m._round = m.connect_after("size-allocate", lambda m, _: GLib.idle_add(lambda: round_corners(m) and False))
        return widget
    A.theme.round_menu = round_menu
    for name in ("show_all", "show", "run"):               # a title bar has to be there before the window is first shown
        real = getattr(Gtk.Dialog, name)

        def go(self, *a, real=real):
            fit_dialog(self)
            return real(self, *a)
        setattr(Gtk.Dialog, name, go)

    bar = A.build_menubar

    def build_menubar(win, kind):
        """On a narrow screen the menu bar slides sideways like the toolbar."""
        sw = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER, hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        sw.set_propagate_natural_height(True)
        sw.add(bar(win, kind))
        return sw
    A.build_menubar = build_menubar
