"""Spreadsheets editor view: a drawn grid with one entry box, never a widget per cell."""
import csv
import io
import math
import re

from gi.repository import Gdk, GLib, Gtk

from . import core, icons
from . import formula as fx
from .charts import KINDS, draw_chart
from .editor import EditorView, form
from .formula import MAX_COLS, MAX_ROWS, Err, addr, col_name
from .picklist import PickList
from .numfmt import FORMATS, code_of, is_date_code
from .sheet import Cell, box_text, edit_text, make_cell
from .sheetdraw import draw_cells
from .textlayout import PAPER, PangoCairo, default_font, simple_layout, size_of
from .widgets import Canvas, ask, css, icon_image, label, message, section, text_button

HX, HY = 48, 22
CTRL, SHIFT = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK
_clip = {}


class SheetView(EditorView):
    icon = "table"

    def __init__(self, app, window, session):
        super().__init__(app, window, session)
        self.zoom = 1.25
        self.cur, self.anchor = (0, 0), (0, 0)
        self.far = [60, 26]
        self.editing = None            # (sheet id, row, col) while text is being typed
        self.quick = False             # editing started by typing: arrow keys finish it
        self.point = None              # (start, end, corner) of a reference being picked with the mouse
        self.drag = None
        self.chart_sel = None
        self.chart_tmp = None
        self.last_find = ""
        self._cache = (None, None)
        self._toolbar()
        self._formula_bar()
        self.canvas = Canvas(self.paint)
        self.area = self.canvas.area
        self.pack_start(self.canvas, True, True, 0)
        self.entry = Gtk.Entry(no_show_all=True, has_frame=True)
        self.canvas.overlay.add_overlay(self.entry)
        self.canvas.overlay.connect("get-child-position", self._place)
        self._tabs()
        for en in (self.entry, self.bar):
            en.connect("changed", self._typed)
            en.connect("key-press-event", self._edit_key)
        self.bar.connect("focus-in-event", lambda *_: (self.editing or self.begin(bar=True)) and False)
        a = self.area
        a.connect("key-press-event", self._key)
        a.connect("button-press-event", self._press)
        a.connect("motion-notify-event", self._motion)
        a.connect("button-release-event", self._release)
        self.canvas.on_zoom = lambda d, x, y: self.set_zoom(self.zoom * (1.1 if d > 0 else 1 / 1.1))
        self.canvas.v.connect("value-changed", lambda *_: self._grow())
        self.canvas.h.connect("value-changed", lambda *_: self._grow())
        session.on_reset = self._reset
        self._sizes()
        self.refresh()

    # -- basics
    @property
    def sheet(self):
        return self.session.sheet

    @property
    def box(self):
        (a, b), (c, d) = self.cur, self.anchor
        return min(a, c), min(b, d), max(a, c), max(b, d)

    def data_box(self):
        """Selection cut down to the part that can hold data, so whole-column commands stay quick."""
        r1, c1, r2, c2 = self.box
        rows, cols = 0, 0
        for r, c in self.sheet.cells:
            rows, cols = max(rows, r), max(cols, c)
        return r1, c1, (min(r2, max(rows, r1)) if r2 - r1 > 5000 else r2), (min(c2, max(cols, c1)) if c2 - c1 > 500 else c2)

    def keys(self):
        r1, c1, r2, c2 = self.data_box()
        return [(r, c) for r in range(r1, r2 + 1) if r not in self.sheet.hidden for c in range(c1, c2 + 1)]

    def _reset(self):
        self.chart_sel = self.chart_tmp = None
        self._sizes()
        self._refresh_tabs()

    def focus_canvas(self):
        if not self.editing:
            self.area.grab_focus()

    def ready_to_save(self):
        self.finish()

    # -- geometry, screen pixels
    def _fx(self):
        return self.sheet.col_x(self.sheet.freeze[1]) * self.zoom

    def _fy(self):
        return self.sheet.row_y(self.sheet.freeze[0]) * self.zoom

    def X(self, c):
        x = HX + self.sheet.col_x(c) * self.zoom
        return x if c < self.sheet.freeze[1] else x - self.canvas.sx

    def Y(self, r):
        y = HY + self.sheet.row_y(r) * self.zoom
        return y if r < self.sheet.freeze[0] else y - self.canvas.sy

    def cell_at(self, x, y):
        s, z = self.sheet, self.zoom
        px, py = x - HX, y - HY
        c = s.col_at(px / z) if px < self._fx() else s.col_at((px + self.canvas.sx) / z)
        r = s.row_at(py / z) if py < self._fy() else s.row_at((py + self.canvas.sy) / z)
        return min(r, MAX_ROWS - 1), min(c, MAX_COLS - 1)

    def _sizes(self):
        s = self.sheet
        r = max((k[0] for k in s.cells), default=0)
        c = max((k[1] for k in s.cells), default=0)
        self.far[0] = min(MAX_ROWS, max(self.far[0], r + 40, self.cur[0] + 40))
        self.far[1] = min(MAX_COLS, max(self.far[1], c + 8, self.cur[1] + 8))
        self.canvas.set_size(HX + s.col_x(self.far[1]) * self.zoom, HY + s.row_y(self.far[0]) * self.zoom)

    def _grow(self):
        v, h = self.canvas.v, self.canvas.h
        grew = False
        if v.get_value() + v.get_page_size() > v.get_upper() - 30 and self.far[0] < MAX_ROWS:
            self.far[0] = min(MAX_ROWS, self.far[0] + 100)
            grew = True
        if h.get_value() > 0 and h.get_value() + h.get_page_size() > h.get_upper() - 30 and self.far[1] < MAX_COLS:
            self.far[1] = min(MAX_COLS, self.far[1] + 10)
            grew = True
        if grew:
            GLib.idle_add(lambda: self._sizes() or False)
        self.canvas.overlay.queue_resize()

    def set_zoom(self, z):
        self.zoom = max(.4, min(4, z))
        self._sizes()
        self.refresh()

    # -- toolbar and bars
    def _toolbar(self):
        self.add_common()
        self.font_controls(lambda f: self.set_style({"font": f}), lambda s: self.set_style({"size": s}), 130)
        for i, t, n in (("bold", "Bold (Ctrl+B)", "bold"), ("italic", "Italic (Ctrl+I)", "italic"),
                        ("underline", "Underline (Ctrl+U)", "underline")):
            self.tool(i, t, n, True)
        self.fg = self.color_button("A", "Text color", lambda c: self.set_style({"color": c}))
        self.bg = self.color_button("bucket", "Fill color", lambda c: self.set_style({"bg": c}))
        self.tool("table", "Borders on or off", "borders")
        self.sep()
        for i, t, n in (("left", "Align left", "align-left"), ("center", "Center", "align-center"), ("right", "Align right", "align-right")):
            self.tool(i, t, n, True)
        self.sep()
        self.fmt_box = PickList("Number format", False, 10, None, 170)
        for k, name, _ in FORMATS:
            self.fmt_box.append(k, name)
        self.fmt_box.append("custom", "Custom")
        self.fmt_box.connect("picked", lambda _, k: self._pick_format(k))
        self.toolbar.pack_start(self.fmt_box, False, False, 1)
        self.sep()
        for i, t, n in (("sum", "Sum", "sum"), ("chart", "Insert chart", "insert-chart"), ("sort-az", "Sort ascending", "sort-asc"),
                        ("sort-za", "Sort descending", "sort-desc"), ("filter", "Filter on or off", "filter")):
            self.tool(i, t, n)

    def _formula_bar(self):
        b = css(Gtk.Box(spacing=6), "chrome")
        self.name = Gtk.Entry(width_chars=12, tooltip_text="Cell or range. Type an address to go there.")
        self.name.get_accessible().set_name("Cell address")
        self.name.connect("activate", self._goto)
        self.bar = Gtk.Entry(hexpand=True)
        self.bar.get_accessible().set_name("Formula bar")
        b.pack_start(self.name, False, False, 4)
        b.pack_start(icon_image("sum", 16), False, False, 0)
        b.pack_start(self.bar, True, True, 4)
        self.pack_start(b, False, False, 0)

    def _tabs(self):
        self.tabs = css(Gtk.Box(spacing=3), "chrome", "sheet-tabs")
        sw = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER, hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        sw.set_propagate_natural_height(True)
        sw.add(self.tabs)
        self.pack_start(sw, False, False, 0)
        self._refresh_tabs()

    def _refresh_tabs(self):
        for c in self.tabs.get_children():
            c.destroy()
        for i, s in enumerate(self.session.sheets):
            b = Gtk.ToggleButton(label=s.name, active=i == self.session.active, focus_on_click=False)
            b.connect("button-press-event", self._tab_press, i)
            b.connect("clicked", lambda b, i=i: self._sync_guard or self.show_sheet(i))
            self.tabs.pack_start(b, False, False, 0)
        add = Gtk.Button(label="+", tooltip_text="New sheet", focus_on_click=False)
        add.connect("clicked", lambda *_: self.win.run_command("new-sheet"))
        self.tabs.pack_start(add, False, False, 0)
        self.tabs.show_all()

    def _tab_press(self, w, e, i):
        if e.type == Gdk.EventType._2BUTTON_PRESS and e.button == 1:
            self.show_sheet(i)
            GLib.idle_add(lambda: self.cmd_rename_sheet() and False)
            return True
        return False

    def show_sheet(self, i):
        keep = self.editing and self._formula_text()
        if not keep:
            self.finish()
        self.session.active = i
        self.cur = self.anchor = (0, 0)
        self.far = [60, 26]
        self.chart_sel = None
        self._sync_guard = True
        for k, b in enumerate(self.tabs.get_children()[:-1]):
            b.set_active(k == i)
        self._sync_guard = False
        self.canvas.h.set_value(0)
        self.canvas.v.set_value(0)
        self._sizes()
        if keep:
            text, pos = self.bar.get_text(), self.point and self.point[1] or self.active_entry.get_position()
            self.entry.hide()
            self.active_entry = self.bar
            self.bar.grab_focus_without_selecting()
            self.bar.set_text(text)
            self.bar.set_position(pos)
        self.refresh()

    # -- redraw and state
    def refresh(self, reveal=False):
        if reveal:
            r, c = self.cur
            s, z = self.sheet, self.zoom
            self._sizes()
            if c >= s.freeze[1]:
                x = s.col_x(c) * z
                fxw = self._fx()
                w = min(s.col_w(c) * z, 300)
                h = self.canvas.h
                if x - fxw < h.get_value():
                    h.set_value(x - fxw)
                elif x + w + HX > h.get_value() + self.canvas.view[0]:
                    h.set_value(x + w + HX - self.canvas.view[0] + 4)
            if r >= s.freeze[0]:
                y = s.row_y(r) * z
                fyh = self._fy()
                ht = s.row_h(r) * z
                v = self.canvas.v
                if y - fyh < v.get_value():
                    v.set_value(y - fyh)
                elif y + ht + HY > v.get_value() + self.canvas.view[1]:
                    v.set_value(y + ht + HY - self.canvas.view[1] + 4)
        self._sync_toolbar()
        self.win.sync_state()
        self.area.queue_draw()
        self.canvas.overlay.queue_resize()

    def _sync_toolbar(self):
        cell = self.sheet.cells.get(self.cur)
        st = cell.style if cell else {}
        if not self.editing:
            self._sync_guard = True
            self.bar.set_text(edit_text(cell))
            self._sync_guard = False
        if not self.name.has_focus():
            b = self.box
            self.name.set_text(addr(*self.cur) if b[:2] == b[2:] else box_text(b))
        for n, k in (("bold", "b"), ("italic", "i"), ("underline", "u")):
            self.set_toggle(n, st.get(k))
        for a in ("left", "center", "right"):
            self.set_toggle("align-" + a, st.get("align") == a)
        self.show_font(st.get("font") or default_font(), st.get("size", 10))
        self.fg.set_color(st.get("color"))
        self.bg.set_color(st.get("bg"))
        self._sync_guard = True
        f = st.get("fmt", "general")
        self.fmt_box.set_active_id(f if f in [x[0] for x in FORMATS] else "custom")
        self._sync_guard = False

    def status(self):
        s = self.sheet
        v = s.value(*self.cur)
        if isinstance(v, Err):
            return f"{addr(*self.cur)}   {v.code}  {fx.ERROR_HELP.get(v.code, '')}"
        r1, c1, r2, c2 = self.box
        out = addr(*self.cur)
        if (r1, c1) != (r2, c2):
            nums = [x for x in self.session.iter_box(s.id, self.box) if isinstance(x, float)]
            out = f"{r2 - r1 + 1:,} \u00d7 {c2 - c1 + 1:,} cells"
            if nums:
                t = math.fsum(nums)
                out += f"    Sum {fx.general(t)}    Average {fx.general(t / len(nums))}    Count {len(nums):,}"
        if s.hidden:
            out += f"    {len(s.hidden):,} rows filtered out"
        return out + f"    {round(self.zoom / 1.25 * 100)}%"

    # -- drawing
    def paint(self, cr, w, h):
        s, z = self.sheet, self.zoom
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        fr, fc = s.freeze
        fxp, fyp = HX + self._fx(), HY + self._fy()
        sx, sy = self.canvas.sx, self.canvas.sy
        r_last, c_last = self.cell_at(w, h)
        r_first = max(fr, s.row_at((self._fy() + sy) / z))
        c_first = max(fc, s.col_at((self._fx() + sx) / z))
        quads = [(r_first, c_first, r_last, c_last, fxp, fyp, w, h, sx, sy)]
        if fr:
            quads.append((0, c_first, fr - 1, c_last, fxp, HY, w, fyp, sx, 0))
        if fc:
            quads.append((r_first, 0, r_last, fc - 1, HX, fyp, fxp, h, 0, sy))
        if fr and fc:
            quads.append((0, 0, fr - 1, fc - 1, HX, HY, fxp, fyp, 0, 0))
        for r0, c0, r1, c1, x0, y0, x1, y1, ox, oy in quads:
            cr.save()
            cr.rectangle(x0, y0, x1 - x0, y1 - y0)
            cr.clip()
            cr.translate(HX - ox, HY - oy)
            cr.scale(z, z)
            draw_cells(cr, self.session, s, r0, c0, r1, c1, 0, 0, True, .8 / z)
            cr.restore()
        cr.save()
        cr.rectangle(HX, HY, w, h)
        cr.clip()
        self._paint_selection(cr)
        if s.filter:
            self._paint_filter(cr)
        cr.save()
        cr.rectangle(fxp, fyp, w, h)
        cr.clip()
        cr.translate(HX - sx, HY - sy)
        cr.scale(z, z)
        for i, ch in enumerate(s.charts):
            c = self.chart_tmp if self.chart_tmp and self.chart_sel == i else ch
            draw_chart(cr, c["x"], c["y"], c["w"], c["h"], c, self._chart_data(i, ch))
            if self.chart_sel == i:
                cr.set_source_rgb(*icons.ACCENT)
                cr.set_line_width(1.6 / z)
                cr.rectangle(c["x"], c["y"], c["w"], c["h"])
                cr.stroke()
                cr.rectangle(c["x"] + c["w"] - 5, c["y"] + c["h"] - 5, 8, 8)
                cr.fill()
        cr.restore()
        cr.set_source_rgb(.45, .5, .56)
        cr.set_line_width(1.2)
        if fr:
            cr.move_to(HX, round(fyp) + .5)
            cr.line_to(w, round(fyp) + .5)
        if fc:
            cr.move_to(round(fxp) + .5, HY)
            cr.line_to(round(fxp) + .5, h)
        cr.stroke()
        cr.restore()
        self._paint_headers(cr, w, h, r_first, c_first, r_last, c_last)

    def _chart_data(self, i, ch):
        key = (self.session.undo.state, self.sheet.id)
        if self._cache[0] != key:
            self._cache = (key, {})
        d = self._cache[1]
        if i not in d:
            d[i] = self.session.chart_data(self.sheet, ch)
        return d[i]

    def _paint_selection(self, cr):
        r1, c1, r2, c2 = self.box
        ed = self.editing
        x, y = self.X(c1), self.Y(r1)
        w = self.X(c2) + self.sheet.col_w(c2) * self.zoom - x
        h = self.Y(r2) + self.sheet.row_h(r2) * self.zoom - y
        w, h = min(w, 20000), min(h, 20000)
        if not ed:
            if (r1, c1) != (r2, c2):
                cr.set_source_rgba(*icons.ACCENT, .13)
                cr.rectangle(x, y, w, h)
                cr.fill()
            cr.set_source_rgb(*icons.ACCENT)
            cr.set_line_width(2)
            cr.rectangle(x, y, w, h)
            cr.stroke()
            cr.rectangle(x + w - 4, y + h - 4, 7, 7)
            cr.set_source_rgb(1, 1, 1)
            cr.fill()
            cr.rectangle(x + w - 3, y + h - 3, 6, 6)
            cr.set_source_rgb(*icons.ACCENT)
            cr.fill()
            if self.drag and self.drag[0] == "fill":
                a, b, c, d = self.drag[2]
                x, y = self.X(b), self.Y(a)
                cr.set_dash([4, 3])
                cr.set_line_width(1.5)
                cr.rectangle(x, y, self.X(d) + self.sheet.col_w(d) * self.zoom - x, self.Y(c) + self.sheet.row_h(c) * self.zoom - y)
                cr.stroke()
                cr.set_dash([])
        elif self._formula_text():
            self._paint_refs(cr)

    REF_COLORS = [(.15, .49, .88), (.96, .45, .19), (0, .54, .09), (.42, .3, .89), (.93, .5, .67)]

    def _paint_refs(self, cr):
        """Outline the cells the formula being typed points to."""
        try:
            toks = fx.tokenize(self.bar.get_text()[1:])
        except fx.SyntaxProblem:
            return
        n = 0
        for k, x in toks:
            if k != "ref" or not x.valid():
                continue
            sid = self.editing[0] if x.sheet is None else self.session.sheet_key(x.sheet)
            col = self.REF_COLORS[n % 5]
            n += 1
            if sid != self.sheet.id:
                continue
            a, b, c, d = x.box()
            x0, y0 = self.X(b), self.Y(a)
            w = min(20000, self.X(d) + self.sheet.col_w(d) * self.zoom - x0)
            h = min(20000, self.Y(c) + self.sheet.row_h(c) * self.zoom - y0)
            cr.rectangle(x0, y0, w, h)
            cr.set_source_rgba(*col, .1)
            cr.fill_preserve()
            cr.set_source_rgb(*col)
            cr.set_line_width(1.6)
            cr.stroke()

    def _filter_button(self, c):
        r1 = self.sheet.filter["box"][0]
        s = min(16, self.sheet.row_h(r1) * self.zoom - 4)
        return self.X(c) + self.sheet.col_w(c) * self.zoom - s - 3, self.Y(r1) + (self.sheet.row_h(r1) * self.zoom - s) / 2, s

    def _paint_filter(self, cr):
        f = self.sheet.filter
        for c in range(f["box"][1], f["box"][3] + 1):
            x, y, s = self._filter_button(c)
            if x > self.canvas.view[0]:
                break
            on = bool(f["hide"].get(c))
            cr.rectangle(x, y, s, s)
            cr.set_source_rgb(*(icons.ACCENT if on else (.93, .95, .97)))
            cr.fill_preserve()
            cr.set_source_rgb(.5, .56, .62)
            cr.set_line_width(1)
            cr.stroke()
            cr.set_source_rgb(*((1, 1, 1) if on else (.2, .25, .3)))
            cr.move_to(x + s * .25, y + s * .38)
            cr.line_to(x + s * .75, y + s * .38)
            cr.line_to(x + s * .5, y + s * .7)
            cr.close_path()
            cr.fill()

    def _paint_headers(self, cr, w, h, r_first, c_first, r_last, c_last):
        s, z = self.sheet, self.zoom
        r1, c1, r2, c2 = self.box

        def head(x, y, ww, hh, text, on):
            cr.rectangle(x, y, ww, hh)
            cr.set_source_rgb(*((.70, .85, .80) if on else (.855, .87, .878)))
            cr.fill_preserve()
            cr.set_source_rgb(.66, .7, .75)
            cr.set_line_width(.8)
            cr.stroke()
            l = simple_layout(text, 9.5, bold=on)
            tw, th = size_of(l)
            cr.set_source_rgb(.14, .18, .22)
            cr.save()
            cr.rectangle(x, y, ww, hh)
            cr.clip()
            cr.move_to(x + (ww - tw) / 2, y + (hh - th) / 2)
            PangoCairo.show_layout(cr, l)
            cr.restore()

        def span(frozen, first, last):
            return list(range(frozen)), range(max(first, frozen), last + 1)
        cr.save()
        a, b = span(s.freeze[1], c_first, c_last)
        for part, x0 in ((b, HX + self._fx()), (a, HX)):
            cr.save()
            cr.rectangle(x0, 0, w, HY)
            cr.clip()
            for c in part:
                if s.col_w(c) > 0:
                    head(self.X(c), 0, s.col_w(c) * z, HY, col_name(c), c1 <= c <= c2)
            cr.restore()
        a, b = span(s.freeze[0], r_first, r_last)
        for part, y0 in ((b, HY + self._fy()), (a, HY)):
            cr.save()
            cr.rectangle(0, y0, HX, h)
            cr.clip()
            for r in part:
                if s.row_h(r) > 0:
                    head(0, self.Y(r), HX, s.row_h(r) * z, str(r + 1), r1 <= r <= r2)
            cr.restore()
        head(0, 0, HX, HY, "", False)
        cr.restore()

    # -- in-cell editing
    def _place(self, overlay, child, alloc):
        if not self.editing or child is not self.entry:
            return False
        _, r, c = self.editing
        w = max(self.sheet.col_w(c) * self.zoom, min(560, 24 + 9 * len(self.entry.get_text())))
        alloc.x, alloc.y = int(max(HX, self.X(c))) - 1, int(max(HY, self.Y(r))) - 1
        alloc.width, alloc.height = int(w) + 3, int(max(self.sheet.row_h(r) * self.zoom, 26)) + 3
        return True

    def begin(self, text=None, bar=False, quick=False):
        if self.editing:
            return True
        self.chart_sel = None
        r, c = self.cur
        self.editing = (self.sheet.id, r, c)
        self.quick, self.point = quick, None
        t = edit_text(self.sheet.cells.get(self.cur)) if text is None else text
        self._sync_guard = True
        self.entry.set_text(t)
        self.bar.set_text(t)
        self._sync_guard = False
        self.active_entry = self.bar if bar else self.entry
        if not bar:
            self.entry.show()
            self.entry.grab_focus_without_selecting()
            self.entry.set_position(-1)
        self.area.queue_draw()
        self.canvas.overlay.queue_resize()
        return True

    def _formula_text(self):
        return self.bar.get_text().startswith("=")

    def _typed(self, w):
        if self._sync_guard or not self.editing:
            return
        self.active_entry = w
        if self.point and not getattr(self, "_pointing", False):
            self.point = None
        other = self.bar if w is self.entry else self.entry
        self._sync_guard = True
        other.set_text(w.get_text())
        self._sync_guard = False
        self.canvas.overlay.queue_resize()
        self.area.queue_draw()

    def finish(self, move=(0, 0), cancel=False):
        """Commit what is being typed. Returns False if the text is a broken formula the person wants to fix."""
        if not self.editing:
            return True
        sid, r, c = self.editing
        text = self.bar.get_text()
        self.editing = self.point = None
        self.entry.hide()
        s = self.session.by_id(sid)
        i = self.session.sheets.index(s)
        if i != self.session.active:
            self.session.active = i
            self._refresh_tabs()
        self.cur = self.anchor = (r, c)
        old = s.cells.get((r, c))
        if not cancel and text != edit_text(old):
            if text.startswith("=") and text.count("(") > text.count(")"):
                text += ")" * (text.count("(") - text.count(")"))     # close what was left open
            self.session.set_cells(s, {(r, c): make_cell(text, old)}, "Type in " + addr(r, c))
        if move != (0, 0):
            self.move(*move)
        self.area.grab_focus()
        self.refresh(reveal=True)
        return True

    def _edit_key(self, w, e):
        k = Gdk.keyval_name(e.keyval)
        if not self.editing:
            return False
        shift = bool(e.state & SHIFT)
        if k in ("Return", "KP_Enter"):
            if e.state & Gdk.ModifierType.MOD1_MASK:
                return False
            self.finish((-1 if shift else 1, 0))
        elif k in ("Tab", "ISO_Left_Tab"):
            self.finish((0, -1 if shift or k == "ISO_Left_Tab" else 1))
        elif k == "Escape":
            self.finish(cancel=True)
        elif k == "F4" and self._formula_text():
            self._toggle_abs(w)
        elif self.quick and w is self.entry and k in ("Up", "Down", "Left", "Right") and not self._formula_text():
            self.finish({"Up": (-1, 0), "Down": (1, 0), "Left": (0, -1), "Right": (0, 1)}[k])
        elif k in ("Up", "Down"):
            return True
        else:
            return False
        return True

    def _toggle_abs(self, w):
        """F4 cycles A1, $A$1, A$1, $A1 on the reference at the caret."""
        t, p = w.get_text(), w.get_position()
        for m in re.finditer(r"\$?[A-Za-z]{1,3}\$?\d+", t):
            if m.start() <= p <= m.end():
                x = re.match(r"(\$?)([A-Za-z]+)(\$?)(\d+)", m[0])
                state = (bool(x[1]), bool(x[3]))
                a, b = {(False, False): ("$", "$"), (True, True): ("", "$"), (False, True): ("$", ""), (True, False): ("", "")}[state]
                n = f"{a}{x[2]}{b}{x[4]}"
                w.set_text(t[:m.start()] + n + t[m.end():])
                w.set_position(m.start() + len(n))
                return

    def _can_point(self):
        if not self.editing or not self._formula_text():
            return False
        w = self.active_entry
        t = w.get_text()[:w.get_position()].rstrip()
        return bool(self.point) or t[-1:] in tuple("=(,;+-*/^&<>:")

    def _point_to(self, cell, extend=False):
        w = self.active_entry
        t = w.get_text()
        if self.point:
            a, b, corner = self.point
        else:
            a = b = w.get_position()
            corner = cell
        if not extend:
            corner = cell
        r1, r2 = sorted((corner[0], cell[0]))
        c1, c2 = sorted((corner[1], cell[1]))
        ref = addr(r1, c1) if (r1, c1) == (r2, c2) else box_text((r1, c1, r2, c2))
        if self.sheet.id != self.editing[0]:
            ref = fx.sheet_prefix(self.sheet.name) + ref
        self._pointing = True
        w.set_text(t[:a] + ref + t[b:])
        self._pointing = False
        w.grab_focus_without_selecting()
        w.set_position(a + len(ref))
        self.point = (a, a + len(ref), corner)

    # -- keyboard on the grid
    def move(self, dr, dc, extend=False):
        r, c = self.cur
        s = self.sheet
        r, c = max(0, min(MAX_ROWS - 1, r + dr)), max(0, min(MAX_COLS - 1, c + dc))
        while r in s.hidden and 0 < r < MAX_ROWS - 1:
            r += 1 if dr > 0 else -1
        self.cur = (r, c)
        if not extend:
            self.anchor = self.cur

    def _jump(self, dr, dc):
        """Ctrl+arrow: to the edge of the block of data."""
        r, c = self.cur
        s = self.sheet
        full = lambda r, c: (r, c) in s.cells and not s.cells[(r, c)].empty
        rows, cols = s.extent()
        end = lambda r, c: not (0 <= r < max(rows, 1) and 0 <= c < max(cols, 1))
        inside = full(r, c) and full(r + dr, c + dc)
        while not end(r + dr, c + dc):
            r, c = r + dr, c + dc
            if inside and not full(r + dr, c + dc):
                break
            if not inside and full(r, c):
                break
        return r, c

    def _key(self, w, e):
        k = Gdk.keyval_name(e.keyval) or ""
        ctrl, shift = bool(e.state & CTRL), bool(e.state & SHIFT)
        k = {"KP_Left": "Left", "KP_Right": "Right", "KP_Up": "Up", "KP_Down": "Down", "KP_Enter": "Return",
             "ISO_Left_Tab": "Tab", "KP_Delete": "Delete"}.get(k, k)
        d = {"Up": (-1, 0), "Down": (1, 0), "Left": (0, -1), "Right": (0, 1)}.get(k)
        if self.chart_sel is not None and k in ("Delete", "BackSpace"):
            self._delete_chart()
        elif d:
            self.chart_sel = None
            if ctrl:
                self.cur = self._jump(*d)
                if not shift:
                    self.anchor = self.cur
            else:
                self.move(*d, shift)
        elif k in ("Page_Up", "Page_Down") and not ctrl:
            n = max(1, int(self.canvas.view[1] / (18 * self.zoom)) - 2)
            self.move(n if k == "Page_Down" else -n, 0, shift)
        elif k == "Home":
            self.cur = (0, 0) if ctrl else (self.cur[0], 0)
            if not shift:
                self.anchor = self.cur
        elif k == "End" and ctrl:
            a, b = self.sheet.extent()
            self.cur = (max(0, a - 1), max(0, b - 1))
            if not shift:
                self.anchor = self.cur
        elif k == "Return":
            self.move(-1 if shift else 1, 0)
        elif k == "Tab":
            self.move(0, -1 if shift else 1)
        elif k in ("Delete", "BackSpace"):
            self.cmd_clear()
        elif k == "F2":
            self.begin()
        elif k == "Escape":
            self.chart_sel = None
        else:
            u = Gdk.keyval_to_unicode(e.keyval)
            if ctrl or e.state & Gdk.ModifierType.MOD1_MASK or not (u >= 32 or k.startswith("dead_") or k == "Multi_key"):
                return False
            self.begin("", quick=True)
            self.entry.event(e)
            return True
        self.refresh(reveal=True)
        return True

    def _goto(self, *_):
        t = self.name.get_text().strip()
        try:
            sid, b = self.session.resolve(self.sheet, t)
        except (ValueError, fx.SyntaxProblem):
            self.area.grab_focus()
            return self.refresh()
        i = [s.id for s in self.session.sheets].index(sid)
        if i != self.session.active:
            self.show_sheet(i)
        self.cur, self.anchor = b[:2], b[2:]
        self.area.grab_focus()
        self.refresh(reveal=True)

    # -- mouse
    def _border(self, x, y):
        """('c', col) or ('r', row) when the pointer is on a header edge."""
        s, z = self.sheet, self.zoom
        if y < HY and x > HX:
            _, c = self.cell_at(x, HY + 1)
            for k in (c, c - 1):
                if k >= 0 and abs(self.X(k) + s.col_w(k) * z - x) < 5:
                    return "c", k
        if x < HX and y > HY:
            r, _ = self.cell_at(HX + 1, y)
            for k in (r, r - 1):
                if k >= 0 and abs(self.Y(k) + s.row_h(k) * z - y) < 4:
                    return "r", k
        return None

    def _sheet_xy(self, x, y):
        return (x - HX + self.canvas.sx) / self.zoom, (y - HY + self.canvas.sy) / self.zoom

    def _chart_at(self, x, y):
        if x < HX + self._fx() or y < HY + self._fy():
            return None
        px, py = self._sheet_xy(x, y)
        for i in reversed(range(len(self.sheet.charts))):
            c = self.sheet.charts[i]
            if c["x"] <= px <= c["x"] + c["w"] + 3 and c["y"] <= py <= c["y"] + c["h"] + 3:
                return i
        return None

    def _press(self, w, e):
        x, y = e.x, e.y
        double = e.type == Gdk.EventType._2BUTTON_PRESS
        if e.type == Gdk.EventType._3BUTTON_PRESS:
            return True
        if self.editing:
            if x > HX and y > HY and self._can_point():
                cell = self.cell_at(x, y)
                self._point_to(cell, bool(e.state & SHIFT))
                self.drag = ("point",)
                return True
            self.finish()
        w.grab_focus()
        s = self.sheet
        b = self._border(x, y)
        if b and e.button == 1:
            if double:
                self._autofit(*b)
            else:
                size = s.col_w(b[1]) if b[0] == "c" else s.row_h(b[1])
                self.drag = ("size", b[0], b[1], x if b[0] == "c" else y, size, size)
            return True
        i = self._chart_at(x, y)
        if i is not None:
            self.chart_sel = i
            if double:
                self._chart_form(i)
            elif e.button == 1:
                c = s.charts[i]
                px, py = self._sheet_xy(x, y)
                corner = px > c["x"] + c["w"] - 10 and py > c["y"] + c["h"] - 10
                self.drag = ("chart", "size" if corner else "move", px, py)
            self.refresh()
            return True
        self.chart_sel = None
        r, c = self.cell_at(x, y)
        if s.filter and e.button == 1 and r == s.filter["box"][0] and s.filter["box"][1] <= c <= s.filter["box"][3] and y > HY and x > HX:
            fx0, fy0, fs = self._filter_button(c)
            if fx0 <= x <= fx0 + fs and fy0 <= y <= fy0 + fs:
                self._filter_popover(c, fx0, fy0, fs)
                return True
        if e.button == 3:
            a, b1, c1, d = self.box
            if not (a <= r <= c1 and b1 <= c <= d) and x > HX and y > HY:
                self.cur = self.anchor = (r, c)
                self.refresh()
            self.win.popup_context(self, e)
            return True
        if double and x > HX and y > HY:
            self.begin()
            return True
        if x < HX and y < HY:
            self.cmd_select_all()
        elif y < HY:
            self.anchor = (0, self.anchor[1] if e.state & SHIFT else c)
            self.cur = (0, c)
            self.anchor = (MAX_ROWS - 1, self.anchor[1])
            self.drag = ("cols",)
        elif x < HX:
            self.anchor = (self.anchor[0] if e.state & SHIFT else r, MAX_COLS - 1)
            self.cur = (r, 0)
            self.drag = ("rows",)
        else:
            q = self.box
            hx, hy = self.X(q[3]) + s.col_w(q[3]) * self.zoom, self.Y(q[2]) + s.row_h(q[2]) * self.zoom
            if abs(x - hx) < 6 and abs(y - hy) < 6:
                self.drag = ("fill", q, q)
            else:
                self.cur = (r, c)
                if not e.state & SHIFT:
                    self.anchor = self.cur
                self.drag = ("sel",)
        self.refresh()
        return True

    def _motion(self, w, e):
        x, y = e.x, e.y
        d = self.drag
        if d and e.state & Gdk.ModifierType.BUTTON1_MASK:
            r, c = self.cell_at(max(x, HX + 1), max(y, HY + 1))
            if d[0] == "sel":
                self.cur = (r, c)
                self.refresh(reveal=True)
            elif d[0] == "cols":
                self.cur = (0, c)
                self.refresh()
            elif d[0] == "rows":
                self.cur = (r, 0)
                self.refresh()
            elif d[0] == "point":
                self._point_to((r, c), True)
            elif d[0] == "fill":
                a, b, c2, d2 = d[1]
                down, right = max(r - c2, a - r), max(c - d2, b - c)
                if down <= 0 and right <= 0:
                    t = d[1]
                elif down * 18 >= right * 66:
                    t = (min(a, r), b, max(c2, r), d2)
                else:
                    t = (a, min(b, c), c2, max(d2, c))
                self.drag = ("fill", d[1], t)
                self.area.queue_draw()
            elif d[0] == "size":
                _, ax, k, start, orig, _ = d
                new = max(0 if ax == "r" else 8, orig + ((x if ax == "c" else y) - start) / self.zoom)
                new = max(8, new)
                (self.sheet.colw if ax == "c" else self.sheet.rowh)[k] = new
                self.sheet.touch_geometry()
                self.drag = d[:5] + (new,)
                self.refresh()
            elif d[0] == "chart":
                px, py = self._sheet_xy(x, y)
                ch = dict(self.sheet.charts[self.chart_sel])
                if d[1] == "move":
                    ch["x"], ch["y"] = max(0, ch["x"] + px - d[2]), max(0, ch["y"] + py - d[3])
                else:
                    ch["w"], ch["h"] = max(120, ch["w"] + px - d[2]), max(90, ch["h"] + py - d[3])
                self.chart_tmp = ch
                self.area.queue_draw()
            return True
        b = self._border(x, y)
        q = self.box
        hx, hy = self.X(q[3]) + self.sheet.col_w(q[3]) * self.zoom, self.Y(q[2]) + self.sheet.row_h(q[2]) * self.zoom
        name = ({"c": "col-resize", "r": "row-resize"}[b[0]] if b else "crosshair" if abs(x - hx) < 6 and abs(y - hy) < 6 else
                "default" if x < HX or y < HY or self._chart_at(x, y) is not None else "cell")
        if name != getattr(self, "_cur", None):
            self._cur = name
            w.get_window().set_cursor(Gdk.Cursor.new_from_name(w.get_display(), name))
        return False

    def _release(self, w, e):
        d, self.drag = self.drag, None
        if not d:
            return False
        s = self.sheet
        if d[0] == "fill" and d[2] != d[1]:
            self.fill(d[1], d[2])
        elif d[0] == "size" and d[5] != d[4]:
            _, ax, k, _, orig, new = d
            sizes = s.colw if ax == "c" else s.rowh
            sizes[k] = orig                         # step back so the change is recorded as one undo step
            self._set_size(ax, [k], new)
        elif d[0] == "chart" and self.chart_tmp:
            ch, self.chart_tmp = self.chart_tmp, None
            i = self.chart_sel

            def go():
                self.sheet.charts[i] = ch
            self.session.change("Move chart", go, light=True)
            self.chart_sel = i
        self.refresh()
        return True

    def _set_size(self, ax, keys, new):
        s = self.sheet

        def go():
            for k in keys:
                (s.colw if ax == "c" else s.rowh)[k] = float(new)
        self.session.change("Resize", go, light=True)
        self._sizes()

    def _autofit(self, ax, k):
        s = self.sheet
        if ax == "r":
            return self._set_size("r", [k], s.auto.get(k, 18))
        w = 30
        for (r, c), x in s.cells.items():
            if c == k:
                t = self.session.shown(s, r, c)
                w = max(w, size_of(simple_layout(t[:300], x.style.get("size", 10), x.style.get("font"), x.style.get("b")))[0] + 10)
        self._set_size("c", [k], min(400, w))
        self.refresh()

    # -- filling
    def fill(self, src, dst):
        """Fill dst from src. Two or more numbers continue as a series, dates step by a day."""
        s = self.sheet
        a, b, c, d = src
        new = {}
        vertical = dst[0] != a or dst[2] != c
        n = (c - a if vertical else d - b) + 1
        for lane in (range(b, d + 1) if vertical else range(a, c + 1)):
            get = (lambda i: s.cells.get((a + i, lane))) if vertical else (lambda i: s.cells.get((lane, b + i)))
            cells = [get(i) for i in range(n)]
            nums = [x.raw for x in cells if x and not x.f and isinstance(x.raw, float)]
            step = None
            if len(nums) == n:
                if n > 1 and all(abs((nums[i + 1] - nums[i]) - (nums[1] - nums[0])) < 1e-9 * max(1, abs(nums[0])) for i in range(n - 1)):
                    step = nums[1] - nums[0]
                elif n == 1 and is_date_code(code_of(cells[0].style.get("fmt"))):
                    step = 1.0
            lo, hi = (dst[0] - a, dst[2] - a) if vertical else (dst[1] - b, dst[3] - b)
            for i in range(lo, hi + 1):
                if 0 <= i < n:
                    continue
                x = cells[i % n]
                key = (a + i, lane) if vertical else (lane, b + i)
                if x is None:
                    new[key] = None
                elif x.f:
                    shift = i - i % n
                    new[key] = Cell(None, x.style, fx.shift_copy(x.f, *((shift, 0) if vertical else (0, shift))))
                elif step is not None:
                    new[key] = Cell(round(nums[0] + step * i, 12), x.style)
                else:
                    new[key] = Cell(x.raw, x.style)
        self.session.set_cells(s, new, "Fill")
        self.anchor, self.cur = dst[2:], dst[:2]
        self.refresh()

    def cmd_fill_down(self):
        r1, c1, r2, c2 = self.data_box()
        if r1 == r2:
            if r1 == 0:
                return
            r1 -= 1
        self._copy_fill((r1, c1, r1, c2), [(r, c) for r in range(r1 + 1, r2 + 1) for c in range(c1, c2 + 1)], True)

    def cmd_fill_right(self):
        r1, c1, r2, c2 = self.data_box()
        if c1 == c2:
            if c1 == 0:
                return
            c1 -= 1
        self._copy_fill((r1, c1, r2, c1), [(r, c) for r in range(r1, r2 + 1) for c in range(c1 + 1, c2 + 1)], False)

    def _copy_fill(self, src, keys, down):
        s, new = self.sheet, {}
        for r, c in keys:
            fr, fc = (src[0], c) if down else (r, src[1])
            x = s.cells.get((fr, fc))
            new[(r, c)] = x and Cell(x.raw, x.style, x.f and fx.shift_copy(x.f, r - fr, c - fc))
        self.session.set_cells(s, new, "Fill")
        self.refresh()

    # -- clipboard
    def cmd_copy(self, cut=False):
        s = self.sheet
        r1, c1, r2, c2 = self.data_box()
        rows = [r for r in range(r1, r2 + 1) if r not in s.hidden]
        out = io.StringIO()
        w = csv.writer(out, delimiter="\t", lineterminator="\n")
        for r in rows:
            w.writerow([self.session.shown(s, r, c) for c in range(c1, c2 + 1)])
        text = out.getvalue().rstrip("\n")
        _clip.clear()
        _clip.update(text=text, cut=cut, sheet=s.id, size=(len(rows), c2 - c1 + 1), origin=(r1, c1), session=self.session.id,
                     cells={(i, c - c1): (s.cells[(r, c)], s.value(r, c), r, c) for i, r in enumerate(rows)
                            for c in range(c1, c2 + 1) if (r, c) in s.cells})
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        cb.set_text(text or " ", -1)
        cb.store()

    def cmd_cut(self):
        self.cmd_copy(cut=True)
        self.cmd_clear(everything=True)

    def cmd_paste(self, values=False):
        text = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text()
        r0, c0, r2, c2 = self.data_box()
        s, new = self.sheet, {}
        if text is None:
            return
        if _clip and text == (_clip["text"] or " "):
            h, w = _clip["size"]
            rows = max(1, (r2 - r0 + 1) // h) if (r2 - r0 + 1) % h == 0 else 1      # repeat into a larger selection
            cols = max(1, (c2 - c0 + 1) // w) if (c2 - c0 + 1) % w == 0 else 1
            for br in range(rows):
                for bc in range(cols):
                    for i in range(h):
                        for j in range(w):
                            got = _clip["cells"].get((i, j))
                            key = (r0 + br * h + i, c0 + bc * w + j)
                            if not got:
                                new[key] = None
                                continue
                            x, v, r, c = got
                            if values:
                                old = s.cells.get(key)
                                new[key] = Cell(v if not isinstance(v, Err) else v.code, old.style if old else
                                                {k: q for k, q in x.style.items() if k == "fmt"})
                            elif x.f and not _clip["cut"]:
                                new[key] = Cell(None, x.style, fx.shift_copy(x.f, key[0] - r, key[1] - c))
                            else:
                                new[key] = x
            size = (rows * h, cols * w)
        else:
            data = list(csv.reader(io.StringIO(text.replace("\r\n", "\n").rstrip("\n"), newline=""), delimiter="\t")) \
                if "\t" in text or "\n" in text else [[text]]
            for i, row in enumerate(data):
                for j, t in enumerate(row):
                    key = (r0 + i, c0 + j)
                    # text from other programs never becomes a live formula by accident of its first character
                    new[key] = make_cell(t, s.cells.get(key)) if not (t.startswith("=") and len(data) + len(row) > 2) else \
                        Cell(t, (s.cells.get(key) or Cell()).style)
            size = (len(data), max((len(r) for r in data), default=1))
        if r0 + size[0] > MAX_ROWS or c0 + size[1] > MAX_COLS:
            return message(self.win, "That does not fit here", "The pasted cells would run past the edge of the sheet.")
        self.session.set_cells(s, new, "Paste")
        self.cur, self.anchor = (r0, c0), (r0 + size[0] - 1, c0 + size[1] - 1)
        self.refresh()

    def cmd_paste_plain(self):
        self.cmd_paste(values=True)

    def cmd_clear(self, everything=False):
        s = self.sheet
        keys = [k for k in self.keys() if k in s.cells]
        if keys:
            self.session.set_cells(s, {k: None if everything or not s.cells[k].style else Cell(None, s.cells[k].style) for k in keys},
                                   "Clear")
        self.refresh()

    def cmd_select_all(self):
        rows, cols = self.sheet.used()
        self.cur, self.anchor = (0, 0), (max(0, rows - 1), max(0, cols - 1))
        self.refresh()

    # -- formatting
    def set_style(self, changes, label="Format cells"):
        s, new = self.sheet, {}
        for k in self.keys():
            x = s.cells.get(k) or Cell()
            st = dict(x.style)
            for a, v in changes.items():
                if v is None or v is False:
                    st.pop(a, None)
                else:
                    st[a] = v
            new[k] = Cell(x.raw, st, x.f)
        self.session.set_cells(s, new, label)
        self._sizes()
        self.refresh()

    def _toggle(self, k):
        x = self.sheet.cells.get(self.cur)
        self.set_style({k: not (x and x.style.get(k))})

    def cmd_bold(self):
        self._toggle("b")

    def cmd_italic(self):
        self._toggle("i")

    def cmd_underline(self):
        self._toggle("u")

    def cmd_wrap(self):
        self._toggle("wrap")

    def cmd_borders(self):
        self._toggle("bd")

    def _align(self, a):
        x = self.sheet.cells.get(self.cur)
        self.set_style({"align": None if x and x.style.get("align") == a else a})

    def cmd_align_left(self):
        self._align("left")

    def cmd_align_center(self):
        self._align("center")

    def cmd_align_right(self):
        self._align("right")

    def cmd_clear_format(self):
        s = self.sheet
        self.session.set_cells(s, {k: (Cell(s.cells[k].raw, {}, s.cells[k].f)) for k in self.keys() if k in s.cells}, "Clear formatting")
        self.refresh()

    def _pick_format(self, f):
        if f == "custom":
            self.cmd_number_format()
        elif f:
            self.set_style({"fmt": None if f == "general" else f}, "Number format")
            self.focus_canvas()

    def cmd_number_format(self):
        x = self.sheet.cells.get(self.cur)
        v = form(self.win, "Number format", [("code", "Format code", "entry", code_of(x.style.get("fmt") if x else None))], "Apply",
                 note="Examples: 0.00   #,##0   0.0%   \"$\"#,##0.00   yyyy-mm-dd   mmm d   hh:mm")
        if v and v["code"].strip():
            self.set_style({"fmt": None if v["code"].strip().lower() == "general" else v["code"].strip()}, "Number format")
        self.refresh()

    def cmd_col_width(self):
        _, c1, _, c2 = self.box
        v = form(self.win, "Column width", [("w", "Width (pt)", "int", self.sheet.col_w(c1), (8, 800))])
        if v:
            self._set_size("c", range(c1, min(c2, c1 + 500) + 1), v["w"])
            self.refresh()

    def cmd_row_height(self):
        r1, _, r2, _ = self.box
        v = form(self.win, "Row height", [("h", "Height (pt)", "int", self.sheet.row_h(r1), (8, 600))])
        if v:
            self._set_size("r", range(r1, min(r2, r1 + 5000) + 1), v["h"])
            self.refresh()

    def cmd_freeze(self):
        r, c = self.cur
        if (r, c) == (0, 0):
            return message(self.win, "Choose where to freeze", "Select the first cell that should scroll. Rows above it and columns to its left stay in view.")
        if self.X(c) > self.canvas.view[0] * .8 or self.Y(r) > self.canvas.view[1] * .8:
            return message(self.win, "That would freeze most of the window", "Select a cell nearer the top left.")
        self._freeze((r, c))

    def cmd_unfreeze(self):
        self._freeze((0, 0))

    def _freeze(self, v):
        s = self.sheet
        self.canvas.v.set_value(0)
        self.canvas.h.set_value(0)
        self.session.change("Freeze", lambda: setattr(s, "freeze", v), light=True)
        self.refresh()

    def cmd_page_setup(self):
        p = self.session.setup
        v = form(self.win, "Page setup", [
            ("paper", "Paper", "choice", p["paper"], list(PAPER)), ("landscape", "Landscape", "check", p["landscape"]),
            ("grid", "Print grid lines", "check", p["grid"]), ("fit", "Fit all columns on one page width", "check", p["fit"])])
        if v:
            self.session.change("Page setup", lambda: self.session.setup.update(v), light=True)

    # -- rows, columns, sheets
    def _structure(self, axis, side):
        r1, c1, r2, c2 = self.box
        a, b = (r1, r2) if axis == "r" else (c1, c2)
        n = b - a + 1
        if n > 5000:
            return message(self.win, "That is a lot of rows or columns", "Select 5,000 or fewer at a time.")
        self.session.structure(self.sheet, axis, a if side != 1 else b + 1, n if side else -n)
        if side == 0:
            self.cur = self.anchor = (r1, c1)
        self.refresh(reveal=True)

    def cmd_row_above(self):
        self._structure("r", -1)

    def cmd_row_below(self):
        self._structure("r", 1)

    def cmd_col_left(self):
        self._structure("c", -1)

    def cmd_col_right(self):
        self._structure("c", 1)

    def cmd_row_delete(self):
        self._structure("r", 0)

    def cmd_col_delete(self):
        self._structure("c", 0)

    def cmd_new_sheet(self):
        self.finish()
        self.session.add_sheet()
        self._refresh_tabs()
        self.show_sheet(self.session.active)

    def cmd_rename_sheet(self):
        v = form(self.win, "Rename sheet", [("n", "Name", "entry", self.sheet.name)], "Rename")
        if v:
            try:
                self.session.rename(self.sheet, v["n"])
            except core.OfficeError as e:
                message(self.win, "That name cannot be used", str(e))
            self._refresh_tabs()

    def cmd_copy_sheet(self):
        def go():
            s = self.sheet.copy()
            s.id, s.name = core.new_id(), self.session.unique_name(self.sheet.name)
            self.session.sheets.insert(self.session.active + 1, s)
            self.session.active += 1
        self.session.change("Duplicate sheet", go)
        self._refresh_tabs()
        self.show_sheet(self.session.active)

    def _move_sheet(self, d):
        i, n = self.session.active, len(self.session.sheets)
        if 0 <= i + d < n:
            def go():
                q = self.session.sheets
                q[i], q[i + d] = q[i + d], q[i]
                self.session.active = i + d
            self.session.change("Move sheet", go, light=True)
            self._refresh_tabs()

    def cmd_sheet_left(self):
        self._move_sheet(-1)

    def cmd_sheet_right(self):
        self._move_sheet(1)

    def cmd_delete_sheet(self):
        if len(self.session.sheets) == 1:
            return message(self.win, "A spreadsheet needs at least one sheet")
        if self.sheet.cells and ask(self.win, f"Delete \u201c{self.sheet.name}\u201d?", "Formulas that use this sheet will show #REF!. You can undo this.",
                                    ["Cancel", "Delete"], 1) != 1:
            return
        i = self.session.active

        def go():
            del self.session.sheets[i]
            self.session.active = max(0, i - 1)
        self.session.change("Delete sheet", go)
        self._refresh_tabs()
        self.show_sheet(self.session.active)

    # -- data
    def _region(self):
        """The block of data around the cursor, or the selection when it covers several rows."""
        r1, c1, r2, c2 = self.data_box()
        s = self.sheet
        if r1 != r2:
            return r1, c1, min(r2, max(r1, s.extent()[0] - 1)), c2
        full = lambda r, c: (r, c) in s.cells and not s.cells[(r, c)].empty
        grown = True
        while grown:
            grown = False
            for cond, ch in (
                    (r1 > 0 and any(full(r1 - 1, c) for c in range(max(0, c1 - 1), c2 + 2)), (-1, 0, 0, 0)),
                    (any(full(r2 + 1, c) for c in range(max(0, c1 - 1), c2 + 2)), (0, 0, 1, 0)),
                    (c1 > 0 and any(full(r, c1 - 1) for r in range(max(0, r1 - 1), r2 + 2)), (0, -1, 0, 0)),
                    (any(full(r, c2 + 1) for r in range(max(0, r1 - 1), r2 + 2)), (0, 0, 0, 1))):
                if cond:
                    r1, c1, r2, c2 = r1 + ch[0], c1 + ch[1], r2 + ch[2], c2 + ch[3]
                    grown = True
        return r1, c1, r2, c2

    def _has_header(self, b):
        """First row is text over at least one column of numbers."""
        s = self.sheet
        top = [s.value(b[0], c) for c in range(b[1], b[3] + 1)]
        under = [s.value(b[0] + 1, c) for c in range(b[1], b[3] + 1)] if b[2] > b[0] else []
        return bool(under) and all(isinstance(v, str) or v is None for v in top) and any(isinstance(v, float) for v in under)

    def _sort(self, desc):
        b = self._region()
        head = self._has_header(b) if not (self.sheet.filter and self.sheet.filter["box"][0] == b[0]) else True
        if self.sheet.hidden:
            return message(self.win, "Clear the filter first", "Sorting works on every row, so hidden rows would move too.")
        self.session.sort(self.sheet, b, max(b[1], min(self.cur[1], b[3])), desc, head)
        self.refresh()
        self.win.status.set_text(f"Sorted {box_text(b)} by column {col_name(self.cur[1])}" + (", keeping the first row as headings" if head else ""))

    def cmd_sort_asc(self):
        self._sort(False)

    def cmd_sort_desc(self):
        self._sort(True)

    def cmd_filter(self):
        s = self.sheet
        b = None if s.filter else self._region()
        if b and b[0] == b[2]:
            return message(self.win, "Nothing to filter", "Click inside a table with a heading row and data under it.")
        self.session.change("Filter", lambda: setattr(s, "filter", {"box": list(b), "hide": {}} if b else None), light=True)
        self._sizes()
        self.refresh()

    def _filter_popover(self, c, x, y, size):
        s = self.sheet
        r1, _, r2, _ = s.filter["box"]
        r2 = min(r2, s.extent()[0] - 1)
        hide = set(s.filter["hide"].get(c, []))
        texts = sorted({self.session.shown(s, r, c) for r in range(r1 + 1, r2 + 1)},
                       key=lambda t: (t != "", len(t) if t.replace(".", "").isdigit() else 0, t.casefold()))
        pop = Gtk.Popover(relative_to=self.area)
        css(pop, "oe")
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), int(size), int(size)
        pop.set_pointing_to(rect)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        box.add(section("Show rows with"))
        sw = Gtk.ScrolledWindow(min_content_height=min(260, 30 * len(texts) + 6), min_content_width=220, hscrollbar_policy=Gtk.PolicyType.NEVER)
        lst = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        checks = []
        for t in texts[:1000]:
            cb = Gtk.CheckButton(label=t or "(blank)", active=t not in hide)
            checks.append((t, cb))
            lst.add(cb)
        sw.add(lst)
        box.add(sw)
        if len(texts) > 1000:
            box.add(label("Showing the first 1,000 values", "dim"))
        row = Gtk.Box(spacing=6)

        def all_(on):
            for _, k in checks:
                k.set_active(on)

        def apply():
            off = [t for t, k in checks if not k.get_active()]
            pop.popdown()

            def go():
                h = dict(s.filter["hide"])
                h[c] = off
                s.filter = {"box": s.filter["box"], "hide": {k: v for k, v in h.items() if v}}
            self.session.change("Filter", go, light=True)
            self._sizes()
            self.refresh()
        for t, f in (("All", lambda: all_(True)), ("None", lambda: all_(False)), ("Apply", apply)):
            row.add(text_button(t, f))
        box.add(row)
        pop.add(box)
        box.show_all()
        pop.popup()

    def cmd_recalculate(self):
        self.session.recalc([(s.id,) + k for s in self.session.sheets for k, x in s.cells.items() if x.f])
        self.refresh()

    def cmd_sum(self):
        s = self.sheet
        r1, c1, r2, c2 = self.data_box()
        num = lambda r, c: isinstance(s.value(r, c), float)
        if (r1, c1) != (r2, c2):                    # totals under the selected columns
            new = {}
            for c in range(c1, c2 + 1):
                if any(num(r, c) for r in range(r1, r2 + 1)):
                    new[(r2 + 1, c)] = make_cell(f"=SUM({box_text((r1, c, r2, c))})", s.cells.get((r2, c)))
            if new:
                self.session.set_cells(s, new, "Sum")
            return self.refresh()
        r, c = self.cur
        a = r
        while a > 0 and num(a - 1, c):
            a -= 1
        if a < r:
            t = f"=SUM({box_text((a, c, r - 1, c))})"
        else:
            b = c
            while b > 0 and num(r, b - 1):
                b -= 1
            t = f"=SUM({box_text((r, b, r, c - 1))})" if b < c else "=SUM("
        self.begin(t)

    def cmd_find(self):
        v = form(self.win, "Find", [("t", "Find", "entry", self.last_find)], "Find next")
        if not v or not v["t"]:
            return
        self.last_find = v["t"]
        t = v["t"].casefold()
        s = self.sheet
        keys = sorted(k for k in s.cells if t in self.session.shown(s, *k).casefold() or t in edit_text(s.cells[k]).casefold())
        if not keys:
            return message(self.win, "Not found", f"\u201c{v['t']}\u201d is not on this sheet.")
        self.cur = self.anchor = next((k for k in keys if k > self.cur), keys[0])
        self.refresh(reveal=True)
        self.win.status.set_text(f"{keys.index(self.cur) + 1} of {len(keys)} matches")

    # -- charts
    def cmd_insert_chart(self):
        b = self._region()
        if b[:2] == b[2:]:
            return message(self.win, "Choose the data first", "Select the cells to chart, headings included.")
        first = not isinstance(self.sheet.value(min(b[0] + 1, b[2]), b[1]), float) if b[3] > b[1] else False
        spec = {"type": "column", "title": "", "range": box_text(b), "header": self._has_header(b), "labels": first}
        spec = self._ask_chart(spec, "Insert")
        if not spec:
            return
        x = self.sheet.col_x(b[3] + 1) + 14
        spec.update(id=core.new_id(), x=x, y=self.sheet.row_y(b[0]) + 6, w=380, h=230)
        self.session.change("Insert chart", lambda: self.sheet.charts.append(spec), light=True)
        self.chart_sel = len(self.sheet.charts) - 1
        self.refresh()

    def _ask_chart(self, c, ok):
        while True:
            v = form(self.win, "Chart", [
                ("type", "Type", "choice", c["type"], KINDS), ("title", "Title", "entry", c["title"]),
                ("range", "Data", "entry", c["range"]), ("header", "First row holds series names", "check", c["header"]),
                ("labels", "First column holds labels (or X values)", "check", c["labels"])], ok)
            if not v:
                return None
            try:
                self.session.resolve(self.sheet, v["range"])
                return v
            except (ValueError, fx.SyntaxProblem):
                message(self.win, "That range was not understood", "Use a range such as A1:C9 or Sheet2!A1:C9.")
                c = v

    def _chart_form(self, i):
        v = self._ask_chart(self.sheet.charts[i], "Apply")
        if v:
            self.session.change("Edit chart", lambda: self.sheet.charts.__setitem__(i, {**self.sheet.charts[i], **v}), light=True)
        self.refresh()

    def _delete_chart(self):
        i, self.chart_sel = self.chart_sel, None
        self.session.change("Delete chart", lambda: self.sheet.charts.pop(i), light=True)

    # -- view
    def cmd_zoom_in(self):
        self.set_zoom(self.zoom * 1.15)

    def cmd_zoom_out(self):
        self.set_zoom(self.zoom / 1.15)

    def cmd_zoom_reset(self):
        self.set_zoom(1.25)

    def cmd_zoom_fit(self):
        rows, cols = self.sheet.used()
        if cols:
            self.set_zoom((self.canvas.view[0] - HX - 6) / self.sheet.col_x(cols))

    def cmd_undo(self):
        self.finish(cancel=True)
        self.session.undo.undo()
        self.refresh()

    def cmd_redo(self):
        self.session.undo.redo()
        self.refresh()
