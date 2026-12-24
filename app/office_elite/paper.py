"""Academic papers: MLA 9, APA 7 and Chicago (notes and bibliography), and live conversion between them.

A paper is ordinary paragraphs with named parts (author, course, title ...) plus citations that point at a list of
sources. Converting re-orders the parts, applies the other style's look, writes every citation again and builds the
other style's list of sources. Nothing in this module imports GTK."""
import datetime
import re
import zlib

from . import textmodel as tm

NAMES = {"mla": "MLA", "apa": "APA", "chicago": "Chicago"}
LONG = {"mla": "MLA 9", "apa": "APA 7", "chicago": "Chicago"}
FONT = "Times New Roman"
FRONT = ("author", "school", "instructor", "course", "date", "title")
GENERATED = ("title2", "refhead", "ref")
ORDER = {"mla": ("author", "instructor", "course", "date", "title"),
         "apa": ("title", "author", "school", "course", "instructor", "date"),
         "chicago": ("title", "author", "course", "instructor", "date")}
HINTS = {"author": "Your name", "school": "School name", "instructor": "Professor\u2019s name", "course": "Course", "date": "Date",
         "title": "Title of your paper"}
REFHEAD = {"mla": "Works Cited", "apa": "References", "chicago": "Bibliography"}
TYPES = [("book", "Book"), ("chapter", "Chapter in a book"), ("journal", "Journal article"), ("news", "Newspaper or magazine"),
         ("web", "Website")]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
SHORT = ["Jan.", "Feb.", "Mar.", "Apr.", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]
BLACK = "#000000"


def others(style):
    return [k for k in ("mla", "apa", "chicago") if k != style]


# ---------------------------------------------------------------- look and page

def look(style):
    """Paragraph styles of a paper, laid over the program's own."""
    plain = {"size": 12, "b": False, "i": False, "color": BLACK, "ls": 2.0, "sb": 0, "sa": 0, "left": 0, "first": 0, "keep": False}
    mid = {**plain, "align": "center"}
    out = {"body": {**plain, "first": 36}, "subtitle": mid, "quote": {**plain, "left": 36}, "code": {"size": 10, "ls": 1.0, "first": 0},
           "title": mid, "title2": {**mid, "pb": True, "b": True}, "refhead": {**mid, "pb": True, "keep": True},
           "ref": {**plain, "left": 36, "first": -36}}
    for k in ("author", "school", "instructor", "course", "date"):
        out[k] = plain if style == "mla" else mid
    if style == "mla":
        out.update(h1={**plain, "b": True, "keep": True}, h2={**plain, "i": True, "keep": True}, h3={**mid, "b": True, "keep": True})
    elif style == "apa":
        out["title"] = {**mid, "b": True, "drop": 83, "sa": 27}
        out["refhead"] = {**out["refhead"], "b": True}
        out.update(h1={**mid, "b": True, "keep": True}, h2={**plain, "b": True, "keep": True}, h3={**plain, "b": True, "i": True, "keep": True})
    else:
        out["title"] = {**mid, "drop": 168}
        out["author"] = {**mid, "sb": 150}
        out["quote"] = {**plain, "left": 36, "ls": 1.0, "sa": 14}
        out["ref"] = {**plain, "left": 36, "first": -36, "ls": 1.0, "sa": 14}
        out.update(h1={**mid, "b": True, "keep": True}, h2={**mid, "keep": True}, h3={**plain, "b": True, "keep": True})
    return out


CELL = {"first": 0, "ls": 1.0, "sa": 0}                    # text inside tables


def page(style, base):
    """Page setup for a style, on the paper size already in use."""
    p = {**base, "margins": [72, 72, 72, 72], "footer": {"text": "", "align": "center"}, "skip_first": style == "chicago",
         "first_number": 0 if style == "chicago" else 1}
    p["header"] = {"text": "{surname} {page}" if style == "mla" else "{page}", "align": "right", "size": 12, "y": 36}
    return p


# ---------------------------------------------------------------- small text helpers

def surname(blocks):
    """Last name for the running head, from the author line."""
    for b in blocks[:12]:
        if isinstance(b, tm.Para) and b.attrs.get("style") == "author":
            w = [x for x in b.text.replace(",", " ").split() if x.lower().rstrip(".") not in ("jr", "sr", "ii", "iii", "iv")]
            if "," in b.text and w:
                return w[0]
            return w[-1] if w else ""
    return ""


def parse_date(text):
    """(year, month, day) from the ways a date is usually written, or None."""
    t = text.strip().rstrip(".")
    names = {m.lower()[:3]: i + 1 for i, m in enumerate(MONTHS)}
    for rx, order in ((r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\.?,?\s+(\d{4})$", "dmy"),
                      (r"([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})$", "mdy"), (r"(\d{4})-(\d{1,2})-(\d{1,2})$", "ymd")):
        m = re.match(rx, t)
        if m:
            v = dict(zip(order, m.groups()))
            mon = names.get(v["m"].lower()[:3]) if not v["m"].isdigit() else int(v["m"])
            try:
                d = datetime.date(int(v["y"]), mon or 0, int(v["d"]))
                return d.year, d.month, d.day
            except ValueError:
                return None
    return None


def write_date(ymd, style):
    y, m, d = ymd
    return f"{d} {MONTHS[m - 1]} {y}" if style == "mla" else f"{MONTHS[m - 1]} {d}, {y}"


def today(style):
    t = datetime.date.today()
    return write_date((t.year, t.month, t.day), style)


def _end(segs, mark="."):
    """Close a sentence without doubling its mark."""
    t = "".join(s for s, _ in segs)
    if t and t.rstrip("\u201d\u2019")[-1:] not in (".", "?", "!"):
        if t.endswith("\u201d") and mark in ".,":            # American style: inside the quotation marks
            segs[-1] = (segs[-1][0][:-1] + mark + "\u201d", segs[-1][1])
        else:
            segs.append((mark, {}))
    return segs


def _join(*parts):
    """Sentences with a space between them. A part is text or a list of (text, style)."""
    out = []
    for p in parts:
        p = [(p, {})] if isinstance(p, str) else p
        if p and any(t for t, _ in p):
            if out:
                out.append((" ", {}))
            out += p
    return out


ITALIC = {"i": True}


# ---------------------------------------------------------------- names

def parse_authors(text):
    """'Mary Smith; Lee, Tom' as [[first, last], ...]"""
    out = []
    for part in re.split(r"\s*;\s*|\s+and\s+|\s*&\s*", text.strip()):
        part = part.strip().strip(",")
        if not part:
            continue
        if "," in part:
            last, _, first = part.partition(",")
            out.append([first.strip(), last.strip()])
        else:
            w = part.split()
            k = len(w) - 1
            while k > 1 and w[k - 1].lower() in ("van", "von", "de", "der", "den", "di", "da", "la", "le", "bin", "al"):
                k -= 1
            out.append([" ".join(w[:k]), " ".join(w[k:])])
    return out


def authors_text(s):
    return s["authors"][0][1] if s.get("org") and s.get("authors") else "; ".join(" ".join(x for x in a if x) for a in s.get("authors", []))


def _initials(first):
    return " ".join("-".join(p[0].upper() + "." for p in w.split("-") if p) for w in first.replace(".", " ").split())


def _names(s, style):
    """Author list for the list of sources."""
    a = s.get("authors") or []
    if not a:
        return ""
    if s.get("org"):
        return a[0][1]
    full = lambda x: " ".join(p for p in x if p)
    flip = lambda x: f"{x[1]}, {x[0]}" if x[0] else x[1]
    if style == "apa":
        ini = lambda x: f"{x[1]}, {_initials(x[0])}" if x[0] else x[1]
        n = [ini(x) for x in a]
        if len(n) > 20:
            return ", ".join(n[:19]) + ", . . . " + n[-1]
        return n[0] if len(n) == 1 else ", ".join(n[:-1]) + ", & " + n[-1]
    if style == "mla":
        return flip(a[0]) if len(a) == 1 else f"{flip(a[0])}, and {full(a[1])}" if len(a) == 2 else flip(a[0]) + ", et al."
    n = [flip(a[0])] + [full(x) for x in a[1:]]
    if len(n) > 6:
        n = n[:3] + ["et al."]
        return ", ".join(n)
    return n[0] if len(n) == 1 else ", ".join(n[:-1]) + ", and " + n[-1]


def _note_names(s, short=False):
    a = s.get("authors") or []
    if not a:
        return ""
    if s.get("org"):
        return a[0][1]
    n = [x[1] if short else " ".join(p for p in x if p) for x in a]
    if len(n) > 2:
        return n[0] + " et al."
    return " and ".join(n)


def short_title(s):
    t = re.split(r"[:?!.]\s", s.get("title", ""))[0]
    w = t.split()
    if w and w[0].lower() in ("a", "an", "the") and len(w) > 1:
        w = w[1:]
    return " ".join(w[:4]) if len(w) > 5 else " ".join(w)


def sort_key(s):
    a = s.get("authors") or []
    k = " ".join([a[0][1], a[0][0]] + [x[1] for x in a[1:]]) if a else re.sub(r"^(a|an|the)\s+", "", s.get("title", ""), flags=re.I)
    return (k.lower(), str(s.get("year", "")), s.get("title", "").lower())


# ---------------------------------------------------------------- one entry in the list of sources

def _is_whole(s):
    """Books and whole works take italics; parts of something take quotation marks."""
    return s["type"] == "book"


def _quoted(t):
    return "\u201c" + t.replace("\u201c", "\u2018").replace("\u201d", "\u2019") + "\u201d"


def _ordinal(e):
    e = str(e).strip()
    if e.isdigit():
        n = int(e)
        return f"{n}{'th' if 10 < n % 100 < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
    return re.sub(r"\s*(edition|ed\.?)$", "", e, flags=re.I)


def _when(s, style):
    y, m, d = str(s.get("year") or "").strip(), int(s.get("month") or 0), int(s.get("day") or 0)
    if style == "mla":
        return " ".join(x for x in (str(d) if d and m else "", SHORT[m - 1] if m else "", y) if x)
    if style == "apa":
        return (y or "n.d.") + (f", {MONTHS[m - 1]}" + (f" {d}" if d else "") if m and y else "")
    return (f"{MONTHS[m - 1]} " + (f"{d}, " if d else "") if m else "") + y


def _link(s, style):
    if s.get("doi"):
        d = re.sub(r"^(https?://)?(dx\.)?doi\.org/|^doi:\s*", "", s["doi"].strip(), flags=re.I)
        return "https://doi.org/" + d
    u = (s.get("url") or "").strip()
    return re.sub(r"^https?://(www\.)?", "", u) if style == "mla" else u


def _accessed(s, style):
    d = parse_date(s.get("accessed") or "")
    if not d:
        return ""
    return f"Accessed {d[2]} {SHORT[d[1] - 1]} {d[0]}." if style == "mla" else f"Accessed {MONTHS[d[1] - 1]} {d[2]}, {d[0]}."


def _pages(s):
    return re.sub(r"\s*[-\u2013\u2014]+\s*", "\u2013", str(s.get("pages") or "").strip())


def entry(s, style):
    """[(text, style)] for the list of sources."""
    kind, title = s["type"], s.get("title", "").strip() or "Untitled"
    who, when, link, pages = _names(s, style), _when(s, style), _link(s, style), _pages(s)
    box, pub = (s.get("container") or "").strip(), (s.get("publisher") or "").strip()
    vol, no, ed = (str(s.get(k) or "").strip() for k in ("volume", "issue", "edition"))
    editor = (s.get("editor") or "").strip()
    head = _end([(who, {})]) if who else []
    if style == "apa":                                     # APA writes both page numbers out: 410-432, not 410-32
        pages = re.sub(r"(\d+)\u2013(\d+)", lambda m: m[1] + "\u2013" + (m[1][:len(m[1]) - len(m[2])] + m[2]), pages)
    if style == "mla":
        t = _end([(title, ITALIC)]) if _is_whole(s) else _end([(_quoted(title), {})])
        tail = [(box, ITALIC)] if box and kind != "book" else []
        bits = []
        if kind == "chapter" and editor:
            bits.append("edited by " + editor)
        if ed:
            bits.append(_ordinal(ed) + " ed.")
        if vol:
            bits.append("vol. " + vol)
        if no:
            bits.append("no. " + no)
        if pub and pub != box and pub != who:
            bits.append(pub)
        if when:
            bits.append(when)
        if pages and kind != "book":
            bits.append(("pp. " if re.search(r"[\u2013,]", pages) else "p. ") + pages)
        if link:
            bits.append(link)
        for b in bits:
            tail.append(((", " if tail else "") + b, {}))
        return _join(head, t, _end(tail) if tail else [], _accessed(s, style) if kind == "web" else "")
    if style == "apa":
        date = [(f"({when}).", {})]
        extra = f" ({_ordinal(ed)} ed.)" if ed else ""
        if kind in ("book", "web"):
            t = [(title, ITALIC)] + ([(extra, {})] if extra else [])
        else:
            t = [(title, {})]
        first = _join(head, date, _end(t)) if who else _join(_end(t), date)
        rest = []
        if kind == "chapter":
            e = parse_authors(editor)
            names = " & ".join(f"{_initials(x[0])} {x[1]}".strip() for x in e)
            rest = [("In " + (names + f" ({'Eds.' if len(e) > 1 else 'Ed.'}), " if names else ""), {}), (box, ITALIC), (f" (pp. {pages})" if pages else "", {})]
            return _join(first, _end([x for x in rest if x[0]]), _end([(pub, {})]) if pub else "", link)
        if kind == "journal":
            rest = [(box, ITALIC)] if box else []
            if vol:
                rest += [(", ", {}), (vol, ITALIC)]
            if no:
                rest.append((f"({no})", {}))
            if pages:
                rest.append((", " + pages, {}))
        elif kind == "news":
            rest = [(box, ITALIC)] if box else []
            if pages:
                rest.append((", " + pages, {}))
        elif kind == "web":
            rest = [(box, {})] if box and box != who else []
        else:
            rest = [(pub, {})] if pub and pub != who else []
        return _join(first, _end(rest) if rest else [], link)
    # Chicago bibliography
    place = (s.get("place") or "").strip()
    imprint = (f"{place}: " if place and pub else "") + pub
    if kind == "book":
        body = [_end([(title, ITALIC)]), (_ordinal(ed) + " ed.") if ed else "", _end([(", ".join(x for x in (imprint, when) if x), {})])
                if imprint or when else ""]
        return _join(head, *body, _end([(link, {})]) if link else "")
    t = _end([(_quoted(title), {})])
    if kind == "chapter":
        inside = [("In ", {}), (box, ITALIC)] + ([(", edited by " + editor, {})] if editor else []) + ([(", " + pages, {})] if pages else [])
        return _join(head, t, _end(inside), _end([(", ".join(x for x in (imprint, when) if x), {})]) if imprint or when else "")
    if kind == "journal":
        j = [(box, ITALIC)] + ([(" " + vol, {})] if vol else []) + ([(", no. " + no, {})] if no else []) + ([(f" ({when})", {})] if when else []) + (
            [(": " + pages, {})] if pages else [])
        return _join(head, t, _end(j), _end([(link, {})]) if link else "")
    if kind == "news":
        return _join(head, t, _end([(box, ITALIC)] + ([(", " + when, {})] if when else [])), _end([(link, {})]) if link else "")
    return _join(head, t, _end([(box, {})]) if box and box != who else "", _end([(when, {})]) if when else _accessed(s, style),
                 _end([(link, {})]) if link else "")


def missing(s, style):
    """Facts this style wants and the source does not have yet."""
    out = []
    if not s.get("authors"):
        out.append("author")
    if not str(s.get("year") or "").strip():
        out.append("year")
    if s["type"] in ("book", "chapter") and not s.get("publisher"):
        out.append("publisher")
    if s["type"] in ("chapter", "journal", "news") and not s.get("container"):
        out.append({"chapter": "book title", "journal": "journal", "news": "newspaper"}[s["type"]])
    if s["type"] in ("web",) and not s.get("url"):
        out.append("web address")
    return out


# ---------------------------------------------------------------- citations in the text

def _loc(loc):
    return re.sub(r"\s*[-\u2013\u2014]+\s*", "\u2013", re.sub(r"^\s*pp?\.\s*", "", str(loc or "")).strip())


def cite_segments(s, cite, style, number=0):
    """What stands in the text for a citation: a parenthesis, or a note number for Chicago."""
    if style == "chicago":
        return [(str(number), {"va": "super"})]
    loc = _loc(cite.get("loc"))
    a = s.get("authors") or []
    named = bool(cite.get("named"))                        # the sentence already names the author
    if s.get("org") and a:
        who = [(a[0][1], {})]
    elif a:
        amp = " & " if style == "apa" else " and "
        who = [(a[0][1] + (" et al." if len(a) > 2 else amp + a[1][1] if len(a) == 2 else ""), {})]
    elif _is_whole(s) or style == "apa" and s["type"] == "web":
        who = [(short_title(s), ITALIC)]
    else:
        who = [(_quoted(short_title(s)), {})]
    if style == "mla":
        if named and loc:
            return [(f"({loc})", {})]
        return [("(", {})] + who + [((" " + loc if loc else "") + ")", {})]
    y = str(s.get("year") or "").strip() or "n.d."
    page_ = ""
    if loc:
        page_ = ", " + (("pp. " if re.search(r"[\u2013,]", loc) else "p. ") if loc[:1].isdigit() else "") + loc
    if named:
        return [(f"({y}{page_})", {})]
    if who[0][0].endswith("\u201d"):                       # the comma goes inside the quotation marks
        return [("(" + who[0][0][:-1] + ",\u201d " + y + page_ + ")", {})]
    return [("(", {})] + who + [(f", {y}{page_})", {})]


def note(s, cite, again):
    """Text of a Chicago footnote. A source that was cited before gets the short form."""
    loc = _loc(cite.get("loc"))
    whole = s["type"] == "book"
    if again:
        t = short_title(s)
        out = [(_note_names(s, True) + ", ", {})] if s.get("authors") else []
        out += [(t, ITALIC)] if whole else [("\u201c" + t + (",\u201d" if loc else ".\u201d"), {})]
        if loc:
            out.append(((", " if whole else " ") + loc, {}))
        return _end(out)
    title, box, pub = s.get("title", "").strip() or "Untitled", (s.get("container") or "").strip(), (s.get("publisher") or "").strip()
    when, place, link = _when(s, "chicago"), (s.get("place") or "").strip(), _link(s, "chicago")
    imprint = ", ".join(x for x in ((f"{place}: " if place and pub else "") + pub, when) if x)
    ed, editor = str(s.get("edition") or "").strip(), (s.get("editor") or "").strip()
    out = [(_note_names(s) + ", ", {})] if s.get("authors") else []
    if whole:
        out.append((title, ITALIC))
        if ed:
            out.append((f", {_ordinal(ed)} ed.", {}))
        if imprint:
            out.append((f" ({imprint})", {}))
        if loc:
            out.append((", " + loc, {}))
        return _end(out)
    out.append((_quoted(title)[:-1] + ",\u201d ", {}))
    if s["type"] == "chapter":
        out += [("in ", {}), (box, ITALIC), (f", ed. {editor}" if editor else "", {}), (f" ({imprint})" if imprint else "", {})]
    elif s["type"] == "journal":
        vol, no = str(s.get("volume") or "").strip(), str(s.get("issue") or "").strip()
        out += [(box, ITALIC), ((" " + vol if vol else "") + (", no. " + no if no else "") + (f" ({when})" if when else ""), {})]
        if loc:
            out.append((": " + loc, {}))
            loc = ""
    elif s["type"] == "news":
        out += [(box, ITALIC), (", " + when if when else "", {})]
    else:
        acc = _accessed(s, "chicago")
        if s.get("authors") and box == _note_names(s):
            box = ""
        out += [(box, {}), ((", " if box else "") + when if when else ((", " if box else "") + acc[0].lower() + acc[1:-1] if acc else ""), {})]
    if loc:
        out.append((", " + loc, {}))
    if link:
        out.append((", " + link, {}))
    return _end([x for x in out if x[0]])


def segments_runs(segs, base=None):
    return [(t, {**(base or {}), **st}) for t, st in segs if t]


# ---------------------------------------------------------------- finding and rewriting citations

def groups(para):
    """[(start, end, cite)] of the citations in a paragraph, in reading order."""
    out, pos = [], 0
    for t, st in para.runs:
        c = st.get("cite")
        if c:
            if out and out[-1][1] == pos and out[-1][2]["n"] == c["n"]:
                out[-1] = (out[-1][0], pos + len(t), c)
            else:
                out.append((pos, pos + len(t), c))
        pos += len(t)
    return out


def has_cites(para):
    return any("cite" in st for _, st in para.runs)


def _find(sources, sid):
    return next((s for s in sources if s["id"] == sid), None)


class Numbers:
    """Running note numbers and which sources were already cited."""

    def __init__(self, sources):
        self.sources, self.n, self.seen, self.keys, self.notes, self.used, self.loose = sources, 0, set(), set(), {}, [], []

    def next(self, cite):
        s = _find(self.sources, cite["s"])
        if s is None:
            return None, 0
        self.n += 1
        if cite["s"] not in self.used:
            self.used.append(cite["s"])
        self.notes[cite["n"]] = (self.n, note(s, cite, cite["s"] in self.seen))
        self.seen.add(cite["s"])
        return s, self.n


def rewrite(para, style, num, repair=True):
    """Give every citation its right text and number. Half-deleted citations go away, copies become their own."""
    if not has_cites(para):
        return para
    out, done, same = [], 0, True
    for a, b, c in groups(para):
        out += para.slice(done, a)
        done = b
        now = para.text[a:b]
        old = num.old.get(c["n"]) if hasattr(num, "old") else None
        if repair and old is not None and now != old:      # the person deleted or typed inside it
            same = False
            continue
        if c["n"] in num.keys:
            c = {**c, "n": new_key(num.keys)}
        num.keys.add(c["n"])
        s, k = num.next(c)
        if s is None:                                      # its source was removed: keep the words, drop the link
            out.append((now, {}))
            same = False
            continue
        runs = segments_runs(cite_segments(s, c, style, k), {"cite": c})
        out += runs
        if runs != para.slice(a, b):
            same = False
    if same:
        return para
    out += para.slice(done, len(para))
    return tm.Para(out, para.attrs)


def new_key(taken=()):
    k = len(taken) + 1
    while f"c{k}" in taken:
        k += 1
    return f"c{k}"


def all_keys(blocks):
    return {st["cite"]["n"] for p in tm.paths(blocks) for _, st in tm.get(blocks, p).runs if "cite" in st}


def cited(blocks):
    out = []
    for p in tm.paths(blocks):
        for _, _, c in groups(tm.get(blocks, p)):
            if c["s"] not in out:
                out.append(c["s"])
    return out


CLOSE = "\u201d\u2019\"'"


def _move_marks(para, src, dst):
    """MLA and APA cite before the full stop, Chicago puts its number after it."""
    if (src == "chicago") == (dst == "chicago") or not has_cites(para):
        return para
    runs, i = [list(r) for r in para.runs], 0
    while i < len(runs):
        if "cite" not in runs[i][1]:
            i += 1
            continue
        j = i
        while j + 1 < len(runs) and runs[j + 1][1].get("cite", {}).get("n") == runs[i][1]["cite"]["n"]:
            j += 1
        before = runs[i - 1] if i and "cite" not in runs[i - 1][1] else None
        after = runs[j + 1] if j + 1 < len(runs) and "cite" not in runs[j + 1][1] else None
        if dst == "chicago":
            if before:
                before[0] = before[0].rstrip(" \u00a0")
            m = re.match(r"[.,;:?!]", after[0]) if after else None
            if m and before:
                after[0] = after[0][1:]
                t = before[0]
                if m[0] in ".," and t[-1:] in CLOSE and t:
                    before[0] = t[:-1] + m[0] + t[-1]
                else:
                    before[0] = t + m[0]
        elif before:
            m = re.search(r"([.,;:])([\u201d\u2019\"']?)$", before[0])
            if m:
                before[0] = before[0][:m.start()] + m[2]
            if before[0] and not before[0].endswith(" "):
                before[0] += " "
            if m:
                if after:
                    after[0] = m[1] + after[0]
                else:
                    runs.insert(j + 1, [m[1], {k: v for k, v in before[1].items() if k != "cite"}])
        i = j + 1
    return tm.Para([(t, s) for t, s in runs if t], para.attrs)


TYPED = {"mla": re.compile(r"\((?P<who>[A-Z][\w\u2019'-]+)(?: (?:and|&) [A-Z][\w\u2019'-]+| et al\.)?,? (?P<loc>\d[\d\u2013, -]*)\)"),
         "apa": re.compile(r"\((?P<who>[A-Z][\w\u2019'-]+)(?:,? (?:and|&) [A-Z][\w\u2019'-]+| et al\.)?, (?P<y>\d{4}[a-z]?|n\.d\.)(?:, pp?\. (?P<loc>[\d\u2013, -]+))?\)")}


def link_typed(para, style, num, taken):
    """Citations typed by hand become real ones when exactly one source fits; the rest are counted."""
    rx = TYPED.get(style)
    if not rx or "(" not in para.text or para.attrs.get("style") in FRONT + GENERATED:
        return para
    out, pos, changed = [], 0, False
    for t, st in para.runs:
        if "cite" in st or "img" in st:
            out.append((t, st))
            continue
        last = 0
        for m in rx.finditer(t):
            fit = [s for s in num.sources if s.get("authors") and s["authors"][0][1].lower() == m["who"].lower()
                   and (style != "apa" or m["y"] in (str(s.get("year")), "n.d."))]
            if len(fit) != 1:
                num.loose.append(m[0])
                continue
            k = new_key(taken)
            taken.add(k)
            out += [(t[last:m.start()], st), (m[0], {"cite": {"n": k, "s": fit[0]["id"], "loc": (m["loc"] or "").strip()}})]
            last, changed = m.end(), True
        out.append((t[last:], st))
        pos += len(t)
    return tm.Para(out, para.attrs) if changed else para


# ---------------------------------------------------------------- the list of sources

def _mark(segs):
    return zlib.crc32("".join(t + ("/" if st.get("i") else "") for t, st in segs).encode()) & 0xffffff


def ref_paras(sids, sources, style):
    """The heading and one paragraph per cited source, in the style's order."""
    used = sorted((s for s in sources if s["id"] in sids), key=sort_key)
    if not used:
        return []
    out = [tm.Para([(REFHEAD[style], {})], {"style": "refhead", "gen": 1})]
    for s in used:
        e = entry(s, style)
        out.append(tm.Para(segments_runs(e), {"style": "ref", "sid": s["id"], "gen": _mark(e)}))
    return out


def _is_gen(b):
    return isinstance(b, tm.Para) and b.attrs.get("gen") and b.attrs.get("style") in ("refhead", "ref")


def refresh(blocks, style, sources, before=None):
    """Keep citations, their numbers, the repeated title and the list of sources right after an edit."""
    num = Numbers(sources)
    num.old = {}
    if before is not None:
        for p in tm.paths(before):
            q = tm.get(before, p)
            for a, b, c in groups(q):
                num.old.setdefault(c["n"], q.text[a:b])
    ch = {}
    for p in tm.paths(blocks):
        q = tm.get(blocks, p)
        n = rewrite(q, style, num)
        if n is not q:
            ch[p] = n
    if ch:
        blocks = tm.map_paras(blocks, ch)
    if style == "apa":
        blocks = _same_title(blocks, before)
    want = ref_paras(num.used, sources, style)
    have = [b for b in blocks if _is_gen(b)]
    if [(b.attrs.get("sid"), b.attrs["gen"]) for b in have] != [(b.attrs.get("sid"), b.attrs["gen"]) for b in want]:
        blocks = tuple(b for b in blocks if not _is_gen(b))
        if want and (not blocks or isinstance(blocks[-1], tm.Table)):
            blocks += (tm.Para(),)
        blocks = blocks + tuple(want)
    return blocks, num


def _same_title(blocks, before):
    """APA repeats the title above the text. Whichever copy was edited last wins."""
    at = {b.attrs.get("style"): i for i, b in enumerate(blocks[:16]) if isinstance(b, tm.Para) and b.attrs.get("style") in ("title", "title2")}
    if len(at) < 2:
        return blocks
    t, u = blocks[at["title"]], blocks[at["title2"]]
    if t.runs == u.runs:
        return blocks
    old = next((b for b in (before or ())[:16] if isinstance(b, tm.Para) and b.attrs.get("style") == "title"), None)
    lst = list(blocks)
    if old is not None and old.runs == t.runs:
        lst[at["title"]] = tm.Para(u.runs, t.attrs)
    else:
        lst[at["title2"]] = tm.Para(t.runs, u.attrs)
    return tuple(lst)


# ---------------------------------------------------------------- new papers and conversion

def new_blocks(style, author=""):
    """Empty named parts and one line to write in."""
    out = []
    for k in ORDER[style]:
        text = {"author": author, "date": today(style)}.get(k, "")
        out.append(tm.Para([(text, {})], {"style": k}))
    if style == "apa":
        out.append(tm.Para((), {"style": "title2"}))
    out.append(tm.Para((), {"pb": True, "apb": True} if style == "chicago" else {}))
    return tuple(out)


HEADS = {"works cited", "references", "bibliography", "reference list", "work cited"}


def convert(blocks, src, dst, sources, info=None):
    """The same paper in another style. Returns (blocks, where each old paragraph went, numbers and leftovers, facts kept aside)."""
    info = dict(info or {})
    front, body, taken = {}, [], all_keys(blocks)
    i = 0
    while i < len(blocks) and isinstance(blocks[i], tm.Para) and blocks[i].attrs.get("style") in FRONT + ("title2",):
        front.setdefault(blocks[i].attrs["style"], (i, blocks[i]))
        i += 1
    for j in range(i, len(blocks)):
        b = blocks[j]
        if _is_gen(b) or isinstance(b, tm.Para) and b.attrs.get("style") == "title2":
            continue
        if isinstance(b, tm.Para) and b.attrs.get("apb"):
            b = b.with_attrs({"apb": None, "pb": None})
        body.append((j, b))
    front.pop("title2", None)
    keep = {k: v[1].text for k, v in front.items() if k not in ORDER[dst] and v[1].text}
    info.update(keep)
    out, where = [], {}
    for k in ORDER[dst]:
        at, p = front.get(k, (None, None))
        if p is None:
            if src and k not in ORDER[src]:
                p = tm.Para([(info.get(k, ""), {})], {"style": k})
            elif src is None:
                p = tm.Para([(info.get(k, "") or (today(dst) if k == "date" else ""), {})], {"style": k})
            else:
                continue                                   # the person took this line out
        elif k == "date":
            d = parse_date(p.text)
            if d and write_date(d, dst) != p.text:
                p = tm.Para([(write_date(d, dst), {})], p.attrs)
        if at is not None:
            where[at] = len(out)
        out.append(p)
        info.pop(k, None)
    if dst == "apa":
        t = next((p for p in out if p.attrs["style"] == "title"), tm.Para())
        out.append(tm.Para(t.runs, {"style": "title2"}))
    num = Numbers(sources)
    listing = False
    for n, (j, b) in enumerate(body):
        if isinstance(b, tm.Table):
            ch = {}
            for r, row in enumerate(b.rows):
                for c, cell in enumerate(row):
                    paras = [rewrite(_move_marks(link_typed(p, src, num, taken), src, dst), dst, num, False) for p in cell.paras]
                    if any(x is not y for x, y in zip(paras, cell.paras)):
                        ch[(r, c)] = tm.Cell(paras, cell.attrs)
            for (r, c), cell in ch.items():
                b = b.with_cell(r, c, cell)
        else:
            if b.text.strip().lower().rstrip(":") in HEADS and len(b.text) < 30:
                b = tm.Para([(REFHEAD[dst], {})], {"style": "refhead"})   # a list typed by hand keeps its wording
                listing = True
            elif listing and len(b) and b.attrs.get("style", "body") in ("body", "ref"):
                b = b.with_attrs({"style": "ref"})
            b = rewrite(_move_marks(link_typed(b, src, num, taken), src, dst), dst, num, False)
            if n == 0 and dst == "chicago" and out:
                b = b.with_attrs({"pb": True, "apb": True})
        where[j] = len(out)
        out.append(b)
    if not body:
        out.append(tm.Para((), {"pb": True, "apb": True} if dst == "chicago" else {}))
    refs = ref_paras(num.used, sources, dst)
    if refs:
        gen = [j for j, b in enumerate(blocks) if _is_gen(b)]
        if gen:
            by = {r.attrs.get("sid"): len(out) + k for k, r in enumerate(refs)}
            for j in gen:
                where[j] = by.get(blocks[j].attrs.get("sid"), len(out))
        out += refs
    return tm.normalise(tuple(out)), where, num, info


def to_plain(blocks):
    """Leave paper formatting: the parts stay as ordinary paragraphs, citations keep their present wording."""
    out = []
    for b in blocks:
        if isinstance(b, tm.Para):
            st = b.attrs.get("style")
            if st == "title2":
                continue
            a = {k: v for k, v in b.attrs.items() if k not in ("apb", "gen", "sid") and not (k == "pb" and b.attrs.get("apb"))}
            if st in FRONT and st != "title":
                a.pop("style")
            elif st == "refhead":
                a["style"] = "h1"
            elif st == "ref":
                a.pop("style")
                a.update(left=36, first=-36)
            b = tm.Para([(t, {k: v for k, v in s.items() if k != "cite"}) for t, s in b.runs], a)
        out.append(b)
    return tm.normalise(tuple(out))
