"""Dialogs for citations and their sources."""
import datetime

from gi.repository import Gtk, Pango

from . import core, paper, theme
from .widgets import ask, css, label, message, section, text_button

FIELDS = [("title", "Title", None), ("authors", "Author", None), ("container", "", ("chapter", "journal", "news", "web")),
          ("editor", "Editor", ("chapter",)), ("edition", "Edition", ("book",)), ("publisher", "Publisher", ("book", "chapter")),
          ("place", "City", ("book", "chapter")), ("year", "Year", None), ("month", "Month", ("news", "web")), ("day", "Day", ("news", "web")),
          ("volume", "Volume", ("journal",)), ("issue", "Issue", ("journal",)), ("pages", "Pages", ("chapter", "journal", "news")),
          ("doi", "DOI", ("journal",)), ("url", "Web address", ("journal", "news", "web")), ("accessed", "Date you read it", ("web",))]
BOX = {"chapter": "Book title", "journal": "Journal", "news": "Newspaper or magazine", "web": "Website name"}
HINT = {"authors": "Mary Smith; Tom Lee", "pages": "33-58", "edition": "2", "accessed": "24 December 2026", "container": "", "url": "https://"}


def edit_source(parent, source=None):
    """Form for one source. The fields follow the kind of source."""
    s = dict(source or {"type": "book", "authors": []})
    d = css(Gtk.Dialog(title="Edit source" if source else "New source", transient_for=parent, modal=True), "oe")
    d.add_button("Cancel", Gtk.ResponseType.CANCEL)
    ok = css(d.add_button("Save source", Gtk.ResponseType.OK), "suggested-action")
    ok.set_can_default(True)
    d.set_default(ok)
    area = d.get_content_area()
    area.set_property("margin", 14)
    area.set_spacing(10)
    g = Gtk.Grid(row_spacing=8, column_spacing=12)
    area.add(g)
    kind = theme.round_menu(Gtk.ComboBoxText())
    for k, n in paper.TYPES:
        kind.append(k, n)
    g.attach(label("Kind", xalign=1.0), 0, 0, 1, 1)
    g.attach(kind, 1, 0, 1, 1)
    w, caps = {}, {}
    for i, (key, cap, _) in enumerate(FIELDS):
        caps[key] = label(cap, xalign=1.0)
        if key == "month":
            e = theme.round_menu(Gtk.ComboBoxText())
            for n, m in enumerate(["None"] + paper.MONTHS):
                e.append(str(n), m)
            e.set_active_id(str(int(s.get("month") or 0)))
        else:
            e = Gtk.Entry(width_chars=38, activates_default=True, placeholder_text=HINT.get(key, ""))
            e.set_text(paper.authors_text(s) if key == "authors" else str(s.get(key) or ""))
        caps[key].set_mnemonic_widget(e)
        w[key] = e
        g.attach(caps[key], 0, i + 1, 1, 1)
        g.attach(e, 1, i + 1, 1, 1)
    org = Gtk.CheckButton(label="The author is an organization", active=bool(s.get("org")))
    g.attach(org, 1, len(FIELDS) + 1, 1, 1)

    def fit(*_):
        k = kind.get_active_id()
        for key, _, only in FIELDS:
            on = only is None or k in only
            w[key].set_visible(on)
            caps[key].set_visible(on)
        caps["container"].set_text(BOX.get(k, ""))
        d.resize(1, 1)                                     # only as tall as the fields that show
    d.show_all()
    kind.connect("changed", fit)
    kind.set_active_id(s["type"])
    fit()
    w["title"].grab_focus()
    while True:
        if d.run() != Gtk.ResponseType.OK:
            d.destroy()
            return None
        out = {"id": s.get("id") or core.new_id()[:6], "type": kind.get_active_id(), "org": org.get_active()}
        for key, _, only in FIELDS:
            if only is None or out["type"] in only:
                v = int(w[key].get_active_id() or 0) if key == "month" else w[key].get_text().strip()
                if v and v != "https://":
                    out[key] = v
        a = out.pop("authors", "")
        out["authors"] = [["", a]] if a and org.get_active() else paper.parse_authors(a)
        if out.get("title") or out["authors"]:
            break
        message(d, "Give the source a title or an author", "One of them is needed to cite it.")
    if out["type"] == "web" and not out.get("accessed") and not out.get("year"):
        t = datetime.date.today()
        out["accessed"] = paper.write_date((t.year, t.month, t.day), "mla")
    d.destroy()
    return out


def markup(segs):
    from .textlayout import markup_text
    return "".join(f"<i>{markup_text(t)}</i>" if st.get("i") else markup_text(t) for t, st in segs)


class SourcesDialog:
    """The document's sources. With insert=True it also places a citation at the caret."""

    def __init__(self, view, insert):
        self.view, self.insert = view, insert
        self.d = css(Gtk.Dialog(title="Citation" if insert else "Sources", transient_for=view.win, modal=True), "oe")
        self.d.set_default_size(620, 520)
        self.d.add_button("Cancel" if insert else "Close", Gtk.ResponseType.CLOSE)
        self.ok = None
        if insert:
            self.ok = css(self.d.add_button("Insert citation", Gtk.ResponseType.OK), "suggested-action")
            self.ok.set_can_default(True)
            self.d.set_default(self.ok)
        area = self.d.get_content_area()
        area.set_property("margin", 14)
        area.set_spacing(10)
        self.empty = label("No sources yet. Add the book, article or website you are using; it is then written correctly in every style.", wrap=True)
        area.add(self.empty)
        sw = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.list = Gtk.ListBox()
        self.list.connect("row-selected", lambda *_: self.show())
        self.list.connect("row-activated", lambda *_: self.d.response(Gtk.ResponseType.OK) if insert else self.edit())
        sw.add(self.list)
        area.pack_start(sw, True, True, 0)
        row = Gtk.Box(spacing=8)
        self.b_new = text_button("New source\u2026", self.new)
        self.b_edit, self.b_del = text_button("Edit\u2026", self.edit), text_button("Remove", self.remove)
        for b in (self.b_new, self.b_edit, self.b_del):
            row.add(b)
        area.add(row)
        self.loc = self.named = self.sample = None
        if insert:
            g = Gtk.Box(spacing=10)
            g.add(label("Page"))
            self.loc = Gtk.Entry(width_chars=12, activates_default=True, placeholder_text="23 or 23-25")
            self.loc.connect("changed", lambda *_: self.show())
            g.add(self.loc)
            self.named = Gtk.CheckButton(label="My sentence already names the author")
            self.named.connect("toggled", lambda *_: self.show())
            g.add(self.named)
            area.add(g)
        area.add(section("How it will look"))
        self.sample = label("", wrap=True)
        self.sample.set_lines(4)
        self.sample.set_ellipsize(Pango.EllipsizeMode.END)
        self.sample.set_max_width_chars(70)
        area.add(self.sample)
        self.fill()
        self.d.show_all()
        self.empty.set_visible(not self.view.session.sources)

    @property
    def style(self):
        return self.view.session.paper or "mla"

    @property
    def current(self):
        r = self.list.get_selected_row()
        return r.source if r else None

    def fill(self, select=None):
        for c in self.list.get_children():
            c.destroy()
        used = paper.cited(self.view.session.blocks)
        for s in sorted(self.view.session.sources, key=paper.sort_key):
            r = Gtk.ListBoxRow()
            v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=6)
            t = label("", wrap=True)
            t.set_markup(markup(paper.entry(s, self.style)))
            t.set_max_width_chars(66)
            v.add(t)
            lack = paper.missing(s, self.style)
            note = "; ".join(x for x in ("Cited in this document" if s["id"] in used else "Not cited yet", "missing: " + ", ".join(lack) if lack else "") if x)
            v.add(label(note, "dim"))
            r.add(v)
            r.source = s
            self.list.add(r)
            r.show_all()
            if select == s["id"]:
                self.list.select_row(r)
        if not self.list.get_selected_row() and self.list.get_children():
            self.list.select_row(self.list.get_children()[0])
        self.empty.set_visible(not self.view.session.sources)
        self.show()

    def show(self):
        s = self.current
        for b in (self.b_edit, self.b_del) + ((self.ok,) if self.ok else ()):
            b.set_sensitive(s is not None)
        if self.sample is None:
            return
        if s is None:
            return self.sample.set_text("")
        c = {"loc": self.loc.get_text(), "named": self.named.get_active()} if self.insert else {"loc": ""}
        lines = []
        for k in ("mla", "apa", "chicago"):
            t = markup(paper.note(s, c, False)) if k == "chicago" else markup(paper.cite_segments(s, c, k))
            lines.append(f"<b>{paper.NAMES[k]}</b>  {t}" + ("  <small>(footnote)</small>" if k == "chicago" else ""))
        self.sample.set_markup("\n".join(lines))

    def store(self, sources, label_):
        self.view.session.change(label_, sources=tuple(sources))
        self.view.text.fix()
        self.view.refresh()

    def new(self):
        s = edit_source(self.d)
        if s:
            self.store(self.view.session.sources + (s,), "New source")
            self.fill(s["id"])

    def edit(self):
        old = self.current
        s = old and edit_source(self.d, old)
        if s:
            self.store([s if x["id"] == old["id"] else x for x in self.view.session.sources], "Edit source")
            self.fill(s["id"])

    def remove(self):
        s = self.current
        if not s:
            return
        n = sum(1 for k in paper.cited(self.view.session.blocks) if k == s["id"])
        if n and ask(self.d, "Remove this source?", "It is cited in the document. The citations stay as ordinary text and no longer follow the style.",
                     ["Cancel", "Remove"], 0) != 1:
            return
        self.store([x for x in self.view.session.sources if x["id"] != s["id"]], "Remove source")
        self.fill()

    def run(self):
        """The chosen citation as {"s", "loc", "named"}, or None."""
        if self.insert and not self.view.session.sources:
            self.new()
        r = self.d.run()
        s = self.current
        out = None
        if r == Gtk.ResponseType.OK and self.insert and s:
            out = {"s": s["id"], "loc": self.loc.get_text().strip()}
            if self.named.get_active():
                out["named"] = True
        self.d.destroy()
        return out
