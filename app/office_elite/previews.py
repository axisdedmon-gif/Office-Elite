"""The two boxes beside a paper: the same words, live, in the two styles it is not written in."""
from gi.repository import Gtk

from . import paper
from .textlayout import simple_layout, size_of, PangoCairo
from .widgets import Canvas, css, debounce, label, text_button

GAP = 9


def draw_hints(cr, lay, blocks, n):
    """Grey reminders on the empty lines of a paper's heading. They never print."""
    for f in lay.pages[n].frags:
        if f.path is None or len(f.path) != 1 or f.li or len(f.pl.para):
            continue
        st = blocks[f.path[0]].attrs.get("style")
        t = paper.HINTS.get("title" if st == "title2" else st)
        if t:
            l = simple_layout(t, 12, lay.look.font, italic=True)
            w, _ = size_of(l)
            x = f.x + ((f.pl.width - w) / 2 if f.pl.base.get("align") == "center" else 0)
            cr.set_source_rgb(.56, .6, .64)
            cr.move_to(x, f.y + (f.h - size_of(l)[1]) / 2)
            PangoCairo.show_layout(cr, l)


class Box(Gtk.Box):
    """One style: its name, a button to switch to it, and its pages."""

    def __init__(self, owner):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        css(self, "preview-box")
        self.owner, self.style, self.lay, self.blocks = owner, None, None, ()
        top = Gtk.Box(spacing=8)
        self.name = label("", "heading")
        self.pages = label("", "dim")
        self.use = text_button("Use this", lambda: owner.view.cmd_paper(self.style))
        top.pack_start(self.name, False, False, 0)
        top.pack_start(self.pages, True, True, 0)
        top.pack_end(self.use, False, False, 0)
        self.pack_start(top, False, False, 0)
        self.canvas = Canvas(self.paint)
        self.canvas.area.set_can_focus(False)
        self.canvas.hbar.set_no_show_all(True)
        self.canvas.area.connect("size-allocate", lambda *_: self.fit())
        self.pack_start(self.canvas, True, True, 0)
        self.follow = None

    @property
    def z(self):
        return max(.1, (self.canvas.view[0] - 2 * GAP) / (self.lay.pw if self.lay else 612))

    def fit(self):
        if self.lay:
            size = (10, len(self.lay.pages) * (self.lay.ph * self.z + GAP) + GAP)
            if size != self.canvas.size:
                self.canvas.set_size(*size)

    def show_style(self, style, caret):
        self.style = style
        s = self.owner.view.session
        self.lay, where, num = s.converted(style)
        self.blocks = self.lay.blocks
        n = len(self.lay.pages)
        self.name.set_text(paper.LONG[style])
        self.pages.set_text(f"live, {n} page{'' if n == 1 else 's'}")
        self.use.set_tooltip_text(f"Turn this document into {paper.NAMES[style]}")
        self.fit()
        i = where.get(caret[0][0])
        if i is not None and i < len(self.blocks) and (i, caret[1]) != self.follow:
            path = (i,) + caret[0][1:]
            self.follow = (i, caret[1])
            if path in self.lay.by_path:                   # keep the line being written in sight
                p, _, y, h = self.lay.caret((path, min(caret[1], len(self.lay.frags[self.lay.by_path[path][0]].pl.text))))
                top, room = p * (self.lay.ph * self.z + GAP), self.canvas.view[1]
                line = GAP + top + y * self.z
                if line + h * self.z + 20 <= top + room:   # the page from its top edge, as long as the line fits
                    self.canvas.v.set_value(top)
                else:
                    self.canvas.reveal(0, line, 2, h * self.z, 34)
        self.canvas.area.queue_draw()
        return num

    def paint(self, cr, w, h):
        cr.set_source_rgb(.702, .725, .737)
        cr.paint()
        if not self.lay:
            return
        z, step = self.z, self.lay.ph * self.z + GAP
        for n in range(max(0, int((self.canvas.sy - GAP) // step)), len(self.lay.pages)):
            y = GAP + n * step - self.canvas.sy
            if y > h:
                break
            cr.save()
            cr.translate(GAP, round(y))
            cr.scale(z, z)
            cr.rectangle(0, 0, self.lay.pw, self.lay.ph)
            cr.clip()
            self.lay.draw_page(cr, n)
            draw_hints(cr, self.lay, self.blocks, n)
            cr.restore()


class StylePreviews(Gtk.Box):
    def __init__(self, view):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        css(self, "previews")
        self.view = view
        self.a, self.b = Box(self), Box(self)
        self.set_hexpand(False)                            # exactly the width it is given
        self.pack_start(self.a, True, True, 0)
        self.pack_start(self.b, True, True, 0)
        self.note = Gtk.Box(spacing=8)
        self.note_text = label("", wrap=True)
        self.note_text.set_max_width_chars(20)
        self.note.pack_start(self.note_text, True, True, 0)
        self.note.pack_end(text_button("Sources\u2026", lambda: view.win.run_command("sources")), False, False, 0)
        self.note.set_no_show_all(True)
        self.pack_start(self.note, False, False, 0)

    def update(self):
        """Convert again right away when the page is short, or once typing pauses when it is long."""
        if self.get_visible() and self.view.session.paper:
            (self.now if len(self.view.session.blocks) < 60 else self.later)()

    @debounce(180)
    def later(self):
        self.now()

    def now(self):
        s = self.view.session
        if not s.paper or not self.get_visible():
            return
        num = None
        for box, style in zip((self.a, self.b), paper.others(s.paper)):
            num = box.show_style(style, self.view.text.caret)
        loose = list(dict.fromkeys(num.loose)) if num else []
        if loose:
            self.note_text.set_text(f"{', '.join(loose[:2])}{' and more' if len(loose) > 2 else ''} cannot be converted until the source is added.")
            for w in self.note.get_children():
                w.show_all()
        self.note.set_visible(bool(loose))
