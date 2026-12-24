"""Caret, selection, keyboard, mouse, input method and clipboard for the shared rich-text model."""
import json

import cairo
from gi.repository import Gdk, GLib, Gtk

from . import textmodel as tm
from .paper import FRONT

RICH = "application/x-office-elite-richtext"
CTRL, SHIFT = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK
_clip = {}          # rich copy kept in this process, matched to the system clipboard by plain text


class TextController:
    """host supplies: blocks, frags (FragSet), commit(blocks,label,merge,before,after), refresh(),
    media (core.Media), widget."""

    def __init__(self, host, widget):
        self.host = host
        self.caret = self.anchor = tm.start_pos(host.blocks)
        self.pending = None              # style chosen with no selection, used by the next typed text
        self.goal = None
        self.drag = None
        self.eol = False                 # caret drawn at the end of a wrapped line
        self.im = Gtk.IMMulticontext()
        self.im.set_use_preedit(False)
        self.im.connect("commit", lambda _, s: self.type_text(s))
        self.blink = True
        self._timer = 0
        self.widget = widget

    # -- focus and blinking
    def focus(self, on):
        if on:
            self.im.set_client_window(self.widget.get_window())
            self.im.focus_in()
            if not self._timer:
                self._timer = GLib.timeout_add(550, self._tick)
            self.blink = True
        else:
            self.im.focus_out()
            if self._timer:
                GLib.source_remove(self._timer)
                self._timer = 0
            self.blink = False
        self.host.refresh()

    def _tick(self):
        self.blink = not self.blink
        self.host.refresh()
        return True

    # -- state
    @property
    def blocks(self):
        return self.host.blocks

    @property
    def sel(self):
        """Ordered selection or None."""
        if self.caret == self.anchor:
            return None
        return tm.expand_selection(self.blocks, self.anchor, self.caret)

    def fix(self):
        self.caret, self.anchor = tm.clamp(self.blocks, self.caret), tm.clamp(self.blocks, self.anchor)

    def move(self, pos, extend=False, keep_goal=False, eol=False):
        self.caret = pos
        self.eol = eol
        if not extend:
            self.anchor = pos
        if not keep_goal:
            self.goal = None
        self.pending = None
        self.blink = True
        self.host.session.undo.seal()
        self.host.refresh(reveal=True)

    def restore(self, state):
        if state:
            self.caret, self.anchor = state
        self.fix()
        self.goal = self.pending = None
        self.host.refresh(reveal=True)

    def edit(self, blocks, caret, label, merge=None, anchor=None):
        before = (self.caret, self.anchor)
        self.caret = caret
        self.anchor = caret if anchor is None else anchor
        self.goal, self.eol, self.blink = None, False, True
        self.host.commit(blocks, label, merge, before, (self.caret, self.anchor))

    # -- typing
    def current_style(self):
        if self.pending is not None:
            return self.pending
        a = self.sel
        path, off = a[0] if a else self.caret
        para = tm.get(self.blocks, path)
        if a and off < len(para):
            off += 1
        elif off == 0 and len(para):
            off = 1
        return para.style_at(off)

    def type_text(self, s, label="Typing"):
        if not s:
            return
        style = self.current_style()
        blocks, pos = self.blocks, self.caret
        merge = "type" if len(s) < 4 and s not in ("\n",) else None
        if self.sel:
            blocks, pos = tm.delete_range(blocks, *self.sel)
            merge = None
        blocks, pos = tm.insert_text(blocks, pos, s, style)
        self.pending = None
        self.edit(blocks, pos, label, merge)

    def insert_fragment(self, new, label="Paste"):
        blocks, pos = self.blocks, self.caret
        if self.sel:
            blocks, pos = tm.delete_range(blocks, *self.sel)
        blocks, pos = tm.insert_blocks(blocks, pos, new)
        self.edit(blocks, pos, label)

    def insert_picture(self, key, w, h):
        self.insert_fragment([tm.Para([(tm.OBJ, {"img": {"m": key, "w": round(w, 2), "h": round(h, 2)}})])],
                             "Insert picture")

    def delete(self, direction, word=False):
        if self.sel:
            b, p = tm.delete_range(self.blocks, *self.sel)
            return self.edit(b, p, "Delete")
        path, off = self.caret
        para = tm.get(self.blocks, path)
        if direction < 0 and off == 0:
            if para.attrs.get("list") or para.attrs.get("pb") or para.attrs.get("left"):
                lv = para.attrs.get("level", 0)
                ch = {"level": lv - 1 or None} if para.attrs.get("list") and lv else (
                    {"list": None, "level": None} if para.attrs.get("list") else
                    ({"pb": None} if para.attrs.get("pb") else {"left": None}))
                return self.edit(tm.map_paras(self.blocks, {path: para.with_attrs(ch)}), self.caret, "Outdent")
        q = tm.step(self.blocks, self.caret, direction, word)
        if q == self.caret:
            return
        if q[0] != path and any(tm.get(self.blocks, p).attrs.get("style") in FRONT + ("title2", "refhead") for p in (path, q[0])):
            return self.move(q)                               # the parts of a paper stay separate lines
        if q[0] != path and not tm.same_container(q[0], path):
            # beside a table: step over the edge, or drop an empty paragraph
            if len(para) == 0 and len(path) == 1 and path[0] < len(self.blocks) - 1:
                return self.edit(self.blocks[:path[0]] + self.blocks[path[0] + 1:],
                                 tm.clamp(self.blocks, q if direction < 0 else (path, 0)), "Delete")
            return self.move(q)
        a, b = tm.order(self.caret, q)
        blocks, p = tm.delete_range(self.blocks, a, b)
        self.edit(blocks, p, "Delete", "del%d" % direction if a[0] == b[0] else None)

    def enter(self):
        blocks, pos = self.blocks, self.caret
        if self.sel:
            blocks, pos = tm.delete_range(blocks, *self.sel)
        para = tm.get(blocks, pos[0])
        i = pos[0][0]
        if len(pos[0]) == 1 and para.attrs.get("style") in FRONT and i + 1 < len(blocks) and isinstance(blocks[i + 1], tm.Para) and (
                pos[1] == len(para)) and not self.sel:        # Enter goes to the next line of a paper's heading
            j = i + 1
            if blocks[j].attrs.get("style") == "title2" and j + 1 < len(blocks) and isinstance(blocks[j + 1], tm.Para):
                j += 1
            return self.move(((j,), len(blocks[j])))
        if para.attrs.get("list") and not len(para):          # Enter on an empty item leaves the list
            return self.edit(tm.map_paras(blocks, {pos[0]: para.with_attrs({"list": None, "level": None})}), pos, "Enter")
        blocks, pos = tm.split_para(blocks, pos)
        self.edit(blocks, pos, "New paragraph")

    # -- formatting
    def set_style(self, changes, label="Format text"):
        if self.sel:
            a, b = self.sel
            blocks = tm.style_range(self.blocks, a, b, changes)
            self.edit(blocks, self.caret, label, anchor=self.anchor)
        else:
            s = dict(self.current_style())
            for k, v in changes.items():
                if v is None:
                    s.pop(k, None)
                else:
                    s[k] = v
            self.pending = s
            self.host.refresh()

    def effective(self, key):
        s = self.current_style()
        if key in s:
            return s[key]
        return self.host.look.style(tm.get(self.blocks, self.caret[0])).get(key)

    def toggle(self, key):
        on = not self.effective(key)
        base = self.host.look.style(tm.get(self.blocks, self.caret[0])).get(key)
        self.set_style({key: True if on else (False if base else None)}, "Format text")

    def set_para(self, changes, label="Format paragraph"):
        a, b = self.sel or (self.caret, self.caret)
        self.edit(tm.para_range(self.blocks, a, b, changes), self.caret, label, anchor=self.anchor)

    def toggle_list(self, kind):
        cur = tm.get(self.blocks, self.caret[0]).attrs.get("list")
        self.set_para({"list": None, "level": None} if cur == kind else {"list": kind}, "List")

    def indent(self, by):
        a, b = self.sel or (self.caret, self.caret)
        ch = {}
        for p, _, _ in tm.ranges(self.blocks, a, b):
            x = tm.get(self.blocks, p)
            if x.attrs.get("list"):
                ch[p] = x.with_attrs({"level": max(0, min(5, x.attrs.get("level", 0) + by)) or None})
            else:
                ch[p] = x.with_attrs({"left": max(0, x.attrs.get("left", 0) + by * 24) or None})
        self.edit(tm.map_paras(self.blocks, ch), self.caret, "Indent", anchor=self.anchor)

    # -- clipboard
    def copy(self):
        if not self.sel:
            return False
        part = tm.extract(self.blocks, *self.sel)
        text = tm.plain_text(part)
        keys = tm.used_media(tuple(part) or (tm.Para(),))
        _clip.clear()
        _clip.update(kind="text", text=text, blocks=json.dumps(tm.blocks_to_json(part)),
                     media={k: self.host.media.get(k) for k in keys})
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        cb.set_text(text or " ", -1)
        cb.store()
        return True

    def cut(self):
        if self.copy():
            b, p = tm.delete_range(self.blocks, *self.sel)
            self.edit(b, p, "Cut")

    def paste(self, plain=False):
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        text = cb.wait_for_text()
        if not plain and _clip.get("kind") == "text" and (text or "") == (_clip["text"] or " "):
            for k, v in _clip["media"].items():
                if v:
                    self.host.media.items.setdefault(k, v)
            blocks = [tm.Table.from_json(d) if d["t"] == "table" else tm.Para.from_json(d)
                      for d in json.loads(_clip["blocks"])]
            return self.insert_fragment(blocks)
        if text is None:
            pb = cb.wait_for_image()
            if pb:
                ok, data = pb.save_to_bufferv("png", [], [])
                if ok:
                    key = self.host.media.add(bytes(data))
                    k = min(1, 400 / pb.get_width())
                    self.insert_picture(key, pb.get_width() * k * .75, pb.get_height() * k * .75)
            return
        self.type_text(text, "Paste")

    def select_all(self):
        self.anchor, self.caret = tm.start_pos(self.blocks), tm.end_pos(self.blocks)
        self.host.refresh()

    # -- keyboard. Returns True when handled.
    def key(self, e):
        if self.im.filter_keypress(e):
            return True
        k, ctrl, shift = Gdk.keyval_name(e.keyval) or "", bool(e.state & CTRL), bool(e.state & SHIFT)
        k = {"KP_Left": "Left", "KP_Right": "Right", "KP_Up": "Up", "KP_Down": "Down", "KP_Home": "Home", "KP_End": "End",
             "KP_Page_Up": "Page_Up", "KP_Page_Down": "Page_Down", "KP_Delete": "Delete", "KP_Enter": "Return",
             "ISO_Left_Tab": "Tab"}.get(k, k)
        fr = self.host.frags
        if k in ("Left", "Right"):
            d = 1 if k == "Right" else -1
            if self.sel and not shift and not ctrl:
                self.move(self.sel[1 if d > 0 else 0])
            else:
                self.move(tm.step(self.blocks, self.caret, d, ctrl), shift)
        elif k in ("Up", "Down", "Page_Up", "Page_Down"):
            d = 1 if k in ("Down", "Page_Down") else -1
            if self.goal is None:
                self.goal = fr.caret(self.caret, self.eol)[1]
            pos = self.caret
            for _ in range(self.host.page_lines() if k.startswith("Page") else 1):
                n = fr.vertical(pos, d, self.goal)
                if n is None:
                    if pos == self.caret:
                        pos = fr.line_edge(pos, d > 0)
                    break
                pos = n
            self.move(pos, shift, keep_goal=True)
        elif k in ("Home", "End"):
            if ctrl:
                self.move(tm.end_pos(self.blocks) if k == "End" else tm.start_pos(self.blocks), shift)
            else:
                self.move(fr.line_edge(self.caret, k == "End"), shift, eol=k == "End")
        elif k == "BackSpace":
            self.delete(-1, ctrl)
        elif k == "Delete":
            self.delete(1, ctrl)
        elif k == "Return" and not ctrl:
            self.enter()
        elif k == "Tab" and not ctrl:
            path = self.caret[0]
            para = tm.get(self.blocks, path)
            if len(path) == 4:
                self._next_cell(-1 if shift else 1)
            elif para.attrs.get("list") and self.caret[1] == 0 or shift:
                self.indent(-1 if shift else 1)
            else:
                self.type_text("\t")
        else:                                              # a plain letter that the input method left to us
            c = Gdk.keyval_to_unicode(e.keyval)
            if c < 32 or c == 127 or ctrl or e.state & Gdk.ModifierType.MOD1_MASK:
                return False
            self.type_text(chr(c))
        return True

    def _next_cell(self, d):
        i, r, c, _ = self.caret[0]
        t = self.blocks[i]
        n = r * len(t.widths) + c + d
        if n < 0:
            return
        if n >= len(t.rows) * len(t.widths):
            b, p = tm.table_op(self.blocks, (i, r, 0, 0), "row-below")
            return self.edit(b, p, "Add row")
        r, c = divmod(n, len(t.widths))
        last = len(t.rows[r][c].paras) - 1
        self.anchor = ((i, r, c, 0), 0)
        self.caret = ((i, r, c, last), len(t.rows[r][c].paras[last]))
        self.host.refresh(reveal=True)

    # -- mouse, in page coordinates
    def press(self, page, x, y, e):
        pos = self.host.frags.hit(page, x, y)
        if pos is None:
            return
        self.drag = "char"
        if e.type == Gdk.EventType._2BUTTON_PRESS:
            self.anchor, self.caret = tm.word_at(self.blocks, pos)
            self.drag = "word"
            self.host.refresh()
        elif e.type == Gdk.EventType._3BUTTON_PRESS:
            self.anchor, self.caret = (pos[0], 0), (pos[0], len(tm.get(self.blocks, pos[0])))
            self.host.refresh()
        else:
            if e.state & CTRL:
                link = tm.get(self.blocks, pos[0]).slice(pos[1], pos[1] + 1)
                if link and link[0][1].get("link"):
                    self.host.open_link(link[0][1]["link"])
                    self.drag = None
                    return
            self.move(pos, bool(e.state & SHIFT))

    def motion(self, page, x, y):
        if self.drag:
            pos = self.host.frags.hit(page, x, y)
            if pos and pos != self.caret:
                if self.drag == "word":
                    a, b = tm.word_at(self.blocks, pos)
                    pos = b if pos >= self.anchor else a
                self.caret = pos
                self.host.refresh(reveal=True)

    def release(self):
        self.drag = None

    # -- drawing, in page coordinates
    def draw_selection(self, cr, page):
        if self.sel:
            cr.set_source_rgba(.2, .5, .85, .28)
            for n, x, y, w, h in self.host.frags.selection_rects(*self.sel):
                if n == page:
                    cr.rectangle(x, y, w, h)
            cr.fill()

    def draw_caret(self, cr, page, zoom=1.0):
        n, x, y, h = self.host.frags.caret(self.caret, self.eol)
        if n == page and self.blink and not self.sel:
            cr.set_source_rgb(.05, .12, .2)
            cr.set_antialias(cairo.ANTIALIAS_NONE)
            cr.rectangle(x, y, 1.6 / zoom, h)
            cr.fill()
            cr.set_antialias(cairo.ANTIALIAS_DEFAULT)

    def im_cursor(self, x, y, h):
        r = Gdk.Rectangle()
        r.x, r.y, r.width, r.height = int(x), int(y), 1, int(h)
        self.im.set_cursor_location(r)

    def close(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
