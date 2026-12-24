"""Document session: content, page setup and the paginated output shared by every path."""
import io

from . import core, paper, textmodel as tm
from .textlayout import DocLayout, Look, default_font, new_page_setup, write_pdf


class DocumentSession(core.Session):
    kind = "document"

    def __init__(self):
        super().__init__()
        self.blocks = (tm.Para(),)
        self.page = new_page_setup()
        self.font = default_font()
        self.styles = {}
        self.paper = None                # None, "mla", "apa" or "chicago"
        self.sources = ()                # what the citations point at
        self.info = {}                   # facts the present style has no line for, such as the school in MLA
        self._layout = None
        self._words = (None, 0)

    @classmethod
    def new_paper(cls, style, author=""):
        s = cls()
        if style:
            s.paper, s.font = style, paper.FONT
            s.page = paper.page(style, s.page)
            s.blocks = paper.new_blocks(style, author)
        return s

    # -- storage
    def to_json(self):
        d = {"blocks": tm.blocks_to_json(self.blocks), "page": self.page, "font": self.font, "styles": self.styles}
        if self.paper or self.sources:
            d.update(paper=self.paper, sources=list(self.sources), info=self.info)
        return d

    def load_json(self, d):
        self.blocks = tm.blocks_from_json(d["blocks"])
        self.page = {**new_page_setup(), **d["page"]}
        self.font = d.get("font") or default_font()
        self.styles = d.get("styles", {})
        self.paper = d.get("paper") if d.get("paper") in paper.NAMES else None
        self.sources, self.info = tuple(d.get("sources") or ()), dict(d.get("info") or {})
        self._layout = None

    def used_media(self):
        return tm.used_media(self.blocks)

    # -- editing
    def set_blocks(self, blocks, label="Edit", merge=None, before=None, after=None, restore=None):
        """Replace the content reversibly. restore(caret) is called after undo or redo."""
        blocks = tm.normalise(blocks)
        if self.paper:
            blocks = paper.refresh(blocks, self.paper, self.sources, self.blocks)[0]
        i, old, new = tm_splice(self.blocks, blocks)
        prev = self.blocks
        self._put(blocks)

        def undo():
            self._put(prev)
            if restore:
                restore(before)

        def redo():
            self._put(blocks)
            if restore:
                restore(after)
        # prev and blocks share all unchanged paragraphs, so holding both costs only references
        self.undo.push(label, undo, redo, merge, cost=64 * (len(old) + len(new)) + 8 * len(blocks))

    def set_setup(self, page=None, font=None, styles=None, label="Page setup"):
        old = (self.page, self.font, self.styles)
        new = (page or self.page, font or self.font, self.styles if styles is None else styles)

        def put(v):
            self.page, self.font, self.styles = v
            self._layout = None
        put(new)
        self.undo.push(label, lambda: put(old), lambda: put(new))

    def change(self, label, **new):
        """Set any of blocks, page, font, paper, sources and info together, as one undo step."""
        if "blocks" not in new and new.get("paper", self.paper):
            new["blocks"] = self.blocks
        if "blocks" in new:
            new["blocks"] = tm.normalise(new["blocks"])
            style = new.get("paper", self.paper)
            if style:
                new["blocks"] = paper.refresh(new["blocks"], style, new.get("sources", self.sources), None if "paper" in new else self.blocks)[0]
        old = {k: getattr(self, k) for k in new}

        def put(v):
            for k, x in v.items():
                setattr(self, k, x)
            self._layout = None
        put(new)
        self.undo.push(label, lambda: put(old), lambda: put(new), cost=64 * len(self.blocks))

    def set_paper(self, style):
        """Turn the document itself into another style."""
        if style == self.paper:
            return
        if style is None:
            return self.change("Paper style", paper=None, blocks=paper.to_plain(self.blocks), font=self.font,
                               page={**self.page, "header": {"text": "", "align": "center"}, "skip_first": False, "first_number": 1})
        blocks, _, _, info = paper.convert(self.blocks, self.paper, style, self.sources, self.info)
        self.change("Paper style", paper=style, blocks=blocks, info=info, font=paper.FONT, page=paper.page(style, self.page))

    def converted(self, style):
        """(layout in another style, where each paragraph went, numbers and leftovers) without touching the document."""
        blocks, where, num, _ = paper.convert(self.blocks, self.paper, style, self.sources, self.info)
        look = Look({**paper.look(style), "note": NOTE}, paper.FONT, cell=paper.CELL)
        lay = DocLayout(blocks, paper.page(style, self.page), look, self.media, note_paras(num) if style == "chicago" else None, paper.surname(blocks))
        lay.blocks = blocks
        return lay, where, num

    def _put(self, blocks):
        self.blocks = blocks
        self._layout = None

    # -- output
    @property
    def layout(self):
        if self._layout is None:
            if self.paper:
                num = paper.refresh(self.blocks, self.paper, self.sources)[1] if self.paper == "chicago" else None
                look = Look({**paper.look(self.paper), "note": NOTE, **self.styles}, self.font, cell=paper.CELL)
                self._layout = DocLayout(self.blocks, self.page, look, self.media, note_paras(num) if num else None, paper.surname(self.blocks))
            else:
                self._layout = DocLayout(self.blocks, self.page, Look(self.styles, self.font), self.media)
        return self._layout

    def print_pages(self):
        lay = self.layout
        return [(lay.pw, lay.ph, lambda cr, n=n: lay.draw_page(cr, n)) for n in range(len(lay.pages))]

    def export_pdf(self):
        out = io.BytesIO()
        write_pdf(out, self.print_pages(), self.title)
        return out.getvalue()

    def word_count(self):
        if self._words[0] is not self.blocks:
            self._words = (self.blocks, sum(len(tm.get(self.blocks, p).text.replace(tm.OBJ, " ").split())
                                            for p in tm.paths(self.blocks)))
        return self._words[1]


NOTE = {"size": 10, "ls": 1.0, "sa": 3, "sb": 0, "first": 36, "left": 0, "color": paper.BLACK, "b": False, "i": False}


def note_paras(num):
    """Footnotes as paragraphs: {citation key: Para}."""
    return {k: tm.Para([(f"{n}. ", {})] + paper.segments_runs(segs), {"style": "note"}) for k, (n, segs) in num.notes.items()}


def tm_splice(old, new):
    return core.splice_diff(old, new)
