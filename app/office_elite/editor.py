"""Base class for the four editor views."""
from gi.repository import Gdk, GLib, Gtk

from . import core, host
from .picklist import PickList, font_preview
from .textlayout import families, load_pixbuf
from .widgets import ColorButton, Form, css, message, tool_button

SIZES = ["8", "9", "10", "11", "12", "14", "16", "18", "20", "24", "28", "32", "36", "44", "54", "72", "96"]


class EditorView(Gtk.Box):
    """One open item. Commands are methods named cmd_<action>; the window routes menus and keys to them."""
    icon = "new"

    def __init__(self, app, window, session):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app, self.win, self.session = app, window, session
        self._sync_guard = False
        self.toolbar = css(Gtk.Box(spacing=1), "chrome")
        self.toolbar.set_property("margin", 0)
        holder = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER, hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        holder.set_propagate_natural_height(True)
        holder.add(self.toolbar)
        holder.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)

        def wheel(w, e):                    # narrow windows: the wheel slides the toolbar sideways
            ok, dx, dy = e.get_scroll_deltas()
            d = (dx or dy) if ok else {Gdk.ScrollDirection.UP: -1, Gdk.ScrollDirection.DOWN: 1}.get(e.direction, 0)
            h = w.get_hadjustment()
            h.set_value(h.get_value() + d * 80)
            return True
        holder.connect("scroll-event", wheel)
        self.pack_start(holder, False, False, 0)
        self.buttons = {}
        session.undo.on_change = self.on_undo_change

    # -- shared toolbar pieces
    def add_common(self):
        for icon, tip, name in (("save", "Save (Ctrl+S)", "save"), ("print", "Print preview (Ctrl+Shift+P)", "preview"),
                                ("undo", "Undo (Ctrl+Z)", "undo"), ("redo", "Redo (Ctrl+Shift+Z)", "redo")):
            self.tool(icon, tip, name)
        self.sep()

    def tool(self, icon, tip, name, toggle=False, callback=None):
        def go():
            if not self._sync_guard:
                (callback or (lambda: self.win.run_command(name)))()
        b = tool_button(icon, tip, go, toggle, {"slideshow": "go"}.get(name))
        self.buttons[name] = b
        self.toolbar.pack_start(b, False, False, 0)
        return b

    def sep(self):
        self.toolbar.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 0)

    def font_controls(self, on_font, on_size, font_width=150):
        self.font_box = PickList("Font", True, int(font_width / 9), font_preview, 250)
        for f in families():
            self.font_box.append(f)
        self.size_box = PickList("Font size", True, 4)
        for s in SIZES:
            self.size_box.append(s)

        def font_done(_, t):
            t = next((f for f in families() if f.lower() == t.lower()), None)
            if t:
                on_font(t)
                self.focus_canvas()

        def size_done(_, t):
            try:
                v = float(t.replace(",", "."))
            except ValueError:
                return
            if 1 <= v <= 400:
                on_size(int(v) if v == int(v) else v)
                self.focus_canvas()
        for box, done in ((self.font_box, font_done), (self.size_box, size_done)):
            box.connect("picked", done)
            self.toolbar.pack_start(box, False, False, 1)

    def show_font(self, font, size):
        if not self.font_box.entry.has_focus():
            self.font_box.set_text(font or "")
        if not self.size_box.entry.has_focus():
            self.size_box.set_text(("%g" % size) if size else "")

    def set_toggle(self, name, on):
        b = self.buttons.get(name)
        if b and b.get_active() != bool(on):
            self._sync_guard = True
            b.set_active(bool(on))
            self._sync_guard = False

    def color_button(self, caption, tip, callback, allow_none=True, color=None):
        b = ColorButton(caption, tip, lambda c: (callback(c), self.focus_canvas()), allow_none, color)
        self.toolbar.pack_start(b, False, False, 0)
        return b

    # -- hooks
    def focus_canvas(self):
        pass

    def on_undo_change(self):
        if self.win:
            self.win.sync_state()

    def status(self):
        return ""

    def ready_to_save(self):
        """Commit anything still being typed."""

    def cmd_undo(self):
        self.session.undo.undo()

    def cmd_redo(self):
        self.session.undo.redo()

    def menu_state(self):
        """Names of the commands that are switched on right now."""
        return {n for n, b in self.buttons.items() if isinstance(b, Gtk.ToggleButton) and b.get_active()}

    def closed(self):
        pass

    # -- pictures
    def pick_image(self):
        path = self.win.choose_open("Insert picture", [("Pictures", ["*.png", "*.jpg", "*.jpeg", "*.gif", "*.bmp",
                                                                    "*.webp", "*.svg", "*.tif", "*.tiff"])])
        return self.read_image(path) if path else None

    def read_image(self, path):
        """Embed a picture file. Returns (media key, width px, height px)."""
        try:
            with open(path, "rb") as f:
                data = f.read()
            pb = load_pixbuf(data)
            return self.session.media.add(data), pb.get_width(), pb.get_height()
        except (OSError, GLib.Error, core.OfficeError) as e:
            message(self.win, "That picture could not be opened", getattr(e, "message", str(e)), Gtk.MessageType.ERROR)
            return None

    def open_link(self, url):
        if url.lower().startswith(("http://", "https://", "mailto:")):
            try:
                host.open_address(url)
            except OSError as e:
                message(self.win, "The link could not be opened", str(e))
        else:
            message(self.win, "Link not opened", "Office Elite opens web and email links only.")


def form(parent, *a, **k):
    return Form(parent, *a, **k).run()
