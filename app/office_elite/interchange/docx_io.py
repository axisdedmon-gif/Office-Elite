"""Word documents: read into the native model and write from it."""
from .. import core, paper
from .. import textmodel as tm
from ..document import DocumentSession
from ..textlayout import SAME_METRICS, Look, families, table_fill
from .ooxml import A, EMU, HEAD, R, REL, W, WP, Package, Writer, esc, hexcolor, theme_colors

STYLE_IDS = {"title": "Title", "subtitle": "Subtitle", "h1": "Heading1", "h2": "Heading2", "h3": "Heading3", "quote": "Quote",
             "code": "OfficeEliteCode"}
STYLE_NAMES = {"title": "title", "subtitle": "subtitle", "heading 1": "h1", "heading 2": "h2", "heading 3": "h3", "quote": "quote",
               "intense quote": "quote", "html preformatted": "code", "office elite code": "code", "heading 4": "h3", "heading 5": "h3",
               "heading 6": "h3"}
PAPER_IDS = {"author": ("OEAuthor", "Office Elite Author"), "school": ("OESchool", "Office Elite School"), "instructor": ("OEInstructor", "Office Elite Instructor"),
             "course": ("OECourse", "Office Elite Course"), "date": ("OEDate", "Office Elite Date"), "title2": ("OETitleRepeat", "Office Elite Repeated Title"),
             "refhead": ("OESourcesHeading", "Office Elite Sources Heading"), "ref": ("Bibliography", "Bibliography")}
TABLE_FLAGS = (("header", "h"), ("band", "b"), ("rules", "r"), ("plain", "p"))
HL = {"yellow": "#ffff00", "green": "#00ff00", "cyan": "#00ffff", "magenta": "#ff00ff", "blue": "#0000ff", "red": "#ff0000",
      "darkBlue": "#000080", "darkCyan": "#008080", "darkGreen": "#008000", "darkMagenta": "#800080", "darkRed": "#800000",
      "darkYellow": "#808000", "darkGray": "#808080", "lightGray": "#c0c0c0", "black": "#000000"}


def _on(el):
    return el is not None and el.get(W + "val", "1") not in ("0", "false", "off", "none")


def _num(el, attr, scale=20):
    try:
        return round(float(el.get(W + attr)) / scale, 2)
    except (TypeError, ValueError, AttributeError):
        return None


class _Reader:
    def __init__(self, path):
        self.pkg = Package(path)
        self.s = DocumentSession()
        self.note = self.pkg.report.add
        self.part = self.pkg.main("word/document.xml")
        self.rels = self.pkg.rels(self.part)
        self.theme = {}
        for t, target, _ in self.rels.values():
            if t == "theme":
                self.theme = theme_colors(self.pkg, target)
        self.styles, self.default_p = {}, None
        self.base_run, self.base_para = {}, {}
        self.data = self.pkg.extras(self.rels)
        style = self.data.get("paper") if self.data.get("paper") in paper.NAMES else None
        self.s.paper = style
        self.s.sources, self.s.info = tuple(self.data.get("sources") or ()), dict(self.data.get("info") or {})
        self.look = Look(paper.look(style) if style else None, cell=paper.CELL if style else None)
        self.names = {**STYLE_NAMES, **({v[1].lower(): k for k, v in PAPER_IDS.items()} if style else {})}
        self._styles()
        self.nums = self._numbering()

    def _target(self, kind):
        return next((x[1] for x in self.rels.values() if x[0] == kind and self.pkg.has(x[1])), None)

    # -- properties
    def run_props(self, rpr):
        out = {}
        if rpr is None:
            return out
        for tag, k in (("b", "b"), ("i", "i"), ("strike", "s"), ("dstrike", "s")):
            el = rpr.find(W + tag)
            if el is not None:
                out[k] = _on(el)
        u = rpr.find(W + "u")
        if u is not None:
            out["u"] = u.get(W + "val", "single") != "none"
        sz = _num(rpr.find(W + "sz"), "val", 2)
        if sz:
            out["size"] = int(sz) if sz == int(sz) else sz
        f = rpr.find(W + "rFonts")
        if f is not None:
            name = f.get(W + "ascii") or f.get(W + "hAnsi")
            th = f.get(W + "asciiTheme")
            if th:
                name = self.theme.get("major" if th.startswith("major") else "minor", name)
            if name:
                out["font"] = name
        c = rpr.find(W + "color")
        if c is not None:
            v = hexcolor(c.get(W + "val"))
            if v:
                out["color"] = v
        h = rpr.find(W + "highlight")
        if h is not None:
            out["hl"] = HL.get(h.get(W + "val"))
        sh = rpr.find(W + "shd")
        if sh is not None and hexcolor(sh.get(W + "fill")):
            out["hl"] = hexcolor(sh.get(W + "fill"))
        v = rpr.find(W + "vertAlign")
        if v is not None and v.get(W + "val") in ("superscript", "subscript"):
            out["va"] = "super" if v.get(W + "val") == "superscript" else "sub"
        if _on(rpr.find(W + "vanish")):
            out["hidden"] = True
        return out

    def para_props(self, ppr):
        out = {}
        if ppr is None:
            return out
        jc = ppr.find(W + "jc")
        if jc is not None:
            out["align"] = {"center": "center", "right": "right", "end": "right", "both": "justify", "distribute": "justify"}.get(
                jc.get(W + "val"), "left")
        ind = ppr.find(W + "ind")
        if ind is not None:
            left = _num(ind, "left")
            left = _num(ind, "start") if left is None else left
            if left is not None:
                out["left"] = max(0, left)
            fl, hang = _num(ind, "firstLine"), _num(ind, "hanging")
            if fl is not None or hang is not None:
                out["first"] = -hang if hang else fl or 0
        sp = ppr.find(W + "spacing")
        if sp is not None:
            for a, k in (("before", "sb"), ("after", "sa")):
                v = _num(sp, a)
                if v is not None:
                    out[k] = v
            if sp.get(W + "line"):
                if sp.get(W + "lineRule", "auto") == "auto":
                    out["ls"] = round(float(sp.get(W + "line")) / 240, 2)
        if _on(ppr.find(W + "pageBreakBefore")):
            out["pb"] = True
        n = ppr.find(W + "numPr")
        if n is not None:
            i, lv = n.find(W + "numId"), n.find(W + "ilvl")
            if i is not None:
                out["num"] = (i.get(W + "val"), int(lv.get(W + "val", 0)) if lv is not None else 0)
        return out

    def _styles(self):
        t = self._target("styles")
        if not t:
            return
        root = self.pkg.xml(t)
        d = root.find(f"{W}docDefaults")
        if d is not None:
            self.base_run = self.run_props(d.find(f"{W}rPrDefault/{W}rPr"))
            self.base_para = self.para_props(d.find(f"{W}pPrDefault/{W}pPr"))
        for st in root.findall(W + "style"):
            name = st.find(W + "name")
            based = st.find(W + "basedOn")
            sid = st.get(W + "styleId")
            self.styles[sid] = dict(name=(name.get(W + "val") if name is not None else sid).lower(), based=based.get(W + "val") if based is not None else None,
                                    run=self.run_props(st.find(W + "rPr")), para=self.para_props(st.find(W + "pPr")), type=st.get(W + "type"))
            if st.get(W + "default") in ("1", "true") and st.get(W + "type") == "paragraph":
                self.default_p = sid

    def resolve(self, sid):
        """(run props, paragraph props, native style name) through the basedOn chain."""
        chain, seen = [], set()
        native = None
        while sid in self.styles and sid not in seen:
            seen.add(sid)
            chain.append(self.styles[sid])
            native = native or self.names.get(self.styles[sid]["name"])
            sid = self.styles[sid]["based"]
        run, para = {}, {}
        for st in reversed(chain):
            run.update(st["run"])
            para.update(st["para"])
        return run, para, native

    def _numbering(self):
        t = self._target("numbering")
        out = {}
        if not t:
            return out
        root = self.pkg.xml(t)
        abst = {}
        for a in root.findall(W + "abstractNum"):
            abst[a.get(W + "abstractNumId")] = {int(l.get(W + "ilvl", 0)): (l.find(W + "numFmt").get(W + "val") if l.find(W + "numFmt") is not None else "decimal")
                                                for l in a.findall(W + "lvl")}
        for n in root.findall(W + "num"):
            a = n.find(W + "abstractNumId")
            out[n.get(W + "numId")] = abst.get(a.get(W + "val") if a is not None else None, {})
        return out

    # -- content
    def drawing(self, el):
        blip = el.find(f".//{A}blip")
        if blip is None:
            self.note("Drawings, text boxes and charts inside the document were left out.")
            return None
        got = self.pkg.picture(self.rels, blip.get(R + "embed"), self.s)
        if not got:
            return None
        if el.find(f".//{WP}anchor") is not None:
            self.note("Floating pictures were placed in line with the text.")
        ext = el.find(f".//{WP}extent")
        w, h = (int(ext.get("cx")) / EMU, int(ext.get("cy")) / EMU) if ext is not None else (got[1] * .75, got[2] * .75)
        return {"m": got[0], "w": round(max(1, w), 2), "h": round(max(1, h), 2)}

    def runs(self, el, base, out, link=None):
        """Collect (text, style) and page breaks from a paragraph-like element."""
        for ch in el:
            t = ch.tag
            if t == W + "r":
                rpr = ch.find(W + "rPr")
                st = dict(base)
                if rpr is not None:
                    rs = rpr.find(W + "rStyle")
                    if rs is not None and not (link and self.styles.get(rs.get(W + "val"), {}).get("name") == "hyperlink"):
                        st.update(self.resolve(rs.get(W + "val"))[0])
                    st.update(self.run_props(rpr))
                if st.pop("hidden", False):
                    self.note("Hidden text was left out.")
                    continue
                if link:
                    st["link"] = link
                    st.pop("u", None)
                    st.pop("color", None)
                for x in ch:
                    if x.tag == W + "t":
                        out.append((x.text or "", st))
                    elif x.tag == W + "tab":
                        out.append(("\t", st))
                    elif x.tag in (W + "br", W + "cr"):
                        out.append(("\f" if x.get(W + "type") == "page" else "\n", st))
                    elif x.tag == W + "noBreakHyphen":
                        out.append(("\u2011", st))
                    elif x.tag == W + "sym":
                        out.append(("\u2022", st))
                    elif x.tag in (W + "drawing", W + "pict", W + "object"):
                        img = self.drawing(x) if x.tag == W + "drawing" else self.note("Older-style drawings were left out.")
                        if img:
                            out.append((tm.OBJ, {"img": img}))
                    elif x.tag.startswith("{http://schemas.openxmlformats.org/markup-compatibility"):
                        pic = x.find(f".//{A}blip")
                        img = self.drawing(x) if pic is not None else self.note("Drawings, text boxes and charts inside the document were left out.")
                        if img:
                            out.append((tm.OBJ, {"img": img}))
                    elif x.tag in (W + "footnoteReference", W + "endnoteReference"):
                        self.note("Footnotes and endnotes were left out.")
                    elif x.tag == W + "commentReference":
                        self.note("Comments were left out.")
            elif t == W + "hyperlink":
                r = self.rels.get(ch.get(R + "id"))
                self.runs(ch, base, out, r[1] if r and r[2] else None)
            elif t == W + "sdt" and self.citation(ch, out):
                pass
            elif t in (W + "ins", W + "smartTag", W + "fldSimple", W + "sdt", W + "sdtContent", W + "moveTo"):
                if t in (W + "ins", W + "moveTo"):
                    self.note("Tracked changes were brought in as accepted.")
                self.runs(ch, base, out, link)
            elif t in (W + "del", W + "moveFrom"):
                self.note("Tracked changes were brought in as accepted.")
            elif t.endswith("}oMath") or t.endswith("}oMathPara"):
                self.note("Equations were left out.")

    def citation(self, sdt, out):
        """One of our citations. If another program changed its words, they stay as plain text."""
        tag = sdt.find(f"{W}sdtPr/{W}tag")
        k = (tag.get(W + "val") or "").partition("|")[2] if tag is not None and (tag.get(W + "val") or "").startswith("oecite|") else None
        c = (self.data.get("cites") or {}).get(k) if self.s.paper else None
        if not c:
            return False
        text = "".join(x.text or "" for x in sdt.iter(W + "t"))
        if sdt.find(f".//{W}footnoteReference") is None and text != c.get("t"):
            return False
        out.append((text or "0", {"cite": {"n": k, **{x: v for x, v in c.items() if x != "t"}}}))
        return True

    def paragraph(self, p, cell=False):
        ppr = p.find(W + "pPr")
        sid = None
        if ppr is not None and ppr.find(W + "pStyle") is not None:
            sid = ppr.find(W + "pStyle").get(W + "val")
        srun, spara, native = self.resolve(sid or self.default_p)
        attrs = {**self.base_para, **spara, **self.para_props(ppr)}
        base = {k: v for k, v in {**self.base_run, **srun}.items()}
        defaults = (self.look.cell if cell else self.look).styles[native or "body"]
        num = attrs.pop("num", None)
        if num and num[0] != "0" and num[0] in self.nums:
            lv = min(num[1], 5)
            attrs["list"] = "bullet" if self.nums[num[0]].get(num[1], "decimal") in ("bullet", "none") else "number"
            if lv:
                attrs["level"] = lv
            attrs.pop("left", None)
            attrs.pop("first", None)
        attrs.setdefault("sa", 0)
        attrs.setdefault("sb", 0)
        attrs.setdefault("ls", 1.0)
        if native:
            attrs["style"] = native
        if attrs.get("align", "left") == defaults.get("align", "left"):
            attrs.pop("align", None)
        for k in ("sa", "sb", "ls", "left", "first"):
            if attrs.get(k, 0) == defaults.get(k, 1.0 if k == "ls" else 0) + (defaults.get("drop", 0) if k == "sb" else 0):
                attrs.pop(k, None)
        if not attrs.get("first") and (attrs.get("list") or attrs.get("align", defaults.get("align")) in ("center", "right") or not defaults.get("first")):
            attrs.pop("first", None)
        if not attrs.get("left") and not defaults.get("left"):
            attrs.pop("left", None)
        if attrs.get("pb") and defaults.get("pb"):
            attrs.pop("pb")
        raw = []
        self.runs(p, base, raw)

        def clean(st):
            out = {}
            if defaults.get("color") not in (None, paper.BLACK) and not st.get("color") and not st.get("link"):
                out["color"] = "#15191e"               # Word's automatic color, not this style's own
            for k, v in st.items():
                if k == "cite":
                    out[k] = v
                elif k in ("b", "i"):
                    if bool(v) != bool(defaults.get(k)):
                        out[k] = bool(v)
                elif k in ("u", "s"):
                    if v:
                        out[k] = True
                elif k == "size":
                    if v != defaults["size"]:
                        out[k] = v
                elif k == "font":
                    if v != self.s.font:
                        out[k] = v
                elif k == "color":
                    if v != defaults.get("color"):
                        out[k] = v
                elif v is not None:
                    out[k] = v
            return out
        out, cur, first = [], [], True
        for text, st in raw:
            st = clean(st) if "img" not in st and "cite" not in st else st
            parts = text.split("\f")
            for i, part in enumerate(parts):
                if i:
                    if cur or not first:
                        out.append(tm.Para(cur, attrs))
                    attrs = {**attrs, "pb": True}
                    cur, first = [], False
                if part:
                    cur.append((part, st))
        out.append(tm.Para(cur, attrs))
        return out

    def table(self, t):
        sty = t.find(f"{W}tblPr/{W}tblStyle")
        flags = sty.get(W + "val", "") if sty is not None else ""
        look = {k: True for k, f in TABLE_FLAGS if f in flags[7:]} if flags.startswith("OETable") else {}
        grid = [float(g.get(W + "w", 1) or 1) for g in t.findall(f"{W}tblGrid/{W}gridCol")]
        rows, n = [], max(1, len(grid))
        merged = False
        for tr in t.findall(f"{W}tr"):
            row = []
            for tc in tr.findall(W + "tc"):
                pr = tc.find(W + "tcPr")
                span, attrs = 1, {}
                if pr is not None:
                    g = pr.find(W + "gridSpan")
                    span = int(g.get(W + "val", 1)) if g is not None else 1
                    sh = pr.find(W + "shd")
                    if sh is not None and hexcolor(sh.get(W + "fill")):
                        attrs["bg"] = hexcolor(sh.get(W + "fill"))
                        if attrs["bg"] == table_fill(look, len(rows)):
                            del attrs["bg"]
                    merged |= pr.find(W + "vMerge") is not None or span > 1
                paras = []
                for x in tc:
                    if x.tag == W + "p":
                        paras += self.paragraph(x, True)
                    elif x.tag == W + "tbl":
                        self.note("Tables inside tables were turned into plain paragraphs.")
                        for q in x.iter(W + "p"):
                            paras += self.paragraph(q, True)
                paras = [q.with_attrs({"pb": None}) for q in paras]
                row.append(tm.Cell(paras, attrs))
                row += [tm.Cell(attrs=dict(attrs)) for _ in range(span - 1)]
            n = max(n, len(row))
            rows.append(row)
        if merged:
            self.note("Merged table cells were split into separate cells.")
        if not rows:
            return None
        rows = [r + [tm.Cell() for _ in range(n - len(r))] for r in rows]
        grid = grid + [sum(grid) / len(grid) if grid else 1] * (n - len(grid))
        return tm.Table(rows, grid[:n], look)

    def body(self, el, out):
        for x in el:
            if x.tag == W + "p":
                out += self.paragraph(x)
                sect = x.find(f"{W}pPr/{W}sectPr")
                if sect is not None:
                    self.note("The document has several sections; the page setup of the last one is used throughout.")
            elif x.tag == W + "tbl":
                t = self.table(x)
                if t:
                    out.append(t)
            elif x.tag == W + "sdt":
                c = x.find(W + "sdtContent")
                if c is not None:
                    self.body(c, out)

    def running(self, sect, kind):
        """Header or footer text with page fields as {page} and {pages}."""
        for ref in sect.findall(W + kind + "Reference"):
            if ref.get(W + "type", "default") != "default":
                self.note("Separate first-page or even-page headers and footers were left out.")
                continue
            r = self.rels.get(ref.get(R + "id"))
            if not r or not self.pkg.has(r[1]):
                continue
            root = self.pkg.xml(r[1])
            lines, align = [], "left"
            for p in root.iter(W + "p"):
                t, field = "", 0
                for x in p.iter():
                    if x.tag == W + "t" and field != 2:
                        t += x.text or ""
                    elif x.tag == W + "tab":
                        t += "   "
                    elif x.tag == W + "fldChar":
                        field = {"begin": 1, "separate": 2, "end": 0}.get(x.get(W + "fldCharType"), 0)
                    elif x.tag in (W + "instrText", W + "fldSimple"):
                        i = (x.text if x.tag == W + "instrText" else x.get(W + "instr") or "") or ""
                        t += "{pages}" if "NUMPAGES" in i else "{page}" if "PAGE" in i.split() else ""
                        if x.tag == W + "fldSimple":
                            for q in x.iter(W + "t"):
                                q.text = ""
                if t.strip():
                    lines.append(t.strip())
                    jc = p.find(f"{W}pPr/{W}jc")
                    if jc is not None:
                        align = {"center": "center", "right": "right", "end": "right"}.get(jc.get(W + "val"), "left")
            if root.find(f".//{A}blip") is not None:
                self.note("Pictures in headers and footers were left out.")
            return {"text": "   ".join(lines), "align": align}
        return {"text": "", "align": "center"}

    def read(self):
        root = self.pkg.xml(self.part)
        body = root.find(W + "body")
        if body is None:
            raise core.OfficeError("This Word document has no readable text.")
        srun = {**self.base_run, **self.resolve(self.default_p)[0]}
        if srun.get("font"):
            self.s.font = srun["font"]
        out = []
        self.body(body, out)
        self.s.blocks = tm.normalise(tuple(out))
        sect = body.find(W + "sectPr")
        if sect is not None:
            sz, mar = sect.find(W + "pgSz"), sect.find(W + "pgMar")
            p = self.s.page
            if sz is not None and _num(sz, "w") and _num(sz, "h"):
                p["w"], p["h"] = _num(sz, "w"), _num(sz, "h")
                from ..textlayout import PAPER
                p["paper"] = next((k for k, v in PAPER.items() if abs(min(p["w"], p["h"]) - v[0]) < 3 and abs(max(p["w"], p["h"]) - v[1]) < 3), "Custom")
            if mar is not None:
                p["margins"] = [abs(_num(mar, k) if _num(mar, k) is not None else 72) for k in ("left", "top", "right", "bottom")]
            p["header"], p["footer"] = self.running(sect, "header"), self.running(sect, "footer")
            if sect.find(W + "titlePg") is not None and _on(sect.find(W + "titlePg")):
                p["skip_first"] = True
            num = sect.find(W + "pgNumType")
            if num is not None and (num.get(W + "start") or "").isdigit():
                p["first_number"] = int(num.get(W + "start"))
            c = sect.find(W + "cols")
            if c is not None and int(c.get(W + "num", 1) or 1) > 1:
                self.note("Text columns became a single column.")
        have = set(families())
        fonts = {self.s.font} | {st["font"] for q in tm.paths(self.s.blocks) for _, st in tm.get(self.s.blocks, q).runs if "font" in st}
        if self.s.paper:
            self._paper()
        miss = sorted(f for f in fonts if f not in have and SAME_METRICS.get(f) not in have)
        if miss:
            self.note("These fonts are not on this computer, so similar ones are shown: " + ", ".join(miss[:6]) + ".")
        self.s.report = sorted(self.pkg.report)
        self.pkg.zip.close()
        return self.s


    def _paper(self):
        """Tie the list of sources, the title page break and the running head back to what they came from."""
        s, refs = self.s, list(self.data.get("refs") or [])
        out = list(s.blocks)
        at = [i for i, b in enumerate(out) if isinstance(b, tm.Para) and b.attrs.get("style") == "ref"]
        head = [i for i, b in enumerate(out) if isinstance(b, tm.Para) and b.attrs.get("style") == "refhead"]
        if refs and head:
            out[head[-1]] = out[head[-1]].with_attrs({"gen": 1})
            at = [i for i in at if i > head[-1]]
            for k, i in enumerate(at):                     # a changed list is simply written again
                sid, mark = refs[k] if len(refs) == len(at) else ("", 1)
                out[i] = out[i].with_attrs({"sid": sid, "gen": mark})
        if s.paper == "chicago":
            i = next((i for i, b in enumerate(out) if not isinstance(b, tm.Para) or b.attrs.get("style") not in paper.FRONT), None)
            if i is not None and isinstance(out[i], tm.Para) and out[i].attrs.get("pb"):
                out[i] = out[i].with_attrs({"apb": True})
        s.blocks = paper.refresh(tm.normalise(tuple(out)), s.paper, s.sources)[0]
        raw = self.data.get("header")
        if raw and raw["text"].replace("{surname}", paper.surname(s.blocks)).strip() == s.page["header"].get("text", ""):
            s.page["header"] = raw


def read(path):
    return _Reader(path).read()


# ---------------------------------------------------------------- writing

def _rpr(st, base=None):
    x = ""
    if st.get("link"):
        x += '<w:rStyle w:val="Hyperlink"/>'
    if st.get("font"):
        f = esc(st["font"])
        x += f'<w:rFonts w:ascii="{f}" w:hAnsi="{f}" w:cs="{f}"/>'
    for k, t in (("b", "b"), ("i", "i"), ("s", "strike")):
        if k in st:
            x += f"<w:{t}/>" if st[k] else f'<w:{t} w:val="0"/>'
    if st.get("color"):
        x += f'<w:color w:val="{st["color"].lstrip("#")}"/>'
    if st.get("size"):
        x += f'<w:sz w:val="{round(st["size"] * 2)}"/><w:szCs w:val="{round(st["size"] * 2)}"/>'
    if st.get("u"):
        x += '<w:u w:val="single"/>'
    if st.get("hl"):
        x += f'<w:shd w:val="clear" w:color="auto" w:fill="{st["hl"].lstrip("#")}"/>'
    if st.get("va"):
        x += f'<w:vertAlign w:val="{"superscript" if st["va"] == "super" else "subscript"}"/>'
    return f"<w:rPr>{x}</w:rPr>" if x else ""


def _ppr(a, num=None, ids=STYLE_IDS):
    x = ""
    if a.get("style") in ids:
        x += f'<w:pStyle w:val="{ids[a["style"]]}"/>'
    if a.get("keep"):
        x += "<w:keepNext/>"
    if a.get("pb"):
        x += "<w:pageBreakBefore/>"
    if num:
        x += f'<w:numPr><w:ilvl w:val="{a.get("level", 0)}"/><w:numId w:val="{num}"/></w:numPr>'
    sp = ""
    for k, t in (("sb", "before"), ("sa", "after")):
        if k in a:
            sp += f' w:{t}="{round(a[k] * 20)}"'
    if "ls" in a:
        sp += f' w:line="{round(a["ls"] * 240)}" w:lineRule="auto"'
    if sp:
        x += f"<w:spacing{sp}/>"
    if a.get("left") or a.get("first") or "first" in a:
        f = a.get("first", 0)
        extra = 18 * (a.get("level", 0) + 1) if num else 0
        x += f'<w:ind w:left="{round((a.get("left", 0) + extra) * 20)}"' + (f' w:firstLine="{round(f * 20)}"' if f > 0 else f' w:hanging="{round(-f * 20)}"' if f < 0 else
                                                                          ' w:hanging="300"' if num else ' w:firstLine="0"' if "first" in a else "") + "/>"
    if a.get("align"):
        x += f'<w:jc w:val="{"both" if a["align"] == "justify" else a["align"]}"/>'
    return x


def _text(t):
    out = ""
    for i, line in enumerate(t.split("\n")):
        out += "<w:br/>" if i else ""
        for j, part in enumerate(line.split("\t")):
            out += "<w:tab/>" if j else ""
            if part:
                out += f'<w:t xml:space="preserve">{esc(part)}</w:t>'
    return out


NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="' + REL + '" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')
CT = "application/vnd.openxmlformats-officedocument.wordprocessingml."


def write(s):
    w = Writer()
    doc = "word/document.xml"
    pics = [0]
    numbers = []                       # one numbering instance per separate numbered list
    look = s.layout.look
    ids = {**STYLE_IDS, **({k: v[0] for k, v in PAPER_IDS.items()} if s.paper else {})}
    num_of = paper.refresh(s.blocks, s.paper, s.sources)[1].notes if s.paper == "chicago" else {}
    cites, notes = {}, []

    def run(t, st, width):
        if "img" not in st:
            return f"<w:r>{_rpr(st)}{_text(t)}</w:r>"
        out = ""
        for _ in t:
            img = st["img"]
            pics[0] += 1
            rid = w.rel(doc, "image", w.picture(s, img["m"], "word"))
            k = min(1, width / img["w"])
            cx, cy = round(img["w"] * k * EMU), round(img["h"] * k * EMU)
            n = pics[0]
            out += (f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{n}" name="Picture {n}"/>'
                    '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>'
                    f'<pic:nvPicPr><pic:cNvPr id="{n}" name="Picture {n}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="{rid}"/>'
                    f'<a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
                    '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')
        return out

    prev = [None]

    def para(p, width, cell=False):
        kind = p.attrs.get("list")
        num = None
        if kind == "bullet":
            num = 1
        elif kind == "number":
            if prev[0] is None:
                numbers.append(p.attrs.get("start", 1))
            num = len(numbers) + 1
        prev[0] = kind
        body, k = "", 0
        while k < len(p.runs):
            t, st = p.runs[k]
            k += 1
            c = st.get("cite")
            if c:                                          # a content control that keeps the citation whole in Word
                part = [(t, st)]
                while k < len(p.runs) and p.runs[k][1].get("cite", {}).get("n") == c["n"]:
                    part.append(p.runs[k])
                    k += 1
                cites[c["n"]] = {**{x: v for x, v in c.items() if x != "n"}, "t": "".join(x for x, _ in part)}
                if c["n"] in num_of:
                    notes.append(num_of[c["n"]][1])
                    inner = f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/><w:vertAlign w:val="superscript"/></w:rPr><w:footnoteReference w:id="{len(notes)}"/></w:r>'
                else:
                    inner = "".join(run(x, {a: b for a, b in y.items() if a != "cite"}, width) for x, y in part)
                body += f'<w:sdt><w:sdtPr><w:alias w:val="Citation"/><w:tag w:val="oecite|{esc(c["n"])}"/></w:sdtPr><w:sdtContent>{inner}</w:sdtContent></w:sdt>'
                continue
            r = run(t, st, width)
            if st.get("link"):
                r = f'<w:hyperlink r:id="{w.rel(doc, "hyperlink", st["link"], True)}">{r}</w:hyperlink>'
            body += r
        a, st = dict(p.attrs), look.styles.get(p.attrs.get("style", "body"), look.styles["body"])
        if cell and s.paper:
            a = {**paper.CELL, **a}
            if num:
                a.pop("first", None)
        elif st.get("first") and "first" not in a and not num and a.get("align", st.get("align")) in ("center", "right"):
            a["first"] = 0
        ppr = _ppr(a, num, ids)
        return f"<w:p>{'<w:pPr>' + ppr + '</w:pPr>' if ppr else ''}{body}</w:p>"

    tables = set()
    pg = s.page
    m = pg["margins"]
    width = pg["w"] - m[0] - m[2]
    out = ""
    for i, b in enumerate(s.blocks):
        if isinstance(b, tm.Table):
            prev[0] = None
            line = 'w:val="single" w:sz="4" w:space="0" w:color="8B97A5"' if not (b.attrs.get("plain") or b.attrs.get("rules")) else 'w:val="nil"'
            rule = 'w:val="single" w:sz="6" w:space="0" w:color="000000"'
            flags = "OETable" + "".join(f for k, f in TABLE_FLAGS if b.attrs.get(k))
            tables.add(flags)
            out += (f'<w:tbl><w:tblPr><w:tblStyle w:val="{flags}"/><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>' + "".join(
                f"<w:{e} {rule if b.attrs.get('rules') and e in ('top', 'bottom') else line}/>" for e in ("top", "left", "bottom", "right", "insideH", "insideV")) + '</w:tblBorders><w:tblLayout w:type="fixed"/><w:tblCellMar>'
                    + "".join(f'<w:{e} w:w="80" w:type="dxa"/>' for e in ("top", "left", "bottom", "right")) + '</w:tblCellMar></w:tblPr><w:tblGrid>'
                + "".join(f'<w:gridCol w:w="{round(x * width * 20)}"/>' for x in b.widths) + "</w:tblGrid>")
            for r, row in enumerate(b.rows):
                out += "<w:tr>"
                for c, cell in enumerate(row):
                    bg = cell.attrs.get("bg") or table_fill(b.attrs, r)
                    cw = b.widths[c] * width
                    prev[0] = None
                    out += (f'<w:tc><w:tcPr><w:tcW w:w="{round(cw * 20)}" w:type="dxa"/>'
                            + (f"<w:tcBorders><w:bottom {rule}/></w:tcBorders>" if b.attrs.get("rules") and r == 0 else "")
                            + (f'<w:shd w:val="clear" w:color="auto" w:fill="{bg.lstrip("#")}"/>' if bg else "") + "</w:tcPr>"
                            + "".join(para(p, cw - 10, True) for p in cell.paras) + "</w:tc>")
                out += "</w:tr>"
            out += "</w:tbl>"
            prev[0] = None
        else:
            out += para(b, width)
    refs = ""
    for kind, tag in (("header", "hdr"), ("footer", "ftr")):
        spec = pg.get(kind) or {}
        if spec.get("text"):
            import re
            runs, sz = "", round(spec.get("size", 9) * 2)
            for part in re.split(r"(\{pages?\})", spec["text"].replace("{surname}", s.layout.surname).strip()):
                if part in ("{page}", "{pages}"):
                    runs += f'<w:fldSimple w:instr=" {"PAGE" if part == "{page}" else "NUMPAGES"} "><w:r><w:rPr><w:sz w:val="{sz}"/></w:rPr><w:t>1</w:t></w:r></w:fldSimple>'
                elif part:
                    runs += f'<w:r><w:rPr><w:sz w:val="{sz}"/></w:rPr><w:t xml:space="preserve">{esc(part)}</w:t></w:r>'
            w.add(f"word/{kind}1.xml", HEAD + f'<w:{tag} {NS}><w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/><w:ind w:left="0" w:firstLine="0"/><w:jc w:val="{spec.get("align", "center")}"/></w:pPr>{runs}</w:p></w:{tag}>', CT + kind + "+xml")
            refs += f'<w:{kind}Reference w:type="default" r:id="{w.rel(doc, kind, f"word/{kind}1.xml")}"/>'
    t = lambda v: round(v * 20)
    sect = (f'<w:sectPr>{refs}<w:pgSz w:w="{t(pg["w"])}" w:h="{t(pg["h"])}"' + (' w:orient="landscape"' if pg["w"] > pg["h"] else "") + "/>"
            f'<w:pgMar w:top="{t(m[1])}" w:right="{t(m[2])}" w:bottom="{t(m[3])}" w:left="{t(m[0])}" w:header="{t((pg.get("header") or {}).get("y") or max(12, m[1] / 2 - 6))}" w:footer="{t(max(12, m[3] / 2 - 6))}" w:gutter="0"/>'
            + (f'<w:pgNumType w:start="{pg["first_number"]}"/>' if pg.get("first_number", 1) != 1 else "") + ("<w:titlePg/>" if pg.get("skip_first") else "") + "</w:sectPr>")
    w.add(doc, HEAD + f"<w:document {NS}><w:body>{out}{sect}</w:body></w:document>", CT + "document.main+xml")
    w.rel("", "officeDocument", doc)

    body = look.styles["body"]
    f = esc(look.font)
    styles = (f'<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="{f}" w:hAnsi="{f}" w:cs="{f}" w:eastAsia="{f}"/><w:sz w:val="{round(body["size"] * 2)}"/></w:rPr></w:rPrDefault>'
              f'<w:pPrDefault><w:pPr>{_ppr({k: body[k] for k in ("sb", "sa", "ls") if k in body})}</w:pPr></w:pPrDefault></w:docDefaults>'
              '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/>'
              + (f'<w:pPr>{_ppr({"first": body["first"]})}</w:pPr>' if body.get("first") else "") + '</w:style>'
              '<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/><w:rPr><w:color w:val="1A5FB4"/><w:u w:val="single"/></w:rPr></w:style>')
    names = {"title": "Title", "subtitle": "Subtitle", "h1": "heading 1", "h2": "heading 2", "h3": "heading 3", "quote": "Quote", "code": "Office Elite Code"}
    names.update({k: v[1] for k, v in PAPER_IDS.items()})
    for k, sid in ids.items():
        st = dict(look.styles[k])
        if st.get("drop"):
            st["sb"] = st.get("sb", 0) + st["drop"]
        lv = f'<w:outlineLvl w:val="{int(k[1]) - 1}"/>' if k[0] == "h" else ""
        styles += (f'<w:style w:type="paragraph" w:styleId="{sid}"><w:name w:val="{names[k]}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>'
                   f'<w:pPr>{_ppr({"sb": 0, "ls": 1.0, **{x: st[x] for x in ("sb", "sa", "ls", "left", "first", "align", "keep", "pb") if x in st and not (x == "first" and not body.get("first") and not st[x])}})}{lv}</w:pPr>'
                   f'{_rpr({x: st[x] for x in ("b", "i", "size", "color", "font") if x in st})}</w:style>')
    for f_ in sorted(tables):
        styles += f'<w:style w:type="table" w:customStyle="1" w:styleId="{f_}"><w:name w:val="Office Elite Table {f_[7:] or "g"}"/></w:style>'
    if notes:
        n_ = look.styles["note"]
        styles += (f'<w:style w:type="paragraph" w:styleId="FootnoteText"><w:name w:val="footnote text"/><w:basedOn w:val="Normal"/><w:pPr>{_ppr({x: n_[x] for x in ("sb", "sa", "ls", "left", "first")})}</w:pPr>'
                   f'{_rpr({"size": n_["size"]})}</w:style><w:style w:type="character" w:styleId="FootnoteReference"><w:name w:val="footnote reference"/><w:rPr><w:vertAlign w:val="superscript"/></w:rPr></w:style>')
        x = ('<w:footnote w:type="separator" w:id="-1"><w:p><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr><w:r><w:separator/></w:r></w:p></w:footnote>'
             '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>')
        for i, segs in enumerate(notes):
            x += (f'<w:footnote w:id="{i + 1}"><w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr><w:r><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve">. </w:t></w:r>'
                  + "".join(f"<w:r>{_rpr(st)}{_text(t_)}</w:r>" for t_, st in segs) + "</w:p></w:footnote>")
        w.add("word/footnotes.xml", HEAD + f"<w:footnotes {NS}>{x}</w:footnotes>", CT + "footnotes+xml")
        w.rel(doc, "footnotes", "word/footnotes.xml")
    if s.paper or s.sources:
        w.extras(doc, {"paper": s.paper, "sources": list(s.sources), "info": s.info, "cites": cites, "header": pg.get("header"),
                       "refs": [[b.attrs.get("sid"), b.attrs["gen"]] for b in s.blocks if isinstance(b, tm.Para) and b.attrs.get("style") == "ref" and b.attrs.get("gen")]})
    w.add("word/styles.xml", HEAD + f"<w:styles {NS}>{styles}</w:styles>", CT + "styles+xml")
    w.rel(doc, "styles", "word/styles.xml")

    def levels(kind):
        x = ""
        for lv in range(6):
            left = 360 * (lv + 1)
            fmt = "bullet" if kind == "bullet" else ("decimal", "lowerLetter", "lowerRoman")[lv % 3]
            text = "\u2022\u25e6\u25aa"[lv % 3] if kind == "bullet" else f"%{lv + 1}."
            x += (f'<w:lvl w:ilvl="{lv}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/>'
                  f'<w:pPr><w:ind w:left="{left}" w:hanging="300"/></w:pPr></w:lvl>')
        return x
    num = (f'<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>{levels("bullet")}</w:abstractNum>'
           f'<w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/>{levels("number")}</w:abstractNum>'
           '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>')
    for i, start in enumerate(numbers):
        num += f'<w:num w:numId="{i + 2}"><w:abstractNumId w:val="1"/><w:lvlOverride w:ilvl="0"><w:startOverride w:val="{start}"/></w:lvlOverride></w:num>'
    w.add("word/numbering.xml", HEAD + f"<w:numbering {NS}>{num}</w:numbering>", CT + "numbering+xml")
    w.rel(doc, "numbering", "word/numbering.xml")
    w.core_props(s.title)
    return w.bytes()


def losses(s):
    """The DOCX subset covers everything Documents can make; only layout detail may differ."""
    return []
