"""PowerPoint presentations: read into the native model and write from it."""
import math

from .. import core
from .. import textmodel as tm
from ..slides import THEMES, SlideSession, readable_on, text_object
from ..textlayout import families
from .ooxml import A, EMU, HEAD, P, R, REL, Package, Writer, esc, hexcolor, theme_colors, tint

GEOM = {"rect": "rect", "roundRect": "round", "ellipse": "ellipse", "triangle": "triangle", "star5": "star", "line": "line",
        "straightConnector1": "line", "flowChartProcess": "rect", "flowChartConnector": "ellipse", "flowChartAlternateProcess": "round"}
PRESET = {"black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000", "blue": "#0000ff", "yellow": "#ffff00", "gray": "#808080"}
ROLE = {"title": "title", "ctrTitle": "title", "subTitle": "subtitle", "body": "body", None: "body", "obj": "body"}


PROMPTS = {"title": "Click to add a title", "subtitle": "Click to add a subtitle", "body": "Click to add text"}


class _Reader:
    def __init__(self, path):
        self.pkg = Package(path)
        self.note = self.pkg.report.add
        self.part = self.pkg.main("ppt/presentation.xml")
        self.rels = self.pkg.rels(self.part)
        self.s = SlideSession()
        self.cache = {}
        self.ours = self.pkg.ours
        self.look = None                 # our own theme, when the file carries it unchanged

    # -- colors and fills
    def color(self, el, ctx):
        """Resolve the first color child of el."""
        if el is None:
            return None
        for c in el:
            t = c.tag.partition("}")[2]
            base = None
            if t == "srgbClr":
                base = hexcolor(c.get("val"))
            elif t == "sysClr":
                base = hexcolor(c.get("lastClr")) or "#000000"
            elif t == "schemeClr":
                v = c.get("val")
                if v == "phClr":
                    return None
                v = ctx["map"].get(v, v)
                base = ctx["theme"].get({"tx1": "dk1", "bg1": "lt1", "tx2": "dk2", "bg2": "lt2"}.get(v, v))
            elif t == "prstClr":
                base = PRESET.get(c.get("val"), "#808080")
            if base:
                mods = [(m.tag.partition("}")[2], int(m.get("val", 100000)) / 100000) for m in c]
                if any(k == "alpha" and v < .99 for k, v in mods):
                    self.note("Transparency on shapes was left out.")
                return tint(base, mods)
        return None

    def fill(self, el, ctx):
        """'none', a color, or None when unspecified."""
        if el is None:
            return None
        if el.find(A + "noFill") is not None:
            return "none"
        f = el.find(A + "solidFill")
        if f is not None:
            return self.color(f, ctx)
        g = el.find(A + "gradFill")
        if g is not None:
            self.note("Gradients became solid colors.")
            return self.color(g.find(f"{A}gsLst/{A}gs"), ctx)
        if el.find(A + "pattFill") is not None:
            self.note("Pattern fills became solid colors.")
            return self.color(el.find(f"{A}pattFill/{A}fgClr"), ctx)
        return None

    # -- text
    @staticmethod
    def _level(style, lv):
        return style.find(f"{A}lvl{lv + 1}pPr") if style is not None else None

    def text(self, tx, chain, ctx, role):
        """(paras, size, props) for a text body. chain: list styles from nearest to farthest."""
        paras = []
        sizes = []
        scale = 1.0
        bp = tx.find(A + "bodyPr")
        fit = bp.find(A + "normAutofit") if bp is not None else None
        if fit is not None and fit.get("fontScale"):
            scale = int(fit.get("fontScale")) / 100000
        for p in tx.findall(A + "p"):
            ppr = p.find(A + "pPr")
            lv = int(ppr.get("lvl", 0)) if ppr is not None else 0
            sources = ([ppr] if ppr is not None else []) + [x for x in (self._level(c, lv) for c in chain) if x is not None]
            attrs = {}
            al = next((x.get("algn") for x in sources if x.get("algn")), "l")
            if al in ("ctr", "r", "just"):
                attrs["align"] = {"ctr": "center", "r": "right", "just": "justify"}[al]
            for x in sources:
                if x.find(A + "buNone") is not None:
                    break
                if x.find(A + "buAutoNum") is not None:
                    attrs["list"] = "number"
                    break
                if x.find(A + "buChar") is not None or x.find(A + "buBlip") is not None:
                    attrs["list"] = "bullet"
                    break
            if attrs.get("list") and lv:
                attrs["level"] = min(lv, 5)
            elif lv:
                attrs["left"] = lv * 24
            runs = []
            for r in p:
                t = r.tag.partition("}")[2]
                if t == "br":
                    runs.append(("\n", {}))
                    continue
                if t not in ("r", "fld"):
                    if t not in ("pPr", "endParaRPr"):
                        self.note("Equations were left out.")
                    continue
                rpr = [r.find(A + "rPr")] if r.find(A + "rPr") is not None else []
                props = rpr + [x.find(A + "defRPr") for x in sources if x.find(A + "defRPr") is not None]
                weak = ctx.get("weak")                 # the shape's own style color outranks the master default
                tint_from = [x for x in props if weak is None or not any(x is y for y in weak.iter(A + "defRPr"))]
                get = lambda k: next((x.get(k) for x in props if x.get(k) is not None), None)
                st = {}
                if get("b") in ("1", "true"):
                    st["b"] = True
                if get("i") in ("1", "true"):
                    st["i"] = True
                if get("u") not in (None, "none"):
                    st["u"] = True
                if get("strike") not in (None, "noStrike"):
                    st["s"] = True
                bl = int(get("baseline") or 0)
                if bl:
                    st["va"] = "super" if bl > 0 else "sub"
                size = round(int(get("sz") or 1800) / 100 * scale, 1)
                st["size"] = size
                sizes += [size] * len(r.findtext(A + "t") or "")
                c = next((q for q in (self.color(x.find(A + "solidFill"), ctx) for x in tint_from) if q), None)
                if c:
                    st["color"] = c
                f = next((x.find(A + "latin").get("typeface") for x in props if x.find(A + "latin") is not None), None)
                f = {"+mj-lt": ctx["theme"].get("major"), "+mn-lt": ctx["theme"].get("minor")}.get(f, f)
                if f and f != self.s.font:
                    st["font"] = f
                h = rpr[0].find(A + "hlinkClick") if rpr else None
                if h is not None:
                    q = ctx["rels"].get(h.get(R + "id"))
                    if q and q[2]:
                        st["link"] = q[1]
                runs.append((r.findtext(A + "t") or "", st))
            paras.append((runs, attrs))
        size = max(set(sizes), key=sizes.count) if sizes else 18
        out = [tm.Para([(t, {k: v for k, v in st.items() if not (k == "size" and v == size)}) for t, st in runs], attrs) for runs, attrs in paras]
        for q in range(len(out)):                # a list marker on an empty line has nothing to mark
            if not len(out[q]) and out[q].attrs.get("list"):
                out[q] = out[q].with_attrs({"list": None})
        return tuple(out) or (tm.Para(),), size

    # -- shapes
    @staticmethod
    def _xfrm(sp, tag="spPr"):
        x = sp.find(f"{P}{tag}/{A}xfrm")
        x = sp.find(P + "xfrm") if x is None else x
        if x is None or x.find(A + "off") is None:
            return None
        o, e = x.find(A + "off"), x.find(A + "ext")
        return dict(x=int(o.get("x")) / EMU, y=int(o.get("y")) / EMU, w=int(e.get("cx")) / EMU, h=int(e.get("cy")) / EMU,
                    rot=int(x.get("rot", 0)) / 60000 % 360, fh=x.get("flipH") == "1", fv=x.get("flipV") == "1")

    @staticmethod
    def _ph(sp):
        return sp.find(f".//{P}nvPr/{P}ph")

    def _inherit(self, ph, ctx):
        """Matching placeholders on the layout and the master."""
        out = []
        t, idx = ph.get("type"), ph.get("idx")
        for root in (ctx.get("layout"), ctx.get("master")):
            best = None
            for sp in root.iter(P + "sp") if root is not None else []:
                q = self._ph(sp)
                if q is None:
                    continue
                qt = q.get("type")
                same = (qt or "body") == (t or "body") or {qt, t} <= {"title", "ctrTitle"} or {qt or "body", t or "body"} <= {"body", "obj", "subTitle"}
                if root is ctx.get("layout") and idx is not None and q.get("idx") == idx:
                    best = sp
                    break
                if best is None and same:
                    best = sp
            if best is not None:
                out.append(best)
        return out

    def shapes(self, tree, ctx, xf, out, own=True):
        """Convert a shape tree. xf maps group coordinates to the slide: (scale x, scale y, dx, dy)."""
        place = lambda g: dict(x=g["x"] * xf[0] + xf[2], y=g["y"] * xf[1] + xf[3], w=g["w"] * xf[0], h=g["h"] * xf[1], rot=round(g["rot"], 1))
        for sp in tree:
            t = sp.tag.partition("}")[2]
            if t == "AlternateContent":
                c = next((x for x in sp if x.tag.endswith("}Fallback")), None)
                if c is not None:
                    self.shapes(c, ctx, xf, out, own)
                continue
            if t == "grpSp":
                x = sp.find(f"{P}grpSpPr/{A}xfrm")
                sub = xf
                if x is not None and x.find(A + "chOff") is not None:
                    o, e, co, ce = (x.find(A + k) for k in ("off", "ext", "chOff", "chExt"))
                    kx = int(e.get("cx")) / max(1, int(ce.get("cx")))
                    ky = int(e.get("cy")) / max(1, int(ce.get("cy")))
                    dx, dy = int(o.get("x")) / EMU - int(co.get("x")) / EMU * kx, int(o.get("y")) / EMU - int(co.get("y")) / EMU * ky
                    sub = (kx * xf[0], ky * xf[1], dx * xf[0] + xf[2], dy * xf[1] + xf[3])
                    self.note("Groups were taken apart into single objects.")
                self.shapes(sp, ctx, sub, out, own)
                continue
            if t == "graphicFrame":
                uri = sp.find(f".//{A}graphicData")
                kind = (uri.get("uri", "") if uri is not None else "").rsplit("/", 1)[-1]
                if kind == "table":
                    self._table(sp, ctx, place, out)
                else:
                    self.note("Charts on slides were left out." if kind == "chart" else "SmartArt and embedded objects were left out.")
                continue
            if t == "pic":
                g = self._xfrm(sp)
                blip = sp.find(f"{P}blipFill/{A}blip")
                if sp.find(f".//{A}videoFile") is not None or sp.find(f".//{A}audioFile") is not None:
                    self.note("Video and sound were left out; their picture was kept.")
                got = self.pkg.picture(ctx["rels"], blip.get(R + "embed") if blip is not None else None, self.s)
                if not got:
                    continue
                if g is None:
                    ph = self._ph(sp)
                    g = next((q for q in (self._xfrm(b) for b in (self._inherit(ph, ctx) if ph is not None else [])) if q), None)
                if g is None:
                    continue
                key = got[0]
                crop = sp.find(f"{P}blipFill/{A}srcRect")
                if crop is not None and any(int(crop.get(k, 0)) for k in "ltrb"):
                    key = self._crop(key, [int(crop.get(k, 0)) / 100000 for k in "ltrb"])
                out.append({"id": core.new_id(), "type": "image", "m": key, **place(g)})
                continue
            if t not in ("sp", "cxnSp"):
                continue
            ph = self._ph(sp)
            if ph is not None and (not own or ph.get("type") in ("dt", "ftr", "sldNum", "hdr")):
                if own and ph.get("type") in ("ftr", "sldNum", "dt"):
                    self.note("Slide footers, dates and slide numbers were left out.")
                continue
            base = self._inherit(ph, ctx) if ph is not None else []
            g = next((q for q in [self._xfrm(sp)] + [self._xfrm(b) for b in base] if q), None)
            if g is None:
                continue
            pr = sp.find(P + "spPr")
            geo = pr.find(A + "prstGeom") if pr is not None else None
            name = geo.get("prst") if geo is not None else "rect"
            if pr is not None and pr.find(A + "custGeom") is not None:
                name = "custom"
            kind = GEOM.get(name) or ("line" if "onnector" in name else None)
            if kind is None:
                self.note("Some shapes became rectangles because Office Elite does not have them.")
                kind = "rect"
            style = sp.find(P + "style")
            sources = [pr] + [b.find(P + "spPr") for b in base]
            fill = next((f for f in (self.fill(x, ctx) for x in sources) if f), None)
            if fill is None and style is not None and style.find(A + "fillRef") is not None and style.find(A + "fillRef").get("idx") != "0":
                fill = self.color(style.find(A + "fillRef"), ctx)
            ln = next((x.find(A + "ln") for x in sources if x is not None and x.find(A + "ln") is not None), None)
            stroke, sw = None, 1.0
            if ln is not None:
                stroke, sw = self.fill(ln, ctx), int(ln.get("w", 9525)) / EMU
                if kind == "line" and any(ln.find(A + e) is not None and ln.find(A + e).get("type", "none") != "none" for e in ("headEnd", "tailEnd")):
                    kind = "arrow"
            if stroke is None and style is not None and style.find(A + "lnRef") is not None and style.find(A + "lnRef").get("idx") != "0":
                stroke = self.color(style.find(A + "lnRef"), ctx)
            fill, stroke = (None if v == "none" else v for v in (fill, stroke))
            tx = sp.find(P + "txBody")
            o = {**text_object(0, 0, 1, 1), **place(g), "fill": fill, "stroke": stroke, "sw": round(sw, 2)}
            if kind in ("line", "arrow"):
                o["type"] = kind
                o.pop("paras")
                o["stroke"] = stroke or "#4a5561"
                if g["fh"] != g["fv"]:
                    o["flip"] = True
                if kind == "arrow" and g["fh"]:
                    self.note("Some arrows may point the other way.")
                out.append(o)
                continue
            box = sp.find(f"{P}nvSpPr/{P}cNvSpPr")
            o["type"] = "text" if kind == "rect" and (ph is not None or box is not None and box.get("txBox") == "1") else kind
            role = ROLE.get(ph.get("type"), "body") if ph is not None else None
            if self.ours:                                  # our own names say what a box is for
                word = (sp.find(f".//{P}cNvPr").get("name") or "").split(" ")[0].lower()
                role = word if word in PROMPTS else role
                o["type"] = "text" if role else o["type"]
            if tx is not None:
                chain = [q for q in [tx.find(A + "lstStyle")] + [b.find(f"{P}txBody/{A}lstStyle") for b in base] if q is not None]
                ts = ctx["master"].find(P + "txStyles") if ctx.get("master") is not None else None
                if ts is not None:
                    q = ts.find(P + ("titleStyle" if role == "title" else "bodyStyle" if role else "otherStyle"))
                    if q is not None:
                        chain.append(q)
                ref = style.find(A + "fontRef") if style is not None and not role else None
                weak = chain[-1] if ref is not None and len(ref) and ts is not None and q is not None else None
                o["paras"], o["size"] = self.text(tx, chain, {**ctx, "weak": weak}, role)
                bodies = [tx.find(A + "bodyPr")] + [b.find(f"{P}txBody/{A}bodyPr") for b in base]
                anchor = next((b.get("anchor") for b in bodies if b is not None and b.get("anchor")), "t")
                o["valign"] = {"ctr": "middle", "b": "bottom"}.get(anchor, "top")
                fr = style.find(A + "fontRef") if style is not None else None
                c = self.color(fr, ctx) if fr is not None else None
                o["color"] = c or (readable_on(fill) if fill else ctx["theme"].get("dk1") if not ctx.get("dark") else "#ffffff")
            if role:
                o["role"] = role
                o["prompt"] = PROMPTS.get(role, "Click to add text") if self.ours else "Click to add text"
                if self.look and o.get("color") == ctx["theme"].get("dk1"):
                    o.pop("color")                         # the theme's own text color
                if self.ours and role == "title":
                    o["bold"] = True
                if self.look and not fill:                 # so a new theme later still recolors this text
                    own = THEMES[self.look]["title" if role == "title" else "text"]
                    o["paras"] = tuple(tm.Para([(t, {k: v for k, v in st.items() if (k, v) != ("color", own) and not (k == "b" and bool(v) == bool(o.get("bold")))})
                                                for t, st in p.runs], p.attrs) for p in o["paras"])
                if not self.ours and o["paras"] and not any(len(p) for p in o["paras"]) and not fill:
                    continue                      # an unused placeholder shows nothing
            if o["type"] == "text" and not role and not any(len(p) for p in o["paras"]) and not fill and not stroke:
                continue
            out.append(o)

    def _crop(self, key, edges):
        """Cut a cropped picture down to the visible part."""
        from ..textlayout import load_pixbuf
        pb = load_pixbuf(self.s.media.get(key))
        w, h = pb.get_width(), pb.get_height()
        l, t, r, b = (max(0, min(.95, e)) for e in edges)
        x, y = int(w * l), int(h * t)
        cw, ch = max(1, min(w - x, int(w * (1 - l - r)))), max(1, min(h - y, int(h * (1 - t - b))))
        ok, data = pb.new_subpixbuf(x, y, cw, ch).save_to_bufferv("png", [], [])
        return self.s.media.add(bytes(data))

    def _table(self, sp, ctx, place, out):
        """A slide table becomes a grid of text boxes."""
        g = self._xfrm(sp)
        tbl = sp.find(f".//{A}tbl")
        if g is None or tbl is None:
            return
        self.note("Tables on slides became grids of text boxes.")
        cols = [int(c.get("w")) / EMU for c in tbl.findall(f"{A}tblGrid/{A}gridCol")]
        y = g["y"]
        for tr in tbl.findall(A + "tr"):
            h, x = int(tr.get("h", 0)) / EMU, g["x"]
            for c, tc in enumerate(tr.findall(A + "tc")[:len(cols)]):
                tx = tc.find(A + "txBody")
                paras, size = self.text(tx, [], ctx, None) if tx is not None else ((tm.Para(),), 18)
                fill = self.fill(tc.find(A + "tcPr"), ctx)
                o = {**text_object(0, 0, 1, 1), **place(dict(x=x, y=y, w=cols[c], h=h, rot=0.0)), "type": "rect", "paras": paras, "size": size,
                     "fill": None if fill == "none" else fill, "stroke": "#8b97a5", "sw": .75, "color": ctx["theme"].get("dk1") or "#15191e"}
                out.append(o)
                x += cols[c]
            y += h

    def _root(self, part):
        if part not in self.cache:
            self.cache[part] = (self.pkg.xml(part), self.pkg.rels(part))
        return self.cache[part]

    def slide(self, part):
        root, rels = self._root(part)
        find = lambda r, k: next((x[1] for x in r.values() if x[0] == k and self.pkg.has(x[1])), None)
        lp = find(rels, "slideLayout")
        layout, lrels = self._root(lp) if lp else (None, {})
        mp = find(lrels, "slideMaster")
        master, mrels = self._root(mp) if mp else (None, {})
        tp = find(mrels, "theme")
        theme = self.cache.setdefault(("theme", tp), theme_colors(self.pkg, tp)) if tp else {}
        cm = master.find(P + "clrMap") if master is not None else None
        ctx = {"theme": theme, "map": dict(cm.attrib) if cm is not None else {}, "layout": layout, "master": master, "rels": rels}
        bg, objs = None, []
        for r, rr in ((root, rels), (layout, lrels), (master, mrels)):
            b = r.find(f"{P}cSld/{P}bg") if r is not None else None
            if b is None:
                continue
            pr = b.find(P + "bgPr")
            if pr is not None:
                blip = pr.find(f"{A}blipFill/{A}blip")
                if blip is not None:
                    got = self.pkg.picture(rr, blip.get(R + "embed"), self.s, "A background picture")
                    if got:
                        objs.append({"id": core.new_id(), "type": "image", "m": got[0], "x": 0.0, "y": 0.0, "w": self.s.w, "h": self.s.h, "rot": 0.0})
                if r is master and self.look:
                    break
                bg = self.fill(pr, ctx)
            else:
                bg = self.color(b.find(P + "bgRef"), ctx)
            break
        plain = bg is None and self.look
        bg = bg if bg and bg != "none" else theme.get("lt1") or "#ffffff"
        ctx["dark"] = readable_on(bg) == "#ffffff"
        show = root.get("showMasterSp", "1") not in ("0", "false")
        one = (1, 1, 0, 0)
        if show:
            for r, rr in ((master, mrels), (layout, lrels)):
                if r is master and layout is not None and layout.get("showMasterSp", "1") in ("0", "false") or r is None:
                    continue
                self.shapes(r.find(f"{P}cSld/{P}spTree"), {**ctx, "rels": rr}, one, objs, own=False)
        self.shapes(root.find(f"{P}cSld/{P}spTree"), ctx, one, objs)
        if root.find(P + "timing") is not None:
            self.note("Animations were left out.")
        notes = ""
        np = find(rels, "notesSlide")
        if np:
            for sp in self._root(np)[0].iter(P + "sp"):
                q = self._ph(sp)
                if q is not None and q.get("type") == "body":
                    notes = "\n".join("".join(t.text or "" for t in p.iter(A + "t")) for p in sp.iter(A + "p"))
        if any(x[0] == "comments" for x in rels.values()):
            self.note("Comments were left out.")
        lname = {"title": "title", "obj": "content", "twoObj": "two", "secHead": "section", "blank": "blank", "titleOnly": "title-only"}.get(
            layout.get("type") if layout is not None else "", "blank")
        if root.get("show") == "0":
            self.note("Hidden slides are shown.")
        return {"id": core.new_id(), "layout": lname, "bg": None if plain else bg, "objects": tuple(objs), "notes": notes}

    def read(self):
        root = self.pkg.xml(self.part)
        sz = root.find(P + "sldSz")
        if sz is not None:
            self.s.w, self.s.h = int(sz.get("cx")) / EMU, int(sz.get("cy")) / EMU
        ids = [self.rels[x.get(R + "id")][1] for x in root.findall(f"{P}sldIdLst/{P}sldId") if x.get(R + "id") in self.rels]
        ids = [p for p in ids if self.pkg.has(p)]
        if not ids:
            raise core.OfficeError("This presentation has no slides.")
        mp = next((x[1] for x in self.rels.values() if x[0] == "theme" and self.pkg.has(x[1])), None)
        th = theme_colors(self.pkg, mp)
        have = set(families())
        if th.get("minor") in have:
            self.s.font = th["minor"]
        elif th.get("minor"):
            self.note(f"The font {th['minor']} is not on this computer, so a similar one is used.")
        self.s.theme = "Paper"
        if self.ours and mp:
            name = next((e.get("name") for e in self.pkg.xml(mp).iter(A + "clrScheme")), None)
            t = THEMES.get(name)
            if t and all(th.get(k) == t[v] for k, v in (("dk1", "text"), ("lt1", "bg"), ("dk2", "title"), ("accent1", "accent"))):
                self.look = self.s.theme = name
        self.s.slides = tuple(self.slide(p) for p in ids)
        self.s.report = sorted(self.pkg.report)
        self.pkg.zip.close()
        return self.s


def read(path):
    return _Reader(path).read()


# ---------------------------------------------------------------- writing

NS = f'xmlns:a="{A[1:-1]}" xmlns:r="{REL}" xmlns:p="{P[1:-1]}"'
CT = "application/vnd.openxmlformats-officedocument.presentationml."
SHAPE = {"rect": "rect", "text": "rect", "round": "roundRect", "ellipse": "ellipse", "triangle": "triangle", "star": "star5", "line": "line", "arrow": "line"}
E = lambda v: round(v * EMU)


def write(s):
    w, main = Writer(), "ppt/presentation.xml"
    c = s.colors
    solid = lambda h: f'<a:solidFill><a:srgbClr val="{h.lstrip("#").upper()}"/></a:solidFill>'
    real = lambda v: c.get(v, v)

    def xfrm(o, tag="a:xfrm"):
        flip = ' flipV="1"' if o.get("flip") else ""
        rot = f' rot="{round((o.get("rot", 0) % 360) * 60000)}"' if o.get("rot") else ""
        return f'<{tag}{rot}{flip}><a:off x="{E(o["x"])}" y="{E(o["y"])}"/><a:ext cx="{E(o["w"])}" cy="{E(o["h"])}"/></{tag}>'

    def text(o, part):
        bt = s.text_of(o)
        k = bt.scale
        color = bt.look.color
        out = ""
        for p in o["paras"]:
            a = p.attrs
            lv = a.get("level", 0)
            al = {"center": "ctr", "right": "r", "justify": "just"}.get(a.get("align"), "l")
            bu, ind = "<a:buNone/>", f' marL="{E(a.get("left", 0))}" indent="0"'
            if a.get("list"):
                ind = f' marL="{E(18 * (lv + 1))}" indent="{E(-15)}"'
                bu = '<a:buFont typeface="Arial"/><a:buChar char="\u2022"/>' if a["list"] == "bullet" else '<a:buFont typeface="+mj-lt"/><a:buAutoNum type="arabicPeriod"/>'
            size = o.get("size", 20)
            ppr = f'<a:pPr{ind} lvl="{lv}" algn="{al}"><a:lnSpc><a:spcPct val="108000"/></a:lnSpc><a:spcAft><a:spcPts val="{round(size * .28 * k * 100)}"/></a:spcAft>{bu}</a:pPr>'
            runs = ""
            for t, st in p.runs:
                t = t.replace(tm.OBJ, "")
                at = f' lang="en-US" sz="{round(st.get("size", size) * k * 100)}"'
                at += f' b="{int(bool(st.get("b", o.get("bold", False))))}"' + (' i="1"' if st.get("i") else "") + (' u="sng"' if st.get("u") else "") + (
                    ' strike="sngStrike"' if st.get("s") else "") + (f' baseline="{30000 if st["va"] == "super" else -25000}"' if st.get("va") else "")
                f = esc(st.get("font") or o.get("font") or s.font)
                rp = f'{solid(st.get("color") or color)}<a:latin typeface="{f}"/><a:cs typeface="{f}"/>'
                if st.get("link"):
                    rp += f'<a:hlinkClick r:id="{w.rel(part, "hyperlink", st["link"], True)}"/>'
                for i, line in enumerate(t.split("\n")):
                    if i:
                        runs += f"<a:br><a:rPr{at}/></a:br>"
                    if line:
                        runs += f"<a:r><a:rPr{at}>{rp}</a:rPr><a:t>{esc(line)}</a:t></a:r>"
            out += f'<a:p>{ppr}{runs}<a:endParaRPr lang="en-US" sz="{round(size * k * 100)}"/></a:p>'
        m = E(7)
        return (f'<p:txBody><a:bodyPr wrap="square" lIns="{m}" tIns="{m}" rIns="{m}" bIns="{m}" anchor="{ {"middle": "ctr", "bottom": "b"}.get(o.get("valign"), "t")}">'
                f"<a:noAutofit/></a:bodyPr><a:lstStyle/>{out}</p:txBody>")

    def shape(o, n, part):
        nm = f'<p:cNvPr id="{n}" name="{esc((o.get("role") or o["type"]).title())} {n}"/>'
        if o["type"] == "image":
            rid = w.rel(part, "image", w.picture(s, o["m"], "ppt"))
            return (f'<p:pic><p:nvPicPr>{nm}<p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
                    f'<p:spPr>{xfrm(o)}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>')
        ln = "<a:ln><a:noFill/></a:ln>"
        if o.get("stroke"):
            tail = '<a:tailEnd type="triangle"/>' if o["type"] == "arrow" else ""
            ln = f'<a:ln w="{E(o.get("sw", 1.5))}">{solid(real(o["stroke"]))}<a:round/>{tail}</a:ln>'
        fill = solid(real(o["fill"])) if o.get("fill") and o["type"] not in ("line", "arrow") else "<a:noFill/>"
        geo = f'<a:prstGeom prst="{SHAPE[o["type"]]}"><a:avLst/></a:prstGeom>'
        if o["type"] in ("line", "arrow"):
            return f'<p:cxnSp><p:nvCxnSpPr>{nm}<p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr><p:spPr>{xfrm(o)}{geo}{ln}</p:spPr></p:cxnSp>'
        ph = {"title": '<p:ph type="title"/>'}.get(o.get("role"), "")
        if o.get("role") and not ph and not any(len(p) for p in o["paras"]):   # an empty box shows only while editing, as here
            ph = f'<p:ph type="{"subTitle" if o["role"] == "subtitle" else "body"}" idx="{n + 10}"/>'
        return (f'<p:sp><p:nvSpPr>{nm}<p:cNvSpPr{" txBox=\"1\"" if o["type"] == "text" and not ph else ""}/><p:nvPr>{ph}</p:nvPr></p:nvSpPr>'
                f'<p:spPr>{xfrm(o)}{geo}{fill}{ln}</p:spPr>{text(o, part)}</p:sp>')

    tree = lambda body: ('<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
                         f'<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>{body}</p:spTree>')
    grad = (f'<p:bg><p:bgPr><a:gradFill rotWithShape="1"><a:gsLst><a:gs pos="0"><a:srgbClr val="{c["bg"][1:].upper()}"/></a:gs><a:gs pos="100000"><a:srgbClr val="{c["bg2"][1:].upper()}"/>'
            f'</a:gs></a:gsLst><a:lin ang="{round(math.degrees(math.atan2(s.h, s.w * .3)) * 60000)}" scaled="0"/></a:gradFill><a:effectLst/></p:bgPr></p:bg>')
    # one theme, one master, one layout; each slide carries its own look
    names = [("dk1", c["text"]), ("lt1", c["bg"]), ("dk2", c["title"]), ("lt2", c["soft"]), ("accent1", c["accent"]), ("accent2", "#f47230"), ("accent3", "#00b894"),
             ("accent4", "#f2a600"), ("accent5", "#6a4ce2"), ("accent6", "#008a17"), ("hlink", "#1a5fb4"), ("folHlink", "#6a4ce2")]
    font = esc(s.font)
    fmt = ('<a:fillStyleLst>' + '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>' * 3 + '</a:fillStyleLst><a:lnStyleLst>'
           + '<a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>' * 3 + '</a:lnStyleLst><a:effectStyleLst>'
           + '<a:effectStyle><a:effectLst/></a:effectStyle>' * 3 + '</a:effectStyleLst><a:bgFillStyleLst>' + '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>' * 3 + "</a:bgFillStyleLst>")
    theme = (HEAD + f'<a:theme xmlns:a="{A[1:-1]}" name="Office Elite"><a:themeElements><a:clrScheme name="{esc(s.theme)}">'
             + "".join(f'<a:{k}><a:srgbClr val="{v[1:].upper()}"/></a:{k}>' for k, v in names) + '</a:clrScheme><a:fontScheme name="Office Elite">'
             + "".join(f'<a:{k}Font><a:latin typeface="{font}"/><a:ea typeface=""/><a:cs typeface=""/></a:{k}Font>' for k in ("major", "minor"))
             + f'</a:fontScheme><a:fmtScheme name="Office Elite">{fmt}</a:fmtScheme></a:themeElements></a:theme>')
    tct = "application/vnd.openxmlformats-officedocument.theme+xml"
    w.add("ppt/theme/theme1.xml", theme, tct)
    master, layout = "ppt/slideMasters/slideMaster1.xml", "ppt/slideLayouts/slideLayout1.xml"
    cmap = 'bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"'
    tbox = dict(x=s.w * .06, y=s.h * .07, w=s.w * .88, h=s.h * .15)
    title_ph = (f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:spPr>{xfrm(tbox)}'
                '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr><p:txBody><a:bodyPr anchor="ctr"/><a:lstStyle/><a:p><a:endParaRPr lang="en-US"/></a:p></p:txBody></p:sp>')
    lid = w.rel(master, "slideLayout", layout)
    w.rel(master, "theme", "ppt/theme/theme1.xml")
    w.add(master, HEAD + f'<p:sldMaster {NS}><p:cSld>{grad}{tree(title_ph)}</p:cSld><p:clrMap {cmap}/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="{lid}"/></p:sldLayoutIdLst>'
          '<p:txStyles><p:titleStyle><a:lvl1pPr><a:defRPr sz="3400" b="1"/></a:lvl1pPr></p:titleStyle><p:bodyStyle><a:lvl1pPr><a:defRPr sz="2000"/></a:lvl1pPr></p:bodyStyle><p:otherStyle/></p:txStyles>'
          "</p:sldMaster>", CT + "slideMaster+xml")
    w.rel(layout, "slideMaster", master)
    w.add(layout, HEAD + f'<p:sldLayout {NS} type="titleOnly"><p:cSld name="Title Only">{tree(title_ph)}</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>', CT + "slideLayout+xml")
    mid = w.rel(main, "slideMaster", master)
    w.rel(main, "theme", "ppt/theme/theme1.xml")
    nid = ""
    if any(x["notes"] for x in s.slides):
        nm = "ppt/notesMasters/notesMaster1.xml"
        w.add("ppt/theme/theme2.xml", theme, tct)
        w.rel(nm, "theme", "ppt/theme/theme2.xml")
        w.add(nm, HEAD + f'<p:notesMaster {NS}><p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>{tree("")}</p:cSld><p:clrMap {cmap}/></p:notesMaster>', CT + "notesMaster+xml")
        nid = f'<p:notesMasterIdLst><p:notesMasterId r:id="{w.rel(main, "notesMaster", nm)}"/></p:notesMasterIdLst>'
    lst = ""
    for i, sl in enumerate(s.slides):
        part = f"ppt/slides/slide{i + 1}.xml"
        w.rel(part, "slideLayout", layout)
        used_title = False
        body = ""
        for n, o in enumerate(sl["objects"]):
            if o.get("role") == "title":
                if used_title:
                    o = {k: v for k, v in o.items() if k != "role"}
                used_title = True
            body += shape(o, n + 2, part)
        bg = f'<p:bg><p:bgPr>{solid(real(sl["bg"]))}<a:effectLst/></p:bgPr></p:bg>' if sl.get("bg") else ""
        fade = '<p:transition spd="fast"><p:fade/></p:transition>' if s.fade else ""
        w.add(part, HEAD + f'<p:sld {NS}><p:cSld>{bg}{tree(body)}</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>{fade}</p:sld>', CT + "slide+xml")
        lst += f'<p:sldId id="{256 + i}" r:id="{w.rel(main, "slide", part)}"/>'
        if sl["notes"]:
            np = f"ppt/notesSlides/notesSlide{i + 1}.xml"
            w.rel(np, "notesMaster", "ppt/notesMasters/notesMaster1.xml")
            w.rel(np, "slide", part)
            w.rel(part, "notesSlide", np)
            ps = "".join(f'<a:p><a:r><a:rPr lang="en-US"/><a:t>{esc(t)}</a:t></a:r></a:p>' if t else "<a:p/>" for t in sl["notes"].split("\n"))
            w.add(np, HEAD + f'<p:notes {NS}><p:cSld>{tree("<p:sp><p:nvSpPr><p:cNvPr id=\"3\" name=\"Notes\"/><p:cNvSpPr/><p:nvPr><p:ph type=\"body\" idx=\"1\"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>" + ps + "</p:txBody></p:sp>")}'
                  "</p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>", CT + "notesSlide+xml")
    w.add(main, HEAD + f'<p:presentation {NS}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="{mid}"/></p:sldMasterIdLst>{nid}<p:sldIdLst>{lst}</p:sldIdLst>'
          f'<p:sldSz cx="{E(s.w)}" cy="{E(s.h)}"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>', CT + "presentation.main+xml")
    w.rel("", "officeDocument", main)
    w.core_props(s.title)
    return w.bytes()


def losses(s):
    return []
