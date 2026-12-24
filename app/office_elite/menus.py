"""Menus with pictures: icons beside commands, tiles for formatting, and live previews of tables.

They are ordinary GTK menus, so arrow keys, Escape and sliding along the menu bar work as in every other menu."""
import math

import cairo
from gi.repository import Gdk, Gtk, PangoCairo

from . import textmodel as tm, theme
from .textlayout import rgb, table_fill
from .widgets import css, icon_image

TEXT = [("bold", "Bold", "bold"), ("italic", "Italic", "italic"), ("underline", "Underline", "underline")]
PAPERS = [("mla", "MLA"), ("apa", "APA"), ("chicago", "Chicago"), ("none", "Plain")]

SPEC = {
    ("document", "Insert"): [
        ("rows", [("image", "Picture\u2026", "insert-image"), ("scan", "Scan\u2026", "insert-scan"), ("table", "Table\u2026", "insert-table"), ("link", "Link\u2026", "insert-link")]),
        ("line",),
        ("rows", [("cite", "Citation\u2026", "insert-cite"), ("sources", "Sources\u2026", "sources")]),
        ("line",),
        ("rows", [("break", "Page Break", "page-break"), ("pagenum", "Page Numbers On or Off", "page-numbers")])],
    ("document", "Format"): [
        ("head", "Text"),
        ("tiles", TEXT + [("strike", "Strike", "strike")]),
        ("tiles", [("super", "Super", "superscript"), ("sub", "Sub", "subscript"), ("clear-format", "Clear", "clear-format"),
                   ("paragraph", "Spacing", "paragraph")]),
        ("head", "Alignment"),
        ("tiles", [("left", "Left", "align-left"), ("center", "Center", "align-center"), ("right", "Right", "align-right"),
                   ("justify", "Justify", "align-justify")]),
        ("head", "Lists and indent"),
        ("tiles", [("bullets", "Bullets", "bullets"), ("numbers", "Numbers", "numbers"), ("outdent", "Less", "outdent"), ("indent", "More", "indent")]),
        ("head", "Paper style"),
        ("papers",),
        ("line",),
        ("rows", [("picsize", "Picture Size\u2026", "image-size"), ("pagesetup", "Page Setup\u2026", "page-setup")])],
    ("document", "Table"): [
        ("head", "New table"),
        ("grid",),
        ("head", "Add"),
        ("tiles", [("row-above", "Above", "row-above"), ("row-below", "Below", "row-below"), ("col-left", "Left", "col-left"),
                   ("col-right", "Right", "col-right")]),
        ("head", "Remove"),
        ("tiles", [("row-delete", "Row", "row-delete"), ("col-delete", "Column", "col-delete"), ("table-delete", "Table", "table-delete")]),
        ("head", "Look"),
        ("looks",),
        ("line",),
        ("rows", [("table", "Table Settings\u2026", "table-props")])],
    ("spreadsheet", "Insert"): [
        ("tiles", [("row-above", "Row above", "row-above"), ("row-below", "Row below", "row-below"), ("col-left", "Col. left", "col-left"),
                   ("col-right", "Col. right", "col-right")]),
        ("line",),
        ("rows", [("chart", "Chart\u2026", "insert-chart"), ("sum", "Sum", "sum"), ("sheet-add", "Sheet", "new-sheet")])],
    ("spreadsheet", "Format"): [
        ("head", "Text"),
        ("tiles", TEXT + [("clear-format", "Clear", "clear-format")]),
        ("head", "Alignment"),
        ("tiles", [("left", "Left", "align-left"), ("center", "Center", "align-center"), ("right", "Right", "align-right"), ("wrap", "Wrap", "wrap")]),
        ("line",),
        ("rows", [("number", "Number Format\u2026", "number-format"), ("table", "Borders", "borders"), ("colwidth", "Column Width\u2026", "col-width"),
                  ("rowheight", "Row Height\u2026", "row-height"), ("pagesetup", "Page Setup\u2026", "page-setup")])],
    ("presentation", "Insert"): [
        ("head", "Add"),
        ("rows", [("newslide", "New Slide", "new-slide"), ("textbox", "Text Box", "insert-textbox"), ("image", "Picture\u2026", "insert-image"), ("scan", "Scan\u2026", "insert-scan")]),
        ("head", "Shapes"),
        ("tiles", [("rect", "Rectangle", "shape-rect"), ("round", "Rounded", "shape-round"), ("ellipse", "Ellipse", "shape-ellipse"),
                   ("triangle", "Triangle", "shape-triangle")]),
        ("tiles", [("star", "Star", "shape-star"), ("line", "Line", "shape-line"), ("arrow", "Arrow", "shape-arrow")])],
    ("pdf", "Mark"): [
        ("head", "Words"),
        ("tiles", [("highlight", "Highlight", "mark-highlight"), ("underline", "Underline", "mark-underline"), ("strike", "Strike", "mark-strike")]),
        ("head", "Anywhere"),
        ("tiles", [("note", "Note", "mark-note"), ("brush", "Draw", "mark-ink"), ("textbox", "Words", "insert-textbox")]),
        ("tiles", [("rect", "Rectangle", "shape-rect"), ("ellipse", "Ellipse", "shape-ellipse"), ("line", "Line", "shape-line"), ("arrow", "Arrow", "shape-arrow")]),
        ("line",),
        ("rows", [("blackout", "Black Out", "black-out")])],
    ("pdf", "Pages"): [
        ("tiles", [("rotate-left", "Turn left", "rotate-left"), ("rotate-right", "Turn right", "rotate-right"), ("page-up", "Move up", "page-up"),
                   ("page-down", "Move down", "page-down")]),
        ("line",),
        ("rows", [("page-in", "Blank Page", "page-blank"), ("pages-merge", "Pages From Files\u2026", "page-insert"), ("scan", "Scan Pages\u2026", "insert-scan")]),
        ("line",),
        ("rows", [("pages", "Save as Separate File", "page-extract"), ("pages-split", "Split Into Files\u2026", "page-split"),
                  ("page-out", "Delete", "page-delete")])],
    ("presentation", "Format"): [
        ("head", "Text"),
        ("tiles", TEXT),
        ("tiles", [("left", "Left", "align-left"), ("center", "Center", "align-center"), ("right", "Right", "align-right")]),
        ("tiles", [("bullets", "Bullets", "bullets"), ("numbers", "Numbers", "numbers")]),
        ("line",),
        ("rows", [("picsize", "Size and Position\u2026", "object-size"), ("palette", "Theme\u2026", "theme"),
                  ("background", "Slide Background\u2026", "background"), ("pagesetup", "Slide Size\u2026", "slide-size")])],
}


ICONS = {
    "app.new-document": "doc", "app.new-spreadsheet": "table", "app.new-presentation": "slides", "app.new-image": "image", "app.open-file": "open",
    "save": "save", "save-as": "saveas", "export": "export", "export-pdf": "pdf", "preview": "preview", "print": "print", "close-tab": "close",
    "app.quit": "quit", "undo": "undo", "redo": "redo", "cut": "cut", "copy": "copy", "paste": "paste", "paste-plain": "paste-plain",
    "select-all": "selectall", "find": "find", "zoom-in": "zoom-in", "zoom-out": "zoom-out", "zoom-reset": "zoom-reset", "zoom-fit": "fit",
    "full-screen": "fullscreen", "next-tab": "next-tab", "prev-tab": "prev-tab", "previews": "previews", "app.shortcuts": "keyboard",
    "app.about": "about", "insert-link": "link", "paragraph": "paragraph", "insert-cite": "cite", "sources": "sources", "clear": "clear-format", "row-above": "row-above", "row-below": "row-below",
    "col-left": "col-left", "col-right": "col-right", "row-delete": "row-delete", "col-delete": "col-delete", "table-delete": "table-delete",
    "table-props": "table", "sort-asc": "sort-az", "sort-desc": "sort-za", "filter": "filter", "recalculate": "sum", "insert-chart": "chart",
    "fill-down": "down", "new-sheet": "sheet-add", "copy-sheet": "duplicate", "delete-sheet": "delete", "duplicate": "duplicate", "delete": "delete",
    "slideshow": "play", "slideshow-here": "play", "bring-forward": "front", "bring-front": "front", "send-backward": "back", "send-back": "back",
    "new-slide": "newslide", "duplicate-slide": "duplicate", "delete-slide": "delete", "slide-up": "up", "slide-down": "down", "object-size": "picsize",
    "image-size": "picsize", "canvas-size": "pagesetup", "crop-selection": "crop", "new-layer": "add", "insert-image": "image", "layer-duplicate": "duplicate",
    "layer-delete": "delete", "layer-up": "up", "layer-down": "down", "mask-add": "mask", "free-transform": "move", "fill-selection": "bucket", "deselect": "close",
    "rename-sheet": "text", "freeze": "table", "layout": "slides", "color-balance": "palette", "hue-sat": "palette", "unfreeze": "table", "app.scan": "scan", "app.combine": "pages-merge",
    "insert-scan": "scan", "edit-text": "edittext", "insert-textbox": "textbox", "go-page": "contents", "thumbnails": "pages", "page-insert": "pages-merge",
    "page-blank": "page-in", "mark-highlight": "highlight", "mark-underline": "underline", "mark-strike": "strike", "mark-note": "note", "mark-ink": "brush",
    "shape-rect": "rect", "page-extract": "pages", "page-split": "pages-split", "page-delete": "page-out", "recognize": "scan-text", "to-document": "doc",
    "password": "lock", "black-out": "blackout"}


def _full(action):
    return action if "." in action else "win." + action


def _keys(action, accels):
    k = accels.get(_full(action))
    return Gtk.accelerator_parse(k if isinstance(k, str) else k[0]) if k else (0, 0)


class _Builder:
    def __init__(self, win, accels, cols=1):
        self.cols, self.grid_ = cols, cols > 1                                  # a list of rows needs a single column
        self.win, self.accels, self.menu, self.y, self.toggles = win, accels, Gtk.Menu(), 0, {}
        self.spans = []
        css(self.menu, "rich")
        self.menu.set_reserve_toggle_size(False)

    def put(self, w, a=0, b=None, step=True):
        b = b or self.cols
        if self.grid_:
            self.menu.attach(w, a, b, self.y, self.y + 1)
            self.spans.append((w, b - a))
        else:
            self.menu.append(w)
        self.y += step

    def item(self, child, action, *classes):
        it = css(Gtk.MenuItem(), *classes)
        it.add(child)
        if action:
            it.set_action_name(_full(action))
            self.toggles.setdefault(action, []).append(it)
        return it

    def rows(self, items):
        for icon, text, action in items:
            b = Gtk.Box(spacing=11)
            if icon:
                b.add(icon_image(icon))
            else:                                          # keeps the words in one column
                gap = Gtk.Box()
                gap.set_size_request(20, 20)
                b.add(gap)
            key, mod = _keys(action, self.accels)
            l = Gtk.Label(label=text, xalign=0) if self.grid_ else Gtk.AccelLabel(label=text, xalign=0)
            b.pack_start(l, True, True, 0)
            if key and self.grid_:                         # GTK would add room for an AccelLabel's keys to every column
                b.pack_end(css(Gtk.Label(label=Gtk.accelerator_get_label(key, mod)), "keys"), False, False, 8)
            elif key:
                l.set_accel(key, mod)
            it = self.item(b, action, "with-icon")
            it.get_accessible().set_name(text)
            self.put(it)

    def tile(self, picture, text, action, tip=None):
        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, halign=Gtk.Align.CENTER)
        b.add(picture)
        b.add(css(Gtk.Label(label=text), "caption"))
        it = self.item(b, action, "tile")
        key, mod = _keys(action, self.accels) if action else (0, 0)
        it.set_tooltip_text(tip or text + (f" ({Gtk.accelerator_get_label(key, mod)})" if key else ""))
        it.get_accessible().set_name(tip or text)
        return it

    def spread(self, tiles):
        n = self.cols // len(tiles)
        for k, t in enumerate(tiles):
            self.put(t, k * n, (k + 1) * n, k == len(tiles) - 1)

    def tiles(self, items):
        self.spread([self.tile(icon_image(i, 22), t, a) for i, t, a in items])

    def head(self, text):
        l = css(Gtk.Label(label=text.upper().replace(" ", "\u00a0"), xalign=0, single_line_mode=True), "section")
        it = css(Gtk.SeparatorMenuItem(), "head")          # keys and pointer pass over it
        it.add(l)
        self.put(it)

    def line(self):
        self.put(Gtk.SeparatorMenuItem())

    def papers(self):
        self.spread([self.tile(paper_picture(k, 46), t, "paper-" + k, f"{t} paper" if k != "none" else "No paper style") for k, t in PAPERS])

    def looks(self):
        self.spread([self.tile(look_picture(a, 46, 34), t, f"table-look-{i}", f"{t} table") for i, (t, a) in enumerate(tm.TABLE_LOOKS)])

    def grid(self):
        self.put(SizeGrid(self.menu, lambda r, c: self.win.view.insert_table(r, c)))


def build(win, kind, name, items, accels):
    """A menu from its list of (text, command). Menus with a richer form in SPEC use that instead."""
    parts = SPEC.get((kind, name)) or _plain(items)
    sizes = [len(p[1]) if p[0] == "tiles" else {"papers": len(PAPERS), "looks": len(tm.TABLE_LOOKS)}.get(p[0], 1) for p in parts]
    b = _Builder(win, accels, math.lcm(*sizes))            # as few columns as share evenly between every row of tiles
    for part in parts:
        getattr(b, part[0])(*part[1:])

    def mark(_):
        on = win.view.menu_state() if win.view else set()
        for action, items in b.toggles.items():
            for it in items:
                ctx = it.get_style_context()
                (ctx.add_class if action in on else ctx.remove_class)("on")

    def measure():
        """GTK divides widths by the number of columns and drops the remainder, so ask for whole multiples."""
        for w, n in b.spans:
            if isinstance(w, Gtk.SeparatorMenuItem):       # headings: their row is wide enough anyway
                continue
            w.set_size_request(-1, -1)
            need = w.get_preferred_width()[1]
            w.set_size_request(-(-need // n) * n, -1)
    b.menu.connect("show", mark)
    b.menu.show_all()
    measure()
    return b.menu


def _plain(items):
    out, group = [], []
    for it in items + [None]:
        if it:
            group.append((ICONS.get(it[1], it[1]), it[0], it[1]))
        elif group:
            if out:
                out.append(("line",))
            out.append(("rows", group))
            group = []
    return out


# ---------------------------------------------------------------- table size, chosen by pointing

class SizeGrid(Gtk.MenuItem):
    """Point at the size, see the table, click."""
    C, R, S = 10, 7, 21

    def __init__(self, menu, done):
        super().__init__()
        css(self, "bare")
        self.menu, self.done, self.at = menu, done, (3, 3)
        self.area = Gtk.DrawingArea()
        self.area.set_size_request(self.C * self.S + 2, self.R * self.S + 24)
        self.area.connect("draw", self._draw)
        self.area.set_halign(Gtk.Align.CENTER)
        self.add(self.area)
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK)
        self.connect("motion-notify-event", self._move)
        self.connect("button-release-event", self._click)
        self.connect("activate", lambda *_: self.done(*self.at))
        self.get_accessible().set_name("New table, 3 by 3")

    def _cell(self, e):
        a, m = self.area.get_allocation(), self.get_allocation()
        x, y = e.x - (a.x - m.x), e.y - (a.y - m.y)
        return max(1, min(self.R, int(y // self.S) + 1)), max(1, min(self.C, int(x // self.S) + 1))

    def _move(self, _, e):
        at = self._cell(e)
        if at != self.at:
            self.at = at
            self.area.queue_draw()
        return False

    def _click(self, _, e):
        self.at = self._cell(e)
        return False                                       # the menu then activates the item

    def _draw(self, w, cr):
        r0, c0 = self.at
        x0 = (w.get_allocated_width() - self.C * self.S) / 2
        for r in range(self.R):
            for c in range(self.C):
                x, y = x0 + c * self.S + 1.5, r * self.S + 1.5
                _round(cr, x, y, self.S - 4, self.S - 4, 4)
                on = r < r0 and c < c0
                g = cairo.LinearGradient(0, y, 0, y + self.S)
                top, bot = ((.55, .78, .71) if r else (.36, .64, .56), (.86, .97, .93)) if on else ((.72, .76, .78), (.9, .92, .93))
                g.add_color_stop_rgb(0, *top)
                g.add_color_stop_rgb(1, *bot)
                cr.set_source(g)
                cr.fill_preserve()
                cr.set_source_rgb(*((.28, .5, .45) if on else (.6, .65, .68)))
                cr.set_line_width(1)
                cr.stroke()
        l = w.create_pango_layout(f"{c0} \u00d7 {r0} table")
        cr.set_source_rgb(*theme.rgb(theme.INK))
        cr.move_to((w.get_allocated_width() - l.get_pixel_size()[0]) / 2, self.R * self.S + 5)
        PangoCairo.show_layout(cr, l)
        return True


# ---------------------------------------------------------------- small pictures

def _round(cr, x, y, w, h, r):
    cr.new_path()
    cr.arc(x + w - r, y + r, r, -1.5708, 0)
    cr.arc(x + w - r, y + h - r, r, 0, 1.5708)
    cr.arc(x + r, y + h - r, r, 1.5708, 3.1416)
    cr.arc(x + r, y + r, r, 3.1416, 4.7124)
    cr.close_path()


def _picture(w, h, paint):
    img = Gtk.Image()

    def fill(i):
        k = i.get_scale_factor()
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w * k, h * k)
        cr = cairo.Context(s)
        cr.scale(k, k)
        paint(cr)
        s.set_device_scale(k, k)
        i.set_from_surface(s)
    fill(img)
    img.connect("notify::scale-factor", lambda i, _: fill(i))
    return img


def draw_look(cr, attrs, w, h, rows=4, cols=3):
    """A small table in one of the looks, drawn with the same colors and rules as the real one."""
    cr.set_source_rgb(1, 1, 1)
    cr.rectangle(0, 0, w, h)
    cr.fill()
    cw, rh = (w - 1) / cols, (h - 1) / rows
    for r in range(rows):
        f = table_fill(attrs, r)
        if f:
            c = rgb(f)
            cr.set_source_rgb(*(1 - (1 - v) * 1.9 for v in c))   # a little stronger, to be seen this small
            cr.rectangle(.5, .5 + r * rh, w - 1, rh)
            cr.fill()
    cr.set_line_width(1)
    if attrs.get("rules"):
        cr.set_source_rgb(0, 0, 0)
        for y in (0, 1, rows):
            cr.move_to(.5, round(y * rh) + .5)
            cr.line_to(w - .5, round(y * rh) + .5)
        cr.stroke()
    elif not attrs.get("plain"):
        cr.set_source_rgb(*rgb("#8b97a5"))
        for r in range(rows + 1):
            cr.move_to(.5, round(r * rh) + .5)
            cr.line_to(w - .5, round(r * rh) + .5)
        for c in range(cols + 1):
            cr.move_to(round(c * cw) + .5, .5)
            cr.line_to(round(c * cw) + .5, h - .5)
        cr.stroke()
    cr.set_source_rgb(.35, .4, .44)
    cr.set_line_width(max(1, rh * .16))
    for r in range(rows):
        for c in range(cols):
            y = (r + .5) * rh + .5
            cr.move_to(c * cw + cw * .2, y)
            cr.line_to(c * cw + cw * (.75 if (r + c) % 2 else .6), y)
    cr.stroke()


def look_picture(attrs, w, h):
    return _picture(w, h, lambda cr: draw_look(cr, attrs, w, h))


def draw_paper(cr, style, w):
    """The first page of a style in miniature."""
    h = w * 11 / 8.5
    cr.set_source_rgb(1, 1, 1)
    cr.rectangle(0, 0, w, h)
    cr.fill_preserve()
    cr.set_source_rgb(.55, .6, .64)
    cr.set_line_width(1)
    cr.stroke()
    u, bar = w / 100, lambda x, y, n, t=3.0: (cr.rectangle(x * u, y * u, n * u, t * u), cr.fill())
    cr.set_source_rgb(.3, .35, .39)
    mid = lambda y, n, t=3.0: bar(50 - n / 2, y, n, t)
    if style == "mla":
        bar(76, 7, 12)
        for k, n in enumerate((22, 26, 18, 24)):
            bar(12, 18 + k * 8, n)
        mid(51, 34)
        for k in range(9):
            bar(22 if k in (0, 5) else 12, 60 + k * 7.6, (66 if k in (0, 5) else 76) - (30 if k == 4 else 0), 2.6)
    elif style == "apa":
        bar(84, 7, 4)
        mid(38, 46, 4)
        for k, n in enumerate((26, 34, 24, 28, 22)):
            mid(54 + k * 8.5, n)
    elif style == "chicago":
        mid(42, 44)
        for k, n in enumerate((26, 30, 24)):
            mid(84 + k * 9, n)
    else:
        bar(12, 16, 44, 5)
        for k in range(12):
            bar(12, 30 + k * 7, 76 - (34 if k in (4, 11) else 0), 2.6)


def paper_picture(style, h):
    w = round(h * 8.5 / 11)
    return _picture(w, h, lambda cr: (cr.translate(.5, .5), draw_paper(cr, style, w - 1)))


