"""Application, main window, menus, file handling, preview and recovery."""
import os
import sys
import time
from pathlib import Path

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, PRGNAME, VERSION, core, host, icons, interchange, menus, templates, theme  # noqa: E402
from .textmodel import TABLE_LOOKS  # noqa: E402
from .widgets import Canvas, ask, css, icon_image, label, message, section, text_button, tool_button  # noqa: E402

NAMES = {"document": "Document", "spreadsheet": "Spreadsheet", "presentation": "Presentation", "image": "Image", "pdf": "PDF"}
TAB_ICON = {"document": "justify", "spreadsheet": "table", "presentation": "textbox", "image": "image", "pdf": "pdf"}

ACCELS = {
    "app.new-document": "<Primary>n", "app.new-spreadsheet": "<Primary><Shift>n", "app.open-file": "<Primary>o",
    "app.quit": "<Primary>q",
    "win.save": "<Primary>s", "win.save-as": "<Primary><Shift>s", "win.export-pdf": "<Primary><Shift>e",
    "win.print": "<Primary>p", "win.preview": "<Primary><Shift>p", "win.close-tab": "<Primary>w",
    "win.undo": "<Primary>z", "win.redo": ["<Primary><Shift>z", "<Primary>y"], "win.cut": "<Primary>x",
    "win.copy": "<Primary>c", "win.paste": "<Primary>v", "win.paste-plain": "<Primary><Shift>v",
    "win.select-all": "<Primary>a", "win.find": "<Primary>f", "win.bold": "<Primary>b", "win.italic": "<Primary>i",
    "win.underline": "<Primary>u", "win.align-left": "<Primary>l", "win.align-center": "<Primary>e",
    "win.align-right": "<Primary>r", "win.align-justify": "<Primary>j", "win.insert-link": "<Primary>k",
    "win.page-break": "<Primary>Return", "win.zoom-in": ["<Primary>plus", "<Primary>equal", "<Primary>KP_Add"],
    "win.zoom-out": ["<Primary>minus", "<Primary>KP_Subtract"], "win.zoom-reset": "<Primary>0", "win.zoom-fit": "<Primary>9",
    "win.next-tab": ["<Primary>Page_Down", "<Primary>Tab"], "win.prev-tab": ["<Primary>Page_Up", "<Primary><Shift>Tab"],
    "win.fill-down": "<Primary>d", "win.fill-right": "<Primary>r", "win.new-slide": "<Primary>m",
    "win.duplicate": "<Primary>d", "win.slideshow": "F5", "win.slideshow-here": "<Shift>F5",
    "win.deselect": "<Primary>d", "win.invert-selection": "<Primary><Shift>i", "win.new-layer": "<Primary><Shift>n",
    "win.layer-duplicate": "<Primary>j", "win.free-transform": "<Primary>t", "win.levels": "<Primary>l",
    "win.hue-sat": "<Primary>u", "win.invert-colors": "<Primary>i", "win.merge-down": "<Primary>e",
    "win.bring-forward": "<Primary>bracketright", "win.send-backward": "<Primary>bracketleft",
    "win.full-screen": "F11", "win.recalculate": "F9",
}

ZOOM = [("Zoom In", "zoom-in"), ("Zoom Out", "zoom-out"), ("Normal Size", "zoom-reset"), ("Fit", "zoom-fit"),
        None, ("Full Screen", "full-screen"), ("Next Tab", "next-tab"), ("Previous Tab", "prev-tab")]
EDIT = [("Undo", "undo"), ("Redo", "redo"), None, ("Cut", "cut"), ("Copy", "copy"), ("Paste", "paste")]
TEXT = [("Bold", "bold"), ("Italic", "italic"), ("Underline", "underline")]
MENUS = {
    None: [],
    "document": [
        ("Edit", EDIT + [("Paste Without Formatting", "paste-plain"), None, ("Select All", "select-all"),
                         ("Find and Replace\u2026", "find")]),
        ("View", ZOOM + [None, ("Style Boxes On or Off", "previews")]),
        ("Insert", [("Picture\u2026", "insert-image"), ("Scan\u2026", "insert-scan"), ("Table\u2026", "insert-table"), ("Link\u2026", "insert-link"),
                    ("Citation\u2026", "insert-cite"), ("Sources\u2026", "sources"),
                    ("Page Break", "page-break"), ("Page Numbers On or Off", "page-numbers")]),
        ("Format", TEXT + [("Strikethrough", "strike"), ("Superscript", "superscript"), ("Subscript", "subscript"),
                           ("Clear Formatting", "clear-format"), None, ("Align Left", "align-left"), ("Center", "align-center"),
                           ("Align Right", "align-right"), ("Justify", "align-justify"), None, ("Bulleted List", "bullets"),
                           ("Numbered List", "numbers"), ("Increase Indent", "indent"), ("Decrease Indent", "outdent"), None,
                           ("MLA Paper", "paper-mla"), ("APA Paper", "paper-apa"), ("Chicago Paper", "paper-chicago"), ("No Paper Style", "paper-none"),
                           ("Paragraph\u2026", "paragraph"), ("Picture Size\u2026", "image-size"),
                           ("Page Setup\u2026", "page-setup")]),
        ("Table", [("Insert Table\u2026", "insert-table"), None, ("Row Above", "row-above"), ("Row Below", "row-below"),
                   ("Column Left", "col-left"), ("Column Right", "col-right"), None, ("Delete Row", "row-delete"),
                   ("Delete Column", "col-delete"), ("Delete Table", "table-delete"), None,
                   ("Table Settings\u2026", "table-props")] + [(f"{t} Table", f"table-look-{i}") for i, (t, _) in enumerate(TABLE_LOOKS)])],
    "spreadsheet": [
        ("Edit", EDIT + [("Paste Values Only", "paste-plain"), ("Clear Contents", "clear"), None, ("Fill Down", "fill-down"),
                         ("Fill Right", "fill-right"), ("Select All", "select-all"), ("Find\u2026", "find")]),
        ("View", ZOOM + [None, ("Freeze at This Cell", "freeze"), ("Unfreeze", "unfreeze")]),
        ("Insert", [("Row Above", "row-above"), ("Row Below", "row-below"), ("Column Left", "col-left"),
                    ("Column Right", "col-right"), None, ("Chart\u2026", "insert-chart"), ("Sum", "sum"), ("Sheet", "new-sheet")]),
        ("Format", TEXT + [None, ("Align Left", "align-left"), ("Center", "align-center"), ("Align Right", "align-right"),
                           ("Wrap Text", "wrap"), None, ("Number Format\u2026", "number-format"), ("Borders", "borders"),
                           ("Clear Formatting", "clear-format"), None, ("Column Width\u2026", "col-width"),
                           ("Row Height\u2026", "row-height"), ("Page Setup\u2026", "page-setup")]),
        ("Data", [("Sort Ascending", "sort-asc"), ("Sort Descending", "sort-desc"), ("Filter On or Off", "filter"),
                  None, ("Recalculate", "recalculate")]),
        ("Sheet", [("New Sheet", "new-sheet"), ("Rename\u2026", "rename-sheet"), ("Duplicate Sheet", "copy-sheet"),
                   ("Move Left", "sheet-left"), ("Move Right", "sheet-right"), ("Delete Sheet", "delete-sheet"), None,
                   ("Delete Rows", "row-delete"), ("Delete Columns", "col-delete")])],
    "presentation": [
        ("Edit", EDIT + [("Duplicate", "duplicate"), ("Delete", "delete"), ("Select All", "select-all")]),
        ("View", ZOOM + [None, ("Start Slideshow", "slideshow"), ("Slideshow From This Slide", "slideshow-here")]),
        ("Insert", [("New Slide", "new-slide"), ("Text Box", "insert-textbox"), ("Picture\u2026", "insert-image"),
                    ("Scan\u2026", "insert-scan"), None, ("Rectangle", "shape-rect"), ("Rounded Rectangle", "shape-round"), ("Ellipse", "shape-ellipse"),
                    ("Triangle", "shape-triangle"), ("Star", "shape-star"), ("Line", "shape-line"), ("Arrow", "shape-arrow")]),
        ("Format", TEXT + [None, ("Align Text Left", "align-left"), ("Center Text", "align-center"),
                           ("Align Text Right", "align-right"), ("Bulleted List", "bullets"), ("Numbered List", "numbers"), None,
                           ("Size and Position\u2026", "object-size"), ("Theme\u2026", "theme"), ("Slide Background\u2026", "background"),
                           ("Slide Size\u2026", "slide-size")]),
        ("Arrange", [("Bring Forward", "bring-forward"), ("Send Backward", "send-backward"), ("Bring to Front", "bring-front"),
                     ("Send to Back", "send-back"), None, ("Align Left Edges", "obj-left"), ("Align Centers", "obj-center"),
                     ("Align Right Edges", "obj-right"), ("Align Tops", "obj-top"), ("Align Middles", "obj-middle"),
                     ("Align Bottoms", "obj-bottom")]),
        ("Slide", [("New Slide", "new-slide"), ("Duplicate Slide", "duplicate-slide"), ("Delete Slide", "delete-slide"), None,
                   ("Move Up", "slide-up"), ("Move Down", "slide-down"), ("Change Layout\u2026", "layout")])],
    "image": [
        ("Edit", EDIT + [("Fill Selection", "fill-selection"), ("Clear Selection", "clear"), None,
                         ("Free Transform", "free-transform")]),
        ("View", ZOOM),
        ("Image", [("Image Size\u2026", "image-size"), ("Canvas Size\u2026", "canvas-size"), ("Crop to Selection", "crop-selection"),
                   None, ("Rotate 90\u00b0 Right", "rotate-right"), ("Rotate 90\u00b0 Left", "rotate-left"),
                   ("Flip Horizontal", "flip-h"), ("Flip Vertical", "flip-v")]),
        ("Layer", [("New Layer", "new-layer"), ("Place Picture as Layer\u2026", "insert-image"), ("Duplicate Layer", "layer-duplicate"),
                   ("Delete Layer", "layer-delete"), ("Layer Options\u2026", "layer-options"), None, ("Move Up", "layer-up"),
                   ("Move Down", "layer-down"), ("Merge Down", "merge-down"), ("Flatten Image", "flatten"), None,
                   ("Add Mask From Selection", "mask-add"), ("Edit Mask or Layer", "mask-edit"), ("Apply Mask", "mask-apply"),
                   ("Delete Mask", "mask-delete")]),
        ("Select", [("All", "select-all"), ("Deselect", "deselect"), ("Invert", "invert-selection"),
                    ("Feather\u2026", "feather"), ("Grow or Shrink\u2026", "grow")]),
        ("Adjust", [("Brightness and Contrast\u2026", "bright-contrast"), ("Levels\u2026", "levels"), ("Exposure\u2026", "exposure"),
                    ("Hue and Saturation\u2026", "hue-sat"), ("Color Balance\u2026", "color-balance"),
                    ("Black and White", "black-white"), ("Sepia", "sepia"), ("Invert Colors", "invert-colors"),
                    ("Posterize\u2026", "posterize"), ("Threshold\u2026", "threshold")]),
        ("Filter", [("Gaussian Blur\u2026", "blur"), ("Sharpen\u2026", "sharpen"), ("Add Noise\u2026", "noise"),
                    ("Reduce Noise", "median"), ("Pixelate\u2026", "pixelate"), ("Find Edges", "edges"), ("Emboss", "emboss"),
                    ("Vignette\u2026", "vignette")])],
    "pdf": [
        ("Edit", EDIT + [("Delete", "delete"), ("Select All", "select-all"), None, ("Change Words on the Page", "edit-text"), None, ("Find\u2026", "find")]),
        ("View", ZOOM + [None, ("Go to Page\u2026", "go-page"), ("Page Pictures On or Off", "thumbnails")]),
        ("Insert", [("Words", "insert-textbox"), ("Signature\u2026", "sign"), ("Picture\u2026", "insert-image"), None,
                    ("Scan Pages\u2026", "insert-scan"), ("Pages From Files\u2026", "page-insert"), ("Blank Page", "page-blank")]),
        ("Mark", [("Highlight", "mark-highlight"), ("Underline", "mark-underline"), ("Strike Out", "mark-strike"), ("Note", "mark-note"),
                  ("Draw", "mark-ink"), ("Rectangle", "shape-rect"), ("Ellipse", "shape-ellipse"), ("Line", "shape-line"), ("Arrow", "shape-arrow"),
                  ("Black Out", "black-out")]),
        ("Pages", [("Turn Right", "rotate-right"), ("Turn Left", "rotate-left"), ("Move Up", "page-up"), ("Move Down", "page-down"),
                   ("Delete", "page-delete"), ("Save as Separate File", "page-extract"), ("Split Into Files\u2026", "page-split")]),
        ("Tools", [("Recognize Text\u2026", "recognize"), ("Open as a Document", "to-document"), None, ("Password\u2026", "password")])],
}


def view_class(kind):
    if kind == "document":
        from .docedit import DocumentView as V
    elif kind == "spreadsheet":
        from .sheetedit import SheetView as V
    elif kind == "presentation":
        from .slideedit import SlideView as V
    elif kind == "pdf":
        from .pdfedit import PdfView as V
    else:
        from .imageedit import ImageView as V
    return V


def menu_lists(kind):
    """[(name, [(text, command) or None])] of the menu bar."""
    files = [("New Document\u2026", "app.new-document"), ("New Spreadsheet\u2026", "app.new-spreadsheet"),
             ("New Presentation\u2026", "app.new-presentation"), ("New Image\u2026", "app.new-image"), None, ("Scan to PDF\u2026", "app.scan"),
             ("Combine PDFs\u2026", "app.combine"), None, ("Open\u2026", "app.open-file")]
    if kind:
        files += [None, ("Save", "save"), ("Save As\u2026", "save-as"), ("Export\u2026", "export"), ("Export PDF\u2026", "export-pdf"),
                  None, ("Print Preview", "preview"), ("Print\u2026", "print"), None, ("Close", "close-tab")]
    files += [None, ("Quit", "app.quit")]
    helps = [("Keyboard Shortcuts", "app.shortcuts"), ("About", "app.about")]
    return [("File", files)] + MENUS[kind] + [("Help", helps)]


def build_menubar(win, kind):
    bar = Gtk.MenuBar()
    for name, items in menu_lists(kind):
        it = Gtk.MenuItem(label=name)
        sub, look = menus.build(win, kind, name, items, ACCELS), it.get_style_context()
        it.set_submenu(sub)
        theme.round_menu(sub)
        sub.connect("show", lambda _, c=look: c.add_class("open"))         # the button stays pressed in while its menu is open
        sub.connect("hide", lambda _, c=look: c.remove_class("open"))
        bar.append(it)
    return bar


def all_commands():
    out = {"save", "save-as", "export", "export-pdf", "preview", "print", "close-tab", "full-screen", "next-tab", "prev-tab"}
    for bar in MENUS.values():
        for _, items in bar:
            out |= {i[1] for i in items if i}
    return out


THUMB = {"document": (118, 86), "spreadsheet": (150, 80), "presentation": (142, 80), "pdf": (118, 76)}


def gallery(kind, chosen):
    """(row of templates with their first page, first button)"""
    row = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=10, row_spacing=8, homogeneous=True, min_children_per_line=2,
                      max_children_per_line=6, halign=Gtk.Align.START)
    first = None
    for key, name, about in templates.LIST[kind]:
        b = css(Gtk.Button(), "tile", "template")
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        img = Gtk.Image()
        w, h = THUMB[kind]
        img.set_size_request(w, h)

        def fill(i=img, key=key, w=w, h=h):
            i.set_from_surface(templates.picture(kind, key, w, h, i.get_scale_factor()))
            return False
        GLib.idle_add(fill)
        v.add(img)
        v.add(label(name, "heading", xalign=.5))
        v.add(label(about, "dim", xalign=.5))
        b.add(v)
        b.get_accessible().set_name(f"{name}: {about}")
        b.connect("clicked", lambda _, key=key: chosen(kind, key))
        row.add(b)
        first = first or b
    for c in row.get_children():
        c.set_can_focus(False)
    return row, first


class StartPage(Gtk.ScrolledWindow):
    def __init__(self, win):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        self.win = win
        outer = css(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, halign=Gtk.Align.FILL), "start")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, halign=Gtk.Align.CENTER, margin=18)
        outer.pack_start(box, True, True, 0)
        box.add(label("What would you like to make?", "hero", xalign=0))
        self.first = None
        for kind, head in (("document", "Documents"), ("spreadsheet", "Spreadsheets"), ("presentation", "Presentations"), ("pdf", "PDF and scans")):
            box.add(section(head))
            row, first = gallery(kind, lambda k, key: win.app.create(k, key))
            box.add(row)
            self.first = self.first or first
        self.drafts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add(self.drafts)
        self.recent = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add(self.recent)
        self.add(outer)
        self.refresh()

    def refresh(self):
        for b in (self.drafts, self.recent):
            for c in b.get_children():
                c.destroy()
        drafts = self.win.app.drafts
        if drafts:
            self.drafts.add(section("Unsaved work from last time"))
            for d in drafts:
                row = Gtk.Box(spacing=8)
                when = time.strftime("%b %d, %H:%M", time.localtime(d["time"]))
                row.pack_start(icon_image(TAB_ICON[d["kind"]]), False, False, 0)
                row.pack_start(label(f"{d['title']}   \u2013   {when}"), True, True, 0)
                row.add(text_button("Recover", lambda d=d: self.win.app.recover(d)))
                row.add(text_button("Discard", lambda d=d: self.win.app.discard(d)))
                self.drafts.add(row)
        paths = self.win.app.prefs.recent()
        if paths:
            self.recent.add(section("Recent files"))
            lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            for p in paths[:10]:
                h = Gtk.Box(spacing=10, margin=7)
                h.pack_start(icon_image("folder"), False, False, 0)
                h.pack_start(label(Path(p).name), False, False, 0)
                folder = label(str(Path(p).parent).replace(str(Path.home()), "~"), "dim")
                folder.set_ellipsize(3)
                h.pack_start(folder, True, True, 0)
                r = Gtk.ListBoxRow()
                r.add(h)
                r.path = p
                lb.add(r)
            lb.connect("row-activated", lambda _, r: self.win.open_path(r.path))
            self.recent.add(lb)
        self.show_all()


class PreviewWindow(Gtk.Window):
    """Every page exactly as it prints and exports."""

    def __init__(self, win, session):
        super().__init__(title=f"Print preview \u2013 {session.title}", transient_for=win, destroy_with_parent=True)
        css(self, "oe")
        self.set_default_size(820, 860)
        self.pages, self.zoom = session.print_pages(), 1.0
        bar = css(Gtk.Box(spacing=6), "chrome")
        n = len(self.pages)
        bar.pack_start(label(f"  {n} page{'' if n == 1 else 's'}"), False, False, 4)
        for i, t, k in (("add", "Zoom in", 1.2), (None, "", 0), ("find", "Zoom out", 1 / 1.2)):
            if i:
                bar.pack_start(text_button("+" if k > 1 else "\u2013", lambda k=k: self.set_zoom(self.zoom * k)), False, False, 0)
        bar.pack_end(text_button("Close", self.destroy), False, False, 6)
        bar.pack_end(text_button("Export PDF\u2026", lambda: win.run_command("export-pdf")), False, False, 0)
        bar.pack_end(text_button("Print\u2026", lambda: win.run_command("print")), False, False, 0)
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        v.pack_start(bar, False, False, 0)
        self.canvas = Canvas(self.paint)
        self.canvas.on_zoom = lambda d, x, y: self.set_zoom(self.zoom * (1.1 if d > 0 else 1 / 1.1))
        v.pack_start(self.canvas, True, True, 0)
        self.add(v)
        self.connect("key-press-event", lambda _, e: e.keyval == Gdk.KEY_Escape and (self.destroy() or True))
        self.set_zoom(1.0)
        self.show_all()

    def set_zoom(self, z):
        self.zoom = max(.2, min(4, z))
        self.canvas.set_size(max(p[0] for p in self.pages) * self.zoom + 40,
                             sum(p[1] * self.zoom + 20 for p in self.pages) + 20)

    def paint(self, cr, w, h):
        cr.set_source_rgb(.557, .588, .604)
        cr.paint()
        y = 20 - self.canvas.sy
        for pw, ph, draw in self.pages:
            if y > h:
                break
            if y + ph * self.zoom > 0:
                cr.save()
                cr.translate(round(max(20, (w - pw * self.zoom) / 2) - self.canvas.sx), round(y))
                cr.scale(self.zoom, self.zoom)
                cr.rectangle(0, 0, pw, ph)
                cr.clip()
                cr.set_source_rgb(1, 1, 1)
                cr.paint()
                draw(cr)
                cr.restore()
            y += ph * self.zoom + 20


class OfficeWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=APP_NAME)
        self.app = app
        self.set_show_menubar(False)
        css(self, "oe")
        w, h = app.prefs.get("size", [1360, 860])
        self.set_default_size(max(640, w), max(420, h))
        if app.prefs.get("maximized"):
            self.maximize()
        self.set_icon_list([Gdk.pixbuf_get_from_surface(icons.app_icon(s), 0, 0, s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(self.box)
        self.menubar = None
        self.kind = 0
        self.info = Gtk.InfoBar(show_close_button=True, no_show_all=True)
        self.info_label = label("", wrap=True)
        self.info_label.show()
        self.info.get_content_area().add(self.info_label)
        self.info.connect("response", lambda *_: self.info.hide())
        self.nb = Gtk.Notebook(scrollable=True)
        self.nb.connect("switch-page", lambda _, p, n: GLib.idle_add(self.sync_tab))
        self.status = css(Gtk.Label(xalign=0), "status")
        self.box.pack_end(self.status, False, False, 0)
        self.box.pack_end(self.nb, True, True, 0)
        self.box.pack_end(self.info, False, False, 0)
        for name in sorted(all_commands()):
            if "." not in name:
                a = Gio.SimpleAction.new(name, None)
                a.connect("activate", lambda _, __, n=name: self.run_command(n))
                self.add_action(a)
        self.start = StartPage(self)
        self.nb.append_page(self.start, label("Start"))    # stands behind the tabs; seen only when nothing is open
        self.connect("delete-event", lambda *_: not self.close_all())
        self.connect("key-press-event", self._keys)
        self.connect("window-state-event", self._state)
        self.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.drag_dest_add_uri_targets()
        self.connect("drag-data-received", self._dropped)
        self.is_full = False
        self.sync_tab()
        self.show_all()
        self.start.first.grab_focus()

    # -- plumbing
    def _dropped(self, w, ctx, x, y, data, info, t):
        for u in data.get_uris():
            p = Gio.File.new_for_uri(u).get_path()
            if p:
                self.open_path(p)

    def _state(self, w, e):
        self.is_full = bool(e.new_window_state & Gdk.WindowState.FULLSCREEN)
        if e.changed_mask & Gdk.WindowState.MAXIMIZED:
            self.app.prefs.set("maximized", bool(e.new_window_state & Gdk.WindowState.MAXIMIZED))

    def _keys(self, w, e):
        """Text fields get their own editing keys before the window's shortcuts do."""
        f = self.get_focus()
        if isinstance(f, (Gtk.Editable, Gtk.TextView)):
            if self.propagate_key_event(e):
                return True
        if e.keyval == Gdk.KEY_Escape and self.is_full:
            self.unfullscreen()
            return True
        return False

    @property
    def view(self):
        p = self.nb.get_nth_page(self.nb.get_current_page())
        return p if hasattr(p, "session") else None

    def views(self):
        return [p for p in (self.nb.get_nth_page(i) for i in range(self.nb.get_n_pages())) if hasattr(p, "session")]

    def run_command(self, name):
        meth = getattr(self, "do_" + name.replace("-", "_") + "_cmd", None)
        if meth:
            return meth()
        v = self.view
        fn = v and getattr(v, "cmd_" + name.replace("-", "_"), None)
        if fn:
            try:
                fn()
            except core.OfficeError as e:
                message(self, "That did not work", str(e), Gtk.MessageType.WARNING)
            self.sync_state()

    def sync_tab(self):
        some = bool(self.views())
        self.start.set_visible(not some)                   # documents have the window to themselves
        self.nb.set_show_tabs(some)
        self.status.set_visible(some)
        v = self.view
        kind = v.session.kind if v else None
        if kind != self.kind:
            ctx = self.nb.get_style_context()
            if self.kind:
                ctx.remove_class(f"kind-{self.kind}")
            if kind:
                ctx.add_class(f"kind-{kind}")
            self.kind = kind
            if self.menubar:
                self.menubar.destroy()
            self.menubar = build_menubar(self, kind)
            self.box.pack_start(self.menubar, False, False, 0)
            self.box.reorder_child(self.menubar, 0)
            self.menubar.show_all()
            for name in self.list_actions():
                self.lookup_action(name).set_enabled(bool(v) and (
                    hasattr(v, "cmd_" + name.replace("-", "_")) or hasattr(self, "do_" + name.replace("-", "_") + "_cmd")))
        for n in ("next-tab", "prev-tab", "full-screen"):
            self.lookup_action(n).set_enabled(True)
        if v:
            v.focus_canvas()
        else:
            self.start.refresh()
        self.sync_state()
        return False

    def sync_state(self):
        v = self.view
        if v:
            u = v.session.undo
            self.lookup_action("undo").set_enabled(u.can_undo or getattr(v, "local_undo", False))
            self.lookup_action("redo").set_enabled(u.can_redo)
            for n, on in (("undo", u.can_undo), ("redo", u.can_redo)):
                if n in v.buttons:
                    v.buttons[n].set_sensitive(on)
            self.status.set_text(v.status())
        else:
            self.status.set_text("")
        for x in self.views():
            t = ("\u25cf " if x.session.dirty else "") + x.session.title
            if x.tab_label.get_text() != t:
                x.tab_label.set_text(t)
                x.tab_label.set_tooltip_text(x.session.path or "Not saved yet")

    # -- tabs
    def add_session(self, session):
        v = view_class(session.kind)(self.app, self, session)
        tab = Gtk.Box(spacing=6)
        tab.add(icon_image(TAB_ICON[session.kind], 16))
        v.tab_label = Gtk.Label(label=session.title)
        tab.add(v.tab_label)
        b = tool_button("close", "Close this tab", lambda: self.close_view(v))
        tab.add(b)
        tab.show_all()
        v.show_all()
        n = self.nb.append_page(v, tab)
        self.nb.set_tab_reorderable(v, True)
        self.nb.set_current_page(n)
        if session.report:
            shown = session.report[:6]
            more = len(session.report) - len(shown)
            self.notify("Some things in this file could not be brought in exactly:\n\u2022 " + "\n\u2022 ".join(shown)
                        + (f"\n\u2022 and {more} more" if more else "")
                        + "\nThe original file is unchanged; saving creates a new Office Elite file.", True)
        elif getattr(session, "notice", None):
            self.notify(session.notice)
        self.sync_tab()
        return v

    def notify(self, text, warn=False):
        self.info.set_message_type(Gtk.MessageType.WARNING if warn else Gtk.MessageType.INFO)
        self.info_label.set_text(text)
        self.info.show()

    def open_path(self, path):
        path = os.path.abspath(path)
        for v in self.views():
            if v.session.path and os.path.realpath(v.session.path) == os.path.realpath(path):
                self.nb.set_current_page(self.nb.page_num(v))
                return v
        s = self._read(path)
        if s is None:
            return None
        self.app.prefs.add_recent(path)
        return self.add_session(s)

    def _read(self, path):
        """The session of a file, asking for its password if it has one. None when it cannot be opened."""
        password, note = "", None
        while True:
            try:
                return interchange.open_any(path, password)
            except core.OfficeError as e:
                if not hasattr(e, "wrong"):
                    message(self, f"\u201c{Path(path).name}\u201d could not be opened", str(e), Gtk.MessageType.ERROR)
                    return None
                note = "That password did not open it. Try again." if e.wrong else "Type its password to open it."
            password = self._ask_password(Path(path).name, note)
            if not password:
                return None

    def _ask_password(self, name, note):
        d = css(Gtk.Dialog(title="Password needed", transient_for=self, modal=True), "oe")
        d.add_button("Cancel", Gtk.ResponseType.CANCEL)
        css(d.add_button("Open", Gtk.ResponseType.OK), "suggested-action").set_can_default(True)
        d.set_default_response(Gtk.ResponseType.OK)
        area = d.get_content_area()
        area.set_property("margin", 14)
        area.set_spacing(10)
        area.add(label(f"\u201c{name}\u201d is locked. {note}", wrap=True))
        e = Gtk.Entry(visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD, activates_default=True, width_chars=32)
        area.add(e)
        d.show_all()
        got = e.get_text() if d.run() == Gtk.ResponseType.OK else None
        d.destroy()
        return got

    def read_pdf(self, path):
        """A PDF session of a PDF file or a picture, for adding its pages. None when it cannot be read."""
        from . import pdfdoc
        try:
            if interchange.identify(path) == "picture":
                with open(path, "rb") as f:
                    data = f.read()
                pb = pdfdoc.pixbuf_of(data)
                w, h = pb.get_width(), pb.get_height()
                k = min(612 / w, 792 / h) if h >= w else min(792 / w, 612 / h)
                s = pdfdoc.PdfSession()
                s.main = s.add_blob(pdfdoc.pdf_of_pictures([(data, w * k, h * k)]))
                s.pages = (pdfdoc.Page(s.main, 0),)
                return s
        except (OSError, core.OfficeError) as e:
            message(self, f"\u201c{Path(path).name}\u201d could not be opened", str(e), Gtk.MessageType.ERROR)
            return None
        s = self._read(path)
        if s is not None and s.kind != "pdf":
            message(self, f"\u201c{Path(path).name}\u201d is not a PDF or a picture", "Export it as PDF first, then add it.")
            return None
        if s is not None and "edit" in s.locked:
            message(self, f"\u201c{Path(path).name}\u201d was not added", "The owner of that file does not allow its pages to be used elsewhere.")
            return None
        return s

    def confirm_close(self, v):
        """True when the tab may go."""
        v.ready_to_save()
        if not v.session.dirty:
            return True
        self.nb.set_current_page(self.nb.page_num(v))
        r = ask(self, f"Save changes to \u201c{v.session.title}\u201d?", "Changes you have not saved will be lost.",
                ["Don\u2019t Save", "Cancel", "Save"], 2)
        if r == 0:
            return True
        return r == 2 and self.save(v)

    def close_view(self, v):
        if self.confirm_close(v):
            self._drop(v)

    def _drop(self, v):
        core.drop_recovery(v.session)
        v.closed()
        if len(self.views()) == 1:
            self.start.show()
        self.nb.remove_page(self.nb.page_num(v))
        v.destroy()
        self.info.hide()
        self.sync_tab()

    def close_all(self):
        for v in self.views():
            if not self.confirm_close(v):
                return False
            self._drop(v)
        if not self.is_maximized() and not self.is_full:
            self.app.prefs.set("size", list(self.get_size()))
        return True

    # -- file dialogs
    def _chooser(self, title, action, ok, filters):
        d = Gtk.FileChooserDialog(title=title, transient_for=self, modal=True, action=action)
        css(d, "oe")
        d.add_buttons("Cancel", Gtk.ResponseType.CANCEL, ok, Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.OK)
        for name, pats in filters:
            f = Gtk.FileFilter()
            f.set_name(name)
            for p in pats:
                f.add_pattern(p)
                f.add_pattern(p.upper())
            d.add_filter(f)
        folder = self.app.prefs.get("folder")
        d.set_current_folder(folder if folder and os.path.isdir(folder) else str(core.documents_dir()))
        return d

    def choose_open(self, title, filters, multiple=False):
        d = self._chooser(title, Gtk.FileChooserAction.OPEN, "Open", filters + [("All files", ["*"])])
        d.set_select_multiple(multiple)
        r = d.run()
        out = d.get_filenames() if r == Gtk.ResponseType.OK else []
        d.destroy()
        if out:
            self.app.prefs.set("folder", os.path.dirname(out[0]))
        return out if multiple else (out[0] if out else None)

    def choose_save(self, title, name, formats, folder=None):
        """formats: [(".ext", description)], the usual one first. The name follows the format picked in the list."""
        d = self._chooser(title, Gtk.FileChooserAction.SAVE, "Save", [(f"{t} (*{e})", ["*" + e]) for e, t in formats])
        d.set_do_overwrite_confirmation(True)
        if folder and os.path.isdir(folder):
            d.set_current_folder(folder)
        d.set_current_name(name + formats[0][0])
        kinds = dict(zip((f.get_name() for f in d.list_filters()), (e for e, _ in formats)))
        now = lambda: kinds.get(d.get_filter().get_name() if d.get_filter() else None, formats[0][0])

        def switched(*_):
            n = d.get_current_name() or ""
            stem = next((n[:-len(e)] for e, _ in formats if n.lower().endswith(e)), n)
            d.set_current_name(stem + now())
        d.connect("notify::filter", switched)
        while True:
            if d.run() != Gtk.ResponseType.OK:
                d.destroy()
                return None
            p = d.get_filename()
            if p and not p.lower().endswith(tuple(e for e, _ in formats)):
                p += now()
                if os.path.exists(p):               # the chooser only asked about the name without the extension
                    d.set_filename(p)
                    if ask(d, f"Replace \u201c{Path(p).name}\u201d?", "A file with that name already exists.",
                           ["Cancel", "Replace"], 0) != 1:
                        continue
            if p:
                break
        d.destroy()
        self.app.prefs.set("folder", os.path.dirname(p))
        return p

    def save(self, v, path=None):
        s = v.session
        v.ready_to_save()
        path = path or s.path
        if not path:
            return self.save_as(v)
        if hasattr(v, "confirm_save") and not v.confirm_save():
            return False
        if s.foreign and path == s.path:
            r = ask(self, f"Save over \u201c{Path(path).name}\u201d?", "This file was made in another program. Office Elite writes the whole file again, so "
                    "settings only that program uses may be lost.", ["Cancel", "Save a Copy\u2026", "Save Here"], 1)
            if r != 2:
                return r == 1 and self.save_as(v)
        try:
            try:
                s.save(path)
            except core.ConflictError as e:
                r = ask(self, "This file changed outside Office Elite", f"{e} Saving here would replace those changes.",
                        ["Cancel", "Save As\u2026", "Replace"], 1)
                if r == 1:
                    return self.save_as(v)
                if r != 2:
                    return False
                s.save(path, force=True)
        except core.OfficeError as e:
            message(self, "Your work was not saved", str(e), Gtk.MessageType.ERROR)
            return False
        self.app.prefs.add_recent(s.path)
        if hasattr(v, "saved"):
            v.saved()
        self.sync_state()
        self.status.set_text(f"Saved {Path(s.path).name}")
        return True

    def save_as(self, v):
        s = v.session
        formats = list(core.SAVE_AS[s.kind])
        if s.path:                                         # keep the format the file already has
            formats.sort(key=lambda f: f[0] != Path(s.path).suffix.lower())
        name = Path(s.path).stem if s.path else s.title
        p = self.choose_save("Save As", name + (" copy" if s.foreign and s.path else ""), formats, os.path.dirname(s.path) if s.path else s.folder)
        return bool(p) and self.save(v, p)

    def do_save_cmd(self):
        self.save(self.view)

    def do_save_as_cmd(self):
        self.save_as(self.view)

    def do_export_cmd(self):
        v = self.view
        v.ready_to_save()
        opts = [o for o in interchange.exports(v.session.kind) if o]
        opts.sort(key=lambda o: o[0] in core.OPENXML)      # Save already writes that format
        from .widgets import Form
        r = Form(self, "Export", [("ext", "Format", "choice", opts[0][0], [(o[0], f"{o[1]} (.{o[0]})") for o in opts])], "Continue").run()
        if r:
            self.export(v, r["ext"])

    def do_export_pdf_cmd(self):
        self.view.ready_to_save()
        self.export(self.view, "pdf")

    def export(self, v, ext, path=None):
        opt = next(o for o in interchange.exports(v.session.kind) if o and o[0] == ext)
        losses = opt[3](v.session)
        if losses and path is None and ask(self, f"Export as {opt[1]}?", "This format cannot hold everything:\n\u2022 "
                                           + "\n\u2022 ".join(losses), ["Cancel", "Export"], 1) != 1:
            return False
        s = v.session
        path = path or self.choose_save("Export", Path(s.path).stem if s.path else s.title, [("." + ext, opt[1])],
                                        os.path.dirname(s.path) if s.path else s.folder)
        if not path:
            return False
        try:
            core.atomic_write(path, opt[2](s))
        except core.OfficeError as e:
            message(self, "The export failed", str(e), Gtk.MessageType.ERROR)
            return False
        self.status.set_text(f"Exported {Path(path).name}")
        return True

    def do_preview_cmd(self):
        self.view.ready_to_save()
        PreviewWindow(self, self.view.session)

    def do_print_cmd(self):
        v = self.view
        v.ready_to_save()
        pages = v.session.print_pages()
        op = Gtk.PrintOperation(n_pages=len(pages), job_name=v.session.title, unit=Gtk.Unit.POINTS, use_full_page=True,
                                embed_page_setup=True, show_progress=True)
        ps = Gtk.PageSetup()
        w, h, _ = pages[0]
        ps.set_paper_size(Gtk.PaperSize.new_custom("office-elite", "Page", min(w, h), max(w, h), Gtk.Unit.POINTS))
        if w > h:
            ps.set_orientation(Gtk.PageOrientation.LANDSCAPE)
        op.set_default_page_setup(ps)

        def draw(_, ctx, n):
            cr = ctx.get_cairo_context()
            pw, ph, fn = pages[n]
            k = min(ctx.get_width() / pw, ctx.get_height() / ph)
            cr.scale(k, k)
            fn(cr)
        op.connect("draw-page", draw)
        try:
            op.run(Gtk.PrintOperationAction.PRINT_DIALOG, self)
        except GLib.Error as e:
            message(self, "Printing failed", e.message, Gtk.MessageType.ERROR)

    def do_close_tab_cmd(self):
        if self.view:
            self.close_view(self.view)

    def do_next_tab_cmd(self):
        self._turn(1)

    def do_prev_tab_cmd(self):
        self._turn(-1)

    def _turn(self, d):
        v = self.views()
        if self.view in v:
            self.nb.set_current_page(self.nb.page_num(v[(v.index(self.view) + d) % len(v)]))

    def do_full_screen_cmd(self):
        self.unfullscreen() if self.is_full else self.fullscreen()

    def popup_items(self, items, event):
        """A right-click menu from a list of (text, command)."""
        if hasattr(self, "_ctx"):
            self._ctx.destroy()
        self._ctx = menus.build(self, None, "", items, ACCELS)
        self._ctx.attach_to_widget(self, None)
        theme.round_menu(self._ctx)
        self._ctx.popup_at_pointer(event)

    def popup_context(self, view, event, in_table=False):
        kind = view.session.kind
        items = {"spreadsheet": [("Clear Contents", "clear"), ("Insert Row Above", "row-above"), ("Insert Column Left", "col-left"),
                                 ("Delete Rows", "row-delete"), ("Delete Columns", "col-delete"), ("Sort Ascending", "sort-asc"),
                                 ("Insert Chart\u2026", "insert-chart")],
                 "presentation": [("Duplicate", "duplicate"), ("Delete", "delete"), ("Bring Forward", "bring-forward"),
                                  ("Send Backward", "send-backward"), ("Size and Position\u2026", "object-size")],
                 "image": [("Deselect", "deselect"), ("Invert Selection", "invert-selection"), ("Free Transform", "free-transform")],
                 "document": (MENUS["document"][4][1][2:12] if in_table else [("Link\u2026", "insert-link"), ("Paragraph\u2026", "paragraph")])}[kind]
        self.popup_items(EDIT[3:] + [None] + items, event)


class OfficeApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN | (Gio.ApplicationFlags.NON_UNIQUE if host.WINDOWS else 0))
        self.win = None
        self.prefs = core.Prefs()
        self.drafts = []

    def do_startup(self):
        Gtk.Application.do_startup(self)
        theme.install()
        for name, fn in (("new-document", lambda: self.choose("document")), ("new-spreadsheet", lambda: self.choose("spreadsheet")),
                         ("new-presentation", lambda: self.choose("presentation")), ("new-image", self.new_image),
                         ("scan", self.scan), ("combine", self.combine),
                         ("open-file", self.open_dialog), ("quit", self.quit_all), ("about", self.about), ("shortcuts", self.shortcuts)):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda _, __, f=fn: f())
            self.add_action(a)
        for act, keys in ACCELS.items():
            self.set_accels_for_action(act, keys if isinstance(keys, list) else [keys])
        self.drafts = core.list_recovery()
        GLib.timeout_add_seconds(20, self.autosave)

    def window(self):
        if self.win is None:
            self.win = OfficeWindow(self)
            self.win.connect("destroy", lambda *_: setattr(self, "win", None))
        return self.win

    def do_activate(self):
        self.window().present()

    def do_open(self, files, n, hint):
        w = self.window()
        w.present()
        for f in files:
            if f.get_path():
                w.open_path(f.get_path())

    def new(self, kind):
        return self.window().add_session(interchange.session_class(kind)())

    def create(self, kind, key):
        """A new file from a template."""
        if kind == "pdf" and key != "blank":
            return self.scan() if key == "scan" else self.combine()
        return self.window().add_session(templates.make(kind, key, self.prefs.get("author", "")))

    def choose(self, kind):
        """The templates of one kind, for the File menu and Ctrl+N."""
        w = self.window()
        d = css(Gtk.Dialog(title=f"New {kind}", transient_for=w, modal=True), "oe")
        area = d.get_content_area()
        area.set_property("margin", 18)
        area.set_spacing(12)
        got = []
        row, first = gallery(kind, lambda _, key: (got.append(key), d.response(Gtk.ResponseType.OK)))
        row.set_min_children_per_line(3)
        row.set_max_children_per_line(3)
        area.add(label({"document": "Which kind of document?", "spreadsheet": "Which kind of spreadsheet?"}.get(kind, "Which look?"), "hero"))
        area.add(row)
        if kind == "document":
            area.add(label("The other two paper styles appear live beside your page. Switch any time in Format.", "dim"))
        d.show_all()
        first.grab_focus()
        d.run()
        d.destroy()
        return self.create(kind, got[0]) if got else None

    def scan(self):
        """Paper or photos of it into a new PDF."""
        from .scanui import scan_pages
        try:
            s = scan_pages(self.window())
        except core.OfficeError as e:
            return message(self.win, "Scanning is not ready on this PC", str(e))
        if s:
            s.name, s.recovered = time.strftime("Scan %Y-%m-%d"), True
            return self.win.add_session(s)

    def combine(self):
        """Several PDFs and pictures into one new PDF, in the order they are picked."""
        w = self.window()
        out = None
        for path in w.choose_open("Files to combine", [("PDF files and pictures", ["*.pdf", "*.png", "*.jpg", "*.jpeg", "*.webp", "*.tif", "*.tiff"])],
                                  multiple=True):
            s = w.read_pdf(path)
            if s is None:
                continue
            if out is None:
                out = s
                out.path, out.password = None, ""
            else:
                out.insert_pdf(len(out.pages), s)
        if out:
            out.undo = core.UndoStack()
            out.name, out.notice, out.recovered = "Combined", "Drag the page pictures on the left to change the order.", True
            return w.add_session(out)

    def new_image(self):
        from .imageedit import new_image_form
        s = new_image_form(self.window())
        if s:
            self.window().add_session(s)

    def open_dialog(self):
        w = self.window()
        for p in w.choose_open("Open", [("Files Office Elite opens", interchange.OPEN_PATTERNS)], multiple=True):
            w.open_path(p)

    def quit_all(self):
        if self.win is None or self.win.close_all():
            self.quit()

    def autosave(self):
        for v in (self.win.views() if self.win else []):
            try:
                v.session_autosave() if hasattr(v, "session_autosave") else core.autosave(v.session)
            except (core.OfficeError, OSError) as e:
                self.win.status.set_text(f"Recovery copy not written: {e}")
        return True

    def recover(self, d):
        try:
            s = interchange.session_class(d["kind"]).load(d["draft"])
        except core.OfficeError as e:
            return message(self.win, "That draft could not be recovered", str(e), Gtk.MessageType.ERROR)
        s.path, s.signature = None, None
        s.name = Path(d["title"]).stem
        s.recovered = True
        if d.get("path"):
            s.folder = os.path.dirname(d["path"])
        s.autosaved_state = -1
        core.autosave(s)                       # own draft first, then drop the old one
        self.discard(d)
        self.window().add_session(s)
        self.win.notify("Recovered draft. Save it to keep it"
                        + (f"; the last saved version of \u201c{d['title']}\u201d is untouched." if d.get("path") else "."))

    def discard(self, d):
        core.discard_draft(d)
        self.drafts = [x for x in self.drafts if x is not d]
        self.win.start.refresh()

    def about(self):
        d = Gtk.AboutDialog(transient_for=self.win, modal=True, program_name="Office Elite\u2122", version=VERSION,
                            comments="by Dedmon Technologies\nDocuments, spreadsheets, presentations, images and PDF",
                            license_type=Gtk.License.MIT_X11, copyright="\u00a9 2026 Dedmon Technologies")
        css(d, "oe")
        d.set_logo(Gdk.pixbuf_get_from_surface(icons.app_icon(128), 0, 0, 128, 128))
        d.run()
        d.destroy()

    def shortcuts(self):
        kind = self.win.view.session.kind if self.win.view else None
        names = {i[1]: i[0].rstrip("\u2026") for _, items in MENUS[kind] for i in items if i}
        names.update({"app.new-document": "New Document", "app.new-spreadsheet": "New Spreadsheet", "app.open-file": "Open",
                      "save": "Save", "save-as": "Save As", "export-pdf": "Export PDF", "preview": "Print Preview",
                      "print": "Print", "close-tab": "Close Tab"})
        rows = []
        for act, keys in ACCELS.items():
            n = names.get(act) or names.get(act.replace("win.", ""))
            if n:
                k = keys if isinstance(keys, str) else keys[0]
                key, mod = Gtk.accelerator_parse(k)
                rows.append(f"{Gtk.accelerator_get_label(key, mod)}\t{n}")
        message(self.win, "Keyboard shortcuts", "\n".join(rows))


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if "--version" in argv:
        print(f"Office Elite {VERSION}")
        return 0
    if "--self-test" in argv:
        from .selftest import run
        theme.load_fonts()
        return run()
    GLib.set_prgname(PRGNAME)
    GLib.set_application_name("Office Elite")
    Gdk.set_program_class(PRGNAME)
    host.private_fonts(theme.ASSETS + "/fonts")
    theme.load_fonts()
    return OfficeApp().run(argv)
