"""Documents editor view."""
import re

from gi.repository import Gdk, GLib, Gtk

from . import icons, paper, textmodel as tm
from .editor import EditorView, form
from .menus import SizeGrid, draw_look, look_picture
from .picklist import PickList, style_preview
from .previews import StylePreviews, draw_hints
from .textctl import TextController
from .textlayout import PAPER, load_pixbuf
from . import theme
from .widgets import Canvas, ask, css, label, message, text_button, tool_button

GAP = 22


def table_form(parent, title, attrs, rows, cols, width=None):
    """Size and look of a table, with the table drawn as it is being decided. Returns (rows, columns or width, attrs)."""
    d = css(Gtk.Dialog(title=title, transient_for=parent, modal=True), "oe")
    d.add_button("Cancel", Gtk.ResponseType.CANCEL)
    ok = css(d.add_button("Insert" if width is None else "Apply", Gtk.ResponseType.OK), "suggested-action")
    ok.set_can_default(True)
    d.set_default(ok)
    area = d.get_content_area()
    area.set_property("margin", 14)
    area.set_spacing(10)
    now = [next((a for _, a in tm.TABLE_LOOKS if a == {k: v for k, v in attrs.items() if v}), dict(attrs))]
    pic = Gtk.DrawingArea()
    pic.set_size_request(360, 170)
    area.add(pic)
    looks = Gtk.Box(spacing=8, homogeneous=True)
    buttons = []

    def pick(b, a):
        if b.get_active():
            now[0] = a
            for x in buttons:
                if x is not b:
                    x.set_active(False)
            pic.queue_draw()
        elif not any(x.get_active() for x in buttons):
            b.set_active(True)
    for name, a in tm.TABLE_LOOKS:
        b = css(Gtk.ToggleButton(), "look")
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        v.add(look_picture(a, 52, 38))
        v.add(label(name, xalign=.5))
        b.add(v)
        b.set_active(a == now[0])
        buttons.append(b)
        b.connect("toggled", pick, a)
        looks.add(b)
    area.add(looks)
    g = Gtk.Grid(row_spacing=8, column_spacing=10)
    if width is None:
        r, c = Gtk.SpinButton.new_with_range(1, 200, 1), Gtk.SpinButton.new_with_range(1, 20, 1)
        r.set_value(rows)
        c.set_value(cols)
        fields = (("Rows", r), ("Columns", c))
    else:
        c = Gtk.SpinButton.new_with_range(3, 95, 1)
        c.set_value(width)
        r = None
        fields = (("This column\u2019s width (%)", c),)
    for i, (t, w) in enumerate(fields):
        w.set_activates_default(True)
        w.connect("value-changed", lambda *_: pic.queue_draw())
        g.attach(label(t, xalign=1.0), i * 2, 0, 1, 1)
        g.attach(w, i * 2 + 1, 0, 1, 1)
    area.add(g)

    def draw(w, cr):
        n, m = (r.get_value_as_int(), c.get_value_as_int()) if r else (rows, cols)
        aw, ah = w.get_allocated_width() - 8, w.get_allocated_height() - 8
        cr.translate(4, 4)
        draw_look(cr, now[0], aw, min(ah, 26 * min(n, 9)), min(n, 9), min(m, 12))
        return True
    pic.connect("draw", draw)
    d.show_all()
    out = (r.get_value_as_int() if r else rows, c.get_value_as_int(), dict(now[0])) if d.run() == Gtk.ResponseType.OK else None
    d.destroy()
    return out


class DocumentView(EditorView):
    icon = "new"

    def __init__(self, app, window, session):
        super().__init__(app, window, session)
        self.zoom = 1.25
        self.canvas = Canvas(self.paint)
        self.area = self.canvas.area
        self.matches, self.match_i = [], -1
        self._toolbar()
        self._findbar()
        body = Gtk.Box()
        body.pack_start(self.canvas, True, True, 0)
        self.previews = StylePreviews(self)
        body.pack_start(self.previews, False, False, 0)
        self.pack_start(body, True, True, 0)
        body.connect("size-allocate", lambda _, a: self._room(a.width))
        self._wide = 0
        self.text = TextController(self, self.area)
        a = self.area
        a.connect("key-press-event", lambda _, e: self.text.key(e))
        a.connect("key-release-event", lambda _, e: self.text.im.filter_keypress(e))
        a.connect("button-press-event", self._press)
        a.connect("motion-notify-event", self._motion)
        a.connect("button-release-event", lambda *_: (self.text.release(), self.resize_end())[0])
        a.connect("focus-in-event", lambda *_: self.text.focus(True))
        a.connect("focus-out-event", lambda *_: self.text.focus(False))
        self.canvas.on_zoom = lambda d, x, y: self.set_zoom(self.zoom * (1.1 if d > 0 else 1 / 1.1))
        self._img_drag = None
        self._sizes()
        self._sync_toolbar()

    # -- host interface for TextController
    @property
    def blocks(self):
        return self.session.blocks

    @property
    def frags(self):
        return self.session.layout

    @property
    def media(self):
        return self.session.media

    @property
    def look(self):
        return self.session.layout.look

    def page_lines(self):
        return max(1, int(self.canvas.view[1] / self.zoom / 17))

    def commit(self, blocks, label, merge, before, after):
        self.session.set_blocks(blocks, label, merge, before, after, self.text.restore)
        self.text.fix()
        if self.find_bar.get_visible():
            self._search(False)
        self.refresh(reveal=True)

    def refresh(self, reveal=False):
        if not hasattr(self, "text"):
            return
        self._sizes()
        if reveal:
            n, x, y, h = self.frags.caret(self.text.caret, self.text.eol)
            ox, oy = self._origin(n)
            z = self.zoom
            self.canvas.reveal(ox + x * z, oy + y * z, 2, h * z, 40)
            self.text.im_cursor(ox + x * z - self.canvas.sx, oy + y * z - self.canvas.sy, h * z)
            self._sync_toolbar()
            self.win.sync_state()
            self.previews.update()
        self.area.queue_draw()

    def _room(self, width):
        """The boxes use the blank space beside the page, and step aside when there is none."""
        self._wide = width
        page = self.session.layout.pw * self.zoom + 2 * GAP + 22
        room = width - page
        on = bool(self.session.paper) and self.app.prefs.get("previews", True) and room >= 250
        w = int(min(470, room)) if on else 0
        if (on, w) != getattr(self, "_panel", None):
            self._panel = (on, w)
            GLib.idle_add(self._place, on, w)

    def _place(self, on, w):
        self.previews.set_visible(on)
        if on:
            self.previews.set_size_request(w, -1)
            self.previews.now()
        return False

    # -- toolbar
    def _toolbar(self):
        self.add_common()
        self.style_box = PickList("Paragraph style", False, 9, lambda k, l: style_preview(lambda: self.session.layout.look, k, l), 170)
        for k, n in tm.STYLE_NAMES:
            self.style_box.append(k, n)
        self.style_box.connect("picked", lambda _, k: self.cmd_style(k))
        self.toolbar.pack_start(self.style_box, False, False, 1)
        self.font_controls(lambda f: self.text.set_style({"font": f}), lambda s: self.text.set_style({"size": s}))
        for i, t, n in (("bold", "Bold (Ctrl+B)", "bold"), ("italic", "Italic (Ctrl+I)", "italic"),
                        ("underline", "Underline (Ctrl+U)", "underline"), ("strike", "Strikethrough", "strike")):
            self.tool(i, t, n, True)
        self.fg = self.color_button("A", "Text color", lambda c: self.text.set_style({"color": c}))
        self.hl = self.color_button("H", "Highlight", lambda c: self.text.set_style({"hl": c}))
        self.sep()
        for i, t, n in (("left", "Align left (Ctrl+L)", "align-left"), ("center", "Center (Ctrl+E)", "align-center"),
                        ("right", "Align right (Ctrl+R)", "align-right"), ("justify", "Justify (Ctrl+J)", "align-justify")):
            self.tool(i, t, n, True)
        self.sep()
        for i, t, n, g in (("bullets", "Bulleted list", "bullets", True), ("numbers", "Numbered list", "numbers", True),
                           ("outdent", "Decrease indent", "outdent", False), ("indent", "Increase indent", "indent", False)):
            self.tool(i, t, n, g)
        self.sep()
        self.tool("table", "Insert table", "table-grid", callback=self._table_grid)
        for i, t, n in (("cite", "Citation", "insert-cite"), ("image", "Insert picture", "insert-image"),
                        ("link", "Link (Ctrl+K)", "insert-link"), ("break", "Page break (Ctrl+Enter)", "page-break"),
                        ("find", "Find and replace (Ctrl+F)", "find")):
            self.tool(i, t, n)

    def _table_grid(self):
        """The toolbar's table button opens the size picker below itself."""
        m = css(Gtk.Menu(), "rich")
        m.append(SizeGrid(m, lambda r, c: self.insert_table(r, c)))
        m.attach_to_widget(self.buttons["table-grid"], None)
        theme.round_menu(m)
        m.show_all()
        m.popup_at_widget(self.buttons["table-grid"], Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)
        self._grid_menu = m

    def _sync_toolbar(self):
        t = self.text
        para = tm.get(self.blocks, t.caret[0])
        for n, k in (("bold", "b"), ("italic", "i"), ("underline", "u"), ("strike", "s")):
            self.set_toggle(n, t.effective(k))
        al = para.attrs.get("align", self.look.style(para).get("align", "left"))
        for a in ("left", "center", "right", "justify"):
            self.set_toggle("align-" + a, al == a)
        self.set_toggle("bullets", para.attrs.get("list") == "bullet")
        self.set_toggle("numbers", para.attrs.get("list") == "number")
        self.show_font(t.effective("font") or self.session.font, t.effective("size"))
        self.fg.set_color(t.effective("color"))
        self.hl.set_color(t.effective("hl"))
        name = para.attrs.get("style", "body")
        self.style_box.set_active_id(name)
        if name not in dict(tm.STYLE_NAMES):
            self.style_box.label.set_text({"title2": "Title", "refhead": "Heading", "ref": "Source"}.get(name, name.capitalize()))

    # -- geometry
    def _sizes(self):
        lay = self.session.layout
        z = self.zoom
        size = (lay.pw * z + 2 * GAP, len(lay.pages) * (lay.ph * z + GAP) + GAP)
        if size != self.canvas.size:
            self.canvas.set_size(*size)

    def _origin(self, n):
        lay = self.session.layout
        x = max(GAP, (self.canvas.view[0] - lay.pw * self.zoom) / 2)
        return x, GAP + n * (lay.ph * self.zoom + GAP)

    def _to_page(self, x, y):
        lay = self.session.layout
        y += self.canvas.sy
        x += self.canvas.sx
        n = max(0, min(len(lay.pages) - 1, int((y - GAP / 2) // (lay.ph * self.zoom + GAP))))
        ox, oy = self._origin(n)
        return n, (x - ox) / self.zoom, (y - oy) / self.zoom

    def set_zoom(self, z):
        self.zoom = max(.3, min(5, z))
        self._sizes()
        self.refresh()
        self._room(self._wide)
        self.win.sync_state()

    # -- drawing
    def paint(self, cr, w, h):
        cr.set_source_rgb(.702, .725, .737)
        cr.paint()
        lay, z = self.session.layout, self.zoom
        step = lay.ph * z + GAP
        first = max(0, int((self.canvas.sy - GAP) // step))
        for n in range(first, len(lay.pages)):
            ox, oy = self._origin(n)
            ox, oy = round(ox - self.canvas.sx), round(oy - self.canvas.sy)
            if oy > h:
                break
            pw, ph = lay.pw * z, lay.ph * z
            cr.set_source_rgba(.1, .15, .2, .22)
            cr.rectangle(ox + 2, oy + 3, pw, ph)
            cr.fill()
            cr.save()
            cr.translate(ox, oy)
            cr.rectangle(0, 0, pw, ph)
            cr.clip()
            cr.scale(z, z)
            lay.draw_page(cr, n)
            if self.session.paper:
                draw_hints(cr, lay, self.blocks, n)
            if self.find_bar.get_visible():
                cr.set_source_rgba(1, .8, .1, .4)
                for i, m in enumerate(self.matches):
                    for q, x, y, ww, hh in lay.selection_rects(*m):
                        if q == n:
                            cr.rectangle(x, y, ww, hh)
                cr.fill()
            self.text.draw_selection(cr, n)
            box = self._selected_image()
            if box and box[0] == n:
                cr.set_source_rgb(*icons.ACCENT)
                cr.set_line_width(1.2 / z)
                cr.rectangle(*box[1:5])
                cr.stroke()
                cr.rectangle(box[1] + box[3] - 4 / z, box[2] + box[4] - 4 / z, 8 / z, 8 / z)
                cr.fill()
            if self.area.has_focus():
                self.text.draw_caret(cr, n, z)
            cr.restore()

    # -- pictures: one selected picture can be resized by its corner
    def _selected_image(self):
        s = self.text.sel
        if not s or s[0][0] != s[1][0] or s[1][1] - s[0][1] != 1:
            return None
        para = tm.get(self.blocks, s[0][0])
        if para.text[s[0][1]] != tm.OBJ:
            return None
        img = para.slice(s[0][1], s[1][1])[0][1].get("img")
        if not img:
            return None
        f = self.frags.frags[self.frags.index_of(s[0])]
        w, h = f.pl.image_size(img)
        ln = f.pl.lines[f.li]
        return f.page, f.x + f.pl.x_at(s[0][1], f.li), f.y + ln[2] - ln[0] - h, w, h, s, img

    def _press(self, w, e):
        w.grab_focus()
        n, x, y = self._to_page(e.x, e.y)
        if e.button == 1:
            box = self._selected_image()
            if box and box[0] == n and abs(x - box[1] - box[3]) < 9 / self.zoom and abs(y - box[2] - box[4]) < 9 / self.zoom:
                self._img_drag = box
                return True
            pos = self.frags.hit(n, x, y)
            self.text.press(n, x, y, e)
            if pos and e.type == Gdk.EventType.BUTTON_PRESS and not e.state & Gdk.ModifierType.SHIFT_MASK:
                para = tm.get(self.blocks, pos[0])
                for off in (pos[1], pos[1] - 1):       # a click on a picture selects it
                    if 0 <= off < len(para) and para.text[off] == tm.OBJ:
                        self.text.anchor, self.text.caret = (pos[0], off), (pos[0], off + 1)
                        b = self._selected_image()
                        if b and b[1] <= x <= b[1] + b[3] and b[2] <= y <= b[2] + b[4]:
                            self.text.drag = None
                            self.refresh()
                            break
                        self.text.anchor = self.text.caret = pos
            return True
        if e.button == 3:
            pos = self.frags.hit(n, x, y)
            if pos and not (self.text.sel and self.text.sel[0] <= pos <= self.text.sel[1]):
                self.text.move(pos)
            self.win.popup_context(self, e, len(self.text.caret[0]) == 4)
            return True
        return False

    def _motion(self, w, e):
        n, x, y = self._to_page(e.x, e.y)
        if self._img_drag:
            b = self._img_drag
            nw = max(12, min(self.session.layout.width, x - b[1]))
            self._img_new = (nw, nw * b[4] / b[3])
            self.set_picture_size(*self._img_new, merge="imgsize")
            return True
        if e.state & Gdk.ModifierType.BUTTON1_MASK:
            self.text.motion(n, x, y)
        box = self._selected_image()
        over = box and box[0] == n and abs(x - box[1] - box[3]) < 9 / self.zoom and abs(y - box[2] - box[4]) < 9 / self.zoom
        name = "se-resize" if over else ("text" if 0 <= x <= self.session.layout.pw else "default")
        if name != getattr(self, "_cur", None):
            self._cur = name
            w.get_window().set_cursor(Gdk.Cursor.new_from_name(w.get_display(), name))
        return True

    def resize_end(self):
        if self._img_drag:
            self._img_drag = None
            self.session.undo.seal()

    def set_picture_size(self, w, h, merge=None):
        box = self._selected_image()
        if not box:
            return
        (a, b), img = box[5], dict(box[6])
        img.update(w=round(w, 2), h=round(h, 2))
        self.text.edit(tm.style_range(self.blocks, a, b, {"img": img}), b, "Resize picture", merge, anchor=a)

    # -- find and replace
    def _findbar(self):
        bar = self.find_bar = css(Gtk.Box(spacing=6), "chrome")
        bar.set_property("margin", 0)
        self.find_entry = Gtk.SearchEntry(width_chars=24, placeholder_text="Find")
        self.rep_entry = Gtk.Entry(width_chars=20, placeholder_text="Replace with")
        self.case = Gtk.CheckButton(label="Match case")
        self.whole = Gtk.CheckButton(label="Whole words")
        self.count = label("", "dim")
        bar.pack_start(self.find_entry, False, False, 6)
        for b in (tool_button("up", "Previous match", lambda: self.next_match(-1)),
                  tool_button("down", "Next match", lambda: self.next_match(1))):
            bar.pack_start(b, False, False, 0)
        for w in (self.rep_entry, text_button("Replace", self.replace_one), text_button("Replace all", self.replace_all),
                  self.case, self.whole, self.count):
            bar.pack_start(w, False, False, 0)
        bar.pack_end(tool_button("close", "Close find", self.close_find), False, False, 4)
        self.find_entry.connect("search-changed", lambda *_: self._search())
        self.find_entry.connect("activate", lambda *_: self.next_match(1))
        self.rep_entry.connect("activate", lambda *_: self.replace_one())
        for c in (self.case, self.whole):
            c.connect("toggled", lambda *_: self._search())
        for w in (self.find_entry, self.rep_entry):
            w.connect("key-press-event", lambda _, e: e.keyval == Gdk.KEY_Escape and (self.close_find() or True))
        bar.set_no_show_all(True)
        self.pack_start(bar, False, False, 0)

    def cmd_find(self):
        for w in self.find_bar.get_children():
            w.show_all()
        self.find_bar.show()
        s = self.text.sel
        if s and s[0][0] == s[1][0]:
            self.find_entry.set_text(tm.plain_text(self.blocks, *s))
        self.find_entry.grab_focus()
        self._search()

    def close_find(self):
        self.find_bar.hide()
        self.matches = []
        self.area.grab_focus()
        self.refresh()

    def _search(self, jump=True):
        self.matches = tm.find_all(self.blocks, self.find_entry.get_text(), self.case.get_active(), self.whole.get_active())
        if jump and self.matches:
            start = min(self.text.caret, self.text.anchor)
            self.match_i = next((i for i, m in enumerate(self.matches) if m[0] >= start), 0)
            self._show_match()
        self.count.set_text(f"{len(self.matches)} found" if self.find_entry.get_text() else "")
        self.refresh()

    def _show_match(self):
        self.text.anchor, self.text.caret = self.matches[self.match_i]
        self.refresh(reveal=True)

    def next_match(self, d):
        if self.matches:
            pos = (self.text.anchor, self.text.caret)
            i = self.matches.index(pos) + d if pos in self.matches else self.match_i
            self.match_i = i % len(self.matches)
            self._show_match()

    def replace_one(self):
        if (self.text.anchor, self.text.caret) not in self.matches:
            return self.next_match(1)
        a, b = self.text.anchor, self.text.caret
        style = tm.get(self.blocks, a[0]).slice(a[1], b[1])[0][1]
        blocks, p = tm.delete_range(self.blocks, a, b)
        blocks, p = tm.insert_text(blocks, p, self.rep_entry.get_text(), style)
        self.text.edit(blocks, p, "Replace")
        if self.matches:
            self.match_i = next((i for i, m in enumerate(self.matches) if m[0] >= p), 0)
            self._show_match()

    def replace_all(self):
        blocks, rep = self.blocks, self.rep_entry.get_text()
        n = len(self.matches)
        for a, b in reversed(self.matches):
            style = tm.get(blocks, a[0]).slice(a[1], b[1])[0][1]
            blocks, p = tm.delete_range(blocks, a, b)
            blocks, _ = tm.insert_text(blocks, p, rep, style)
        if n:
            self.text.edit(blocks, tm.clamp(blocks, self.text.caret), "Replace all")
            self.count.set_text(f"{n} replaced")

    # -- commands
    def focus_canvas(self):
        self.area.grab_focus()

    def cmd_cut(self):
        self.text.cut()

    def cmd_copy(self):
        self.text.copy()

    def cmd_paste(self):
        self.text.paste()

    def cmd_paste_plain(self):
        self.text.paste(plain=True)

    def cmd_select_all(self):
        self.text.select_all()

    def cmd_bold(self):
        self.text.toggle("b")

    def cmd_italic(self):
        self.text.toggle("i")

    def cmd_underline(self):
        self.text.toggle("u")

    def cmd_strike(self):
        self.text.toggle("s")

    def cmd_superscript(self):
        self.text.set_style({"va": None if self.text.effective("va") == "super" else "super"})

    def cmd_subscript(self):
        self.text.set_style({"va": None if self.text.effective("va") == "sub" else "sub"})

    def cmd_clear_format(self):
        keys = ("b", "i", "u", "s", "font", "size", "color", "hl", "va")
        self.text.set_style({k: None for k in keys}, "Clear formatting")

    def cmd_style(self, name):
        self.text.set_para({"style": None if name == "body" else name, "gen": None, "sid": None}, "Paragraph style")
        self.focus_canvas()

    def _align(self, a):
        base = self.look.style(tm.get(self.blocks, self.text.caret[0])).get("align", "left")
        self.text.set_para({"align": None if a == base else a})

    def cmd_align_left(self):
        self._align("left")

    def cmd_align_center(self):
        self._align("center")

    # -- papers and citations
    def menu_state(self):
        """Commands that are switched on where the caret stands; their tiles are lit in the menus."""
        t = self.text
        p = tm.get(self.blocks, t.caret[0])
        on = {n for n, k in (("bold", "b"), ("italic", "i"), ("underline", "u"), ("strike", "s")) if t.effective(k)}
        on |= {{"super": "superscript", "sub": "subscript"}.get(t.effective("va"), "")}
        on.add("align-" + p.attrs.get("align", self.look.style(p).get("align", "left")))
        on |= {{"bullet": "bullets", "number": "numbers"}.get(p.attrs.get("list"), "")}
        on.add("paper-" + (self.session.paper or "none"))
        if len(t.caret[0]) == 4:
            a = {k: v for k, v in self.blocks[t.caret[0][0]].attrs.items() if v}
            on |= {f"table-look-{i}" for i, (_, x) in enumerate(tm.TABLE_LOOKS) if x == a}
        return on

    def cmd_paper(self, style):
        self.session.set_paper(style)
        self.text.fix()
        self.text.move(tm.clamp(self.blocks, self.text.caret))
        self._panel = None
        self._room(self._wide)
        self.focus_canvas()

    def cmd_paper_mla(self):
        self.cmd_paper("mla")

    def cmd_paper_apa(self):
        self.cmd_paper("apa")

    def cmd_paper_chicago(self):
        self.cmd_paper("chicago")

    def cmd_paper_none(self):
        self.cmd_paper(None)

    def cmd_previews(self):
        on = not self.app.prefs.get("previews", True)
        self.app.prefs.set("previews", on)
        self._panel = None
        self._room(self._wide)
        if on and not self.session.paper:
            message(self.win, "Pick a paper style first", "The boxes show a paper in the other two styles. Choose MLA, APA or Chicago under Format.")
        elif on and not self.previews.get_visible() and self._panel == (False, 0):
            self.win.status.set_text("The style boxes appear when the window is wide enough for them.")

    def cmd_sources(self):
        from .citeui import SourcesDialog
        SourcesDialog(self, False).run()
        self.focus_canvas()

    def cmd_insert_cite(self):
        from .citeui import SourcesDialog
        if not self.session.paper:
            r = ask(self.win, "Which style should citations follow?", "The document takes on that style. You can switch at any time.",
                    ["Cancel", "MLA", "APA", "Chicago"], 1)
            if not r:
                return
            self.cmd_paper(("mla", "apa", "chicago")[r - 1])
        path = self.text.caret[0]
        if tm.get(self.blocks, path).attrs.get("style") in paper.FRONT + paper.GENERATED:
            return message(self.win, "Citations go in the text", "Place the caret in a paragraph of your paper first.")
        c = SourcesDialog(self, True).run()
        if c:
            self.insert_cite(c)
        self.focus_canvas()

    def insert_cite(self, c):
        """Put a citation where the style wants it: before the full stop in MLA and APA, after it in Chicago."""
        c = {"n": paper.new_key(paper.all_keys(self.blocks)), **c}
        t = self.text
        path, off = max(t.anchor, t.caret)
        para = tm.get(self.blocks, path)
        span = tm.cite_span(para, off)
        off = span[1] if span else off
        style = {k: v for k, v in para.style_at(off).items() if k not in ("link", "va")}
        head, tail = para.slice(0, off), para.slice(off, len(para))
        before, after = para.text[:off], para.text[off:]
        blocks = self.blocks
        mark, extra = "", 0
        if self.session.paper == "chicago":
            m = re.match(r"[.,;:?!][\u201d\u2019\"']?", after)
            if m:
                head, tail = para.slice(0, off + m.end()), para.slice(off + m.end(), len(para))
            elif before.endswith(" "):
                head = para.slice(0, off - 1)
                extra = 1
                tail = [(" ", style)] + tail if not after.startswith(" ") else tail
            new = head + [("0", {"cite": c})] + tail
        else:
            m = re.search(r"([.,;:])([\u201d\u2019\"']?)$", before)
            if m:
                head, mark = para.slice(0, m.start()) + ([(m[2], style)] if m[2] else []), m[1]
            text = "".join(x for x, _ in head)
            new = head + ([(" ", style)] if text and not text.endswith((" ", "(")) else []) + [("0", {"cite": c})] + ([(mark, style)] if mark else []) + tail
        t.edit(tm.map_paras(blocks, {path: tm.Para(new, para.attrs)}), (path, off), "Citation")
        g = next((b for _, b, x in paper.groups(tm.get(self.blocks, path)) if x["n"] == c["n"]), off)
        t.move((path, g + len(mark) + extra))

    def saved(self):
        """Remember the writer's name for the next paper."""
        if self.session.paper:
            name = next((b.text.strip() for b in self.blocks[:8] if isinstance(b, tm.Para) and b.attrs.get("style") == "author"), "")
            if name and name != self.app.prefs.get("author"):
                self.app.prefs.set("author", name)

    def cmd_align_right(self):
        self._align("right")

    def cmd_align_justify(self):
        self._align("justify")

    def cmd_bullets(self):
        self.text.toggle_list("bullet")

    def cmd_numbers(self):
        self.text.toggle_list("number")

    def cmd_indent(self):
        self.text.indent(1)

    def cmd_outdent(self):
        self.text.indent(-1)

    def cmd_page_break(self):
        t = self.text
        if len(t.caret[0]) == 4:
            return message(self.win, "Page breaks go between paragraphs", "Place the caret outside the table first.")
        blocks, pos = self.blocks, t.caret
        if t.sel:
            blocks, pos = tm.delete_range(blocks, *t.sel)
        if pos[1]:
            blocks, pos = tm.split_para(blocks, pos)
        elif pos[0] == (0,):
            blocks = (tm.Para(),) + blocks
            pos = ((1,), 0)
        blocks = tm.map_paras(blocks, {pos[0]: tm.get(blocks, pos[0]).with_attrs({"pb": True})})
        t.edit(blocks, pos, "Page break")

    def cmd_paragraph(self):
        p = tm.get(self.blocks, self.text.caret[0])
        st = self.look.style(p)
        g = lambda k, d: float(p.attrs.get(k, st.get(k, d)))
        v = form(self.win, "Paragraph", [
            ("ls", "Line spacing", "float", g("ls", 1), (.7, 4, 2)), ("sb", "Space before (pt)", "int", g("sb", 0), (0, 200)),
            ("sa", "Space after (pt)", "int", g("sa", 0), (0, 200)), ("left", "Left indent (pt)", "int", g("left", 0), (0, 400)),
            ("first", "First line indent (pt)", "int", g("first", 0), (-100, 200))])
        if v:
            self.text.set_para({"ls": v["ls"], "sb": v["sb"], "sa": v["sa"], "left": v["left"] or None,
                                "first": v["first"] or None})

    def cmd_insert_table(self):
        v = table_form(self.win, "Insert table", {"header": True}, 3, 3)
        if v:
            self.insert_table(*v)

    def insert_table(self, r, c, attrs=None):
        pos = self.text.caret
        if len(pos[0]) == 4:
            return message(self.win, "Tables cannot go inside tables", "Place the caret outside the table first.")
        i = pos[0][0]
        para = self.blocks[i]
        at = i if not len(para) else i + 1
        rest = self.blocks[at:] if len(para) or i + 1 < len(self.blocks) else ()
        if not len(para) and i + 1 < len(self.blocks):
            rest = self.blocks[i + 1:]
            if isinstance(rest[0], tm.Table):
                rest = (tm.Para(),) + rest
        blocks = self.blocks[:at] + (tm.Table.blank(r, c, attrs or ({"rules": True} if self.session.paper == "apa" else None)),) + rest
        self.text.edit(tm.normalise(blocks), ((at, 0, 0, 0), 0), "Insert table")

    def _table(self, op):
        if len(self.text.caret[0]) != 4:
            return message(self.win, "No table selected", "Click inside a table cell first.")
        b, p = tm.table_op(self.blocks, self.text.caret[0], op)
        self.text.edit(b, p, "Table")

    def cmd_row_above(self):
        self._table("row-above")

    def cmd_row_below(self):
        self._table("row-below")

    def cmd_col_left(self):
        self._table("col-left")

    def cmd_col_right(self):
        self._table("col-right")

    def cmd_row_delete(self):
        self._table("row-delete")

    def cmd_col_delete(self):
        self._table("col-delete")

    def cmd_table_delete(self):
        self._table("table-delete")

    def table_look(self, attrs):
        path = self.text.caret[0]
        if len(path) != 4:
            return self._table("")
        t = self.blocks[path[0]]
        self.text.edit(self.blocks[:path[0]] + (tm.Table(t.rows, t.widths, dict(attrs)),) + self.blocks[path[0] + 1:], self.text.caret, "Table look")

    def cmd_table_look_0(self):
        self.table_look(tm.TABLE_LOOKS[0][1])

    def cmd_table_look_1(self):
        self.table_look(tm.TABLE_LOOKS[1][1])

    def cmd_table_look_2(self):
        self.table_look(tm.TABLE_LOOKS[2][1])

    def cmd_table_look_3(self):
        self.table_look(tm.TABLE_LOOKS[3][1])

    def cmd_table_look_4(self):
        self.table_look(tm.TABLE_LOOKS[4][1])

    def cmd_table_props(self):
        path = self.text.caret[0]
        if len(path) != 4:
            return self._table("")
        i, r, c, _ = path
        t = self.blocks[i]
        got = table_form(self.win, "Table settings", t.attrs, len(t.rows), len(t.widths), round(t.widths[c] * 100))
        if got:
            v = {"w": got[1]}
            w = [x for x in t.widths]
            if len(w) > 1:
                share = v["w"] / 100
                rest = sum(w) - w[c]
                w = [share if k == c else x / rest * (1 - share) for k, x in enumerate(w)]
            nt = tm.Table(t.rows, w, got[2])
            self.text.edit(self.blocks[:i] + (nt,) + self.blocks[i + 1:], self.text.caret, "Table settings")

    def cmd_insert_image(self):
        got = self.pick_image()
        if got:
            key, w, h = got
            k = min(.75, self.session.layout.width / w, 420 / h)
            self.text.insert_picture(key, w * k, h * k)

    def cmd_insert_scan(self):
        from .scanui import scan_picture
        for data in scan_picture(self.win):
            pb = load_pixbuf(data)
            k = min(self.session.layout.width / pb.get_width(), 600 / pb.get_height())
            self.text.insert_picture(self.session.media.add(data), pb.get_width() * k, pb.get_height() * k)

    def cmd_image_size(self):
        b = self._selected_image()
        if not b:
            return message(self.win, "No picture selected", "Click a picture first.")
        v = form(self.win, "Picture size", [("w", "Width (pt)", "int", b[3], (8, 1500))])
        if v:
            self.set_picture_size(v["w"], v["w"] * b[4] / b[3])

    def cmd_insert_link(self):
        t = self.text
        if not t.sel:
            t.anchor, t.caret = tm.word_at(self.blocks, t.caret)
        cur = t.current_style().get("link", "")
        text = tm.plain_text(self.blocks, *t.sel) if t.sel else ""
        v = form(self.win, "Link", [("text", "Text", "entry", text), ("url", "Address", "entry", cur or "https://")], "Apply",
                 note="Clear the address to remove the link.")
        if not v:
            return
        url = v["url"].strip()
        url = None if url in ("", "https://") else url
        if t.sel and v["text"] == text:
            t.set_style({"link": url}, "Link")
        elif v["text"]:
            style = {k: x for k, x in t.current_style().items() if k != "link"}
            t.insert_fragment([tm.Para([(v["text"], {**style, **({"link": url} if url else {})})])], "Link")

    def cmd_page_setup(self):
        p = self.session.page
        m = p["margins"]
        f, h = p.get("footer", {}), p.get("header", {})
        al = [("left", "Left"), ("center", "Center"), ("right", "Right")]
        v = form(self.win, "Page setup", [
            ("paper", "Paper", "choice", p["paper"] if p["paper"] in PAPER else "Letter", list(PAPER)),
            ("land", "Landscape", "check", p["w"] > p["h"]),
            ("l", "Left margin (in)", "float", m[0] / 72, (.2, 4)), ("t", "Top margin (in)", "float", m[1] / 72, (.2, 4)),
            ("r", "Right margin (in)", "float", m[2] / 72, (.2, 4)), ("b", "Bottom margin (in)", "float", m[3] / 72, (.2, 4)),
            ("ht", "Header", "entry", h.get("text", "")), ("ha", "Header position", "choice", h.get("align", "center"), al),
            ("ft", "Footer", "entry", f.get("text", "")), ("fa", "Footer position", "choice", f.get("align", "center"), al),
            ("skip", "Leave header and footer off the first page", "check", p.get("skip_first")),
            ("num", "First page number", "int", p.get("first_number", 1), (0, 9999))],
            note="In headers and footers, {page} becomes the page number and {pages} the page count.")
        if v:
            w, hh = PAPER[v["paper"]]
            if v["land"]:
                w, hh = hh, w
            new = {"paper": v["paper"], "w": w, "h": hh, "margins": [round(v[k] * 72, 2) for k in "ltrb"],
                   "header": {"text": v["ht"], "align": v["ha"]}, "footer": {"text": v["ft"], "align": v["fa"]},
                   "skip_first": v["skip"], "first_number": v["num"]}
            if w - (v["l"] + v["r"]) * 72 < 72 or hh - (v["t"] + v["b"]) * 72 < 72:
                return message(self.win, "Those margins leave no room for text", "Use smaller margins or larger paper.")
            if self.session.paper and v["ht"] == h.get("text"):
                new["header"] = {**h, "align": v["ha"]}
            self.session.set_setup(page=new)
            self.refresh(reveal=True)

    def cmd_page_numbers(self):
        p = dict(self.session.page)
        if self.session.paper:                             # the style already says where the number goes
            on = "{page}" in p["header"].get("text", "")
            p["header"] = {"text": "", "align": "right"} if on else paper.page(self.session.paper, p)["header"]
            self.session.set_setup(page=p, label="Page numbers")
            return self.refresh()
        on = "{page}" in p["footer"].get("text", "")
        p["footer"] = {"text": "" if on else "Page {page} of {pages}", "align": "center"}
        self.session.set_setup(page=p, label="Page numbers")
        self.refresh()

    def cmd_zoom_in(self):
        self.set_zoom(self.zoom * 1.15)

    def cmd_zoom_out(self):
        self.set_zoom(self.zoom / 1.15)

    def cmd_zoom_reset(self):
        self.set_zoom(1.25)

    def cmd_zoom_fit(self):
        self.set_zoom((self.canvas.view[0] - 2 * GAP - 4) / self.session.layout.pw)

    def cmd_undo(self):
        self.session.undo.undo()
        self.text.fix()
        self.refresh(reveal=True)

    def cmd_redo(self):
        self.session.undo.redo()
        self.text.fix()
        self.refresh(reveal=True)

    def status(self):
        lay = self.session.layout
        n = lay.caret(self.text.caret)[0] + 1
        w = self.session.word_count()
        return f"Page {n} of {len(lay.pages)}    {w:,} word{'' if w == 1 else 's'}    {round(self.zoom / 1.25 * 100)}%"

    def closed(self):
        self.text.close()
