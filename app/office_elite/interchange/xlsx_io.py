"""Excel workbooks: read into the native model and write from it, charts included on export."""
import re

from .. import core
from .. import formula as fx
from ..charts import PALETTE
from ..numfmt import CODES, code_of
from ..sheet import Cell, Sheet, SheetSession, box_text
from ..textlayout import default_font
from .ooxml import A, HEAD, R, REL, S, Package, Writer, esc, hexcolor, theme_colors, tint

BUILTIN = {1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 5: '"$"#,##0;-"$"#,##0', 6: '"$"#,##0;[Red]-"$"#,##0', 7: '"$"#,##0.00;-"$"#,##0.00',
           8: '"$"#,##0.00;[Red]-"$"#,##0.00', 9: "0%", 10: "0.00%", 11: "0.00E+00", 14: "mm/dd/yyyy", 15: "d-mmm-yy", 16: "d-mmm",
           17: "mmm-yy", 18: "h:mm AM/PM", 19: "h:mm:ss AM/PM", 20: "hh:mm", 21: "hh:mm:ss", 22: "m/d/yyyy h:mm", 37: "#,##0;-#,##0",
           38: "#,##0;[Red]-#,##0", 39: "#,##0.00;-#,##0.00", 40: "#,##0.00;[Red]-#,##0.00", 41: "#,##0", 42: '"$"#,##0', 43: "#,##0.00",
           44: '"$"#,##0.00', 45: "mm:ss", 46: "[h]:mm:ss", 48: "0.00E+00", 49: "@"}
NATIVE = {c: k for k, c in CODES.items()}
INDEXED = ["000000", "ffffff", "ff0000", "00ff00", "0000ff", "ffff00", "ff00ff", "00ffff"]
UNKNOWN_PREFIX = re.compile(r"_xlfn\.|_xlws\.", re.I)
CHAR = 5.55          # points per Excel column-width unit at the default font


def _val(el, tag, attr="val"):
    x = el.find(S + tag) if el is not None else None
    return x.get(attr) if x is not None else None


class _Reader:
    def __init__(self, path):
        self.pkg = Package(path)
        self.note = self.pkg.report.add
        self.part = self.pkg.main("xl/workbook.xml")
        self.rels = self.pkg.rels(self.part)
        self.s = SheetSession()
        by = {}
        for t, target, _ in self.rels.values():
            by.setdefault(t, target)
        self.theme = theme_colors(self.pkg, by.get("theme"))
        self.strings = self._strings(by.get("sharedStrings"))
        self.xfs = self._styles(by.get("styles"))

    def _strings(self, part):
        out = []
        if part and self.pkg.has(part):
            rich = False
            for si in self.pkg.xml(part).findall(S + "si"):
                runs = si.findall(S + "r")
                rich |= len(runs) > 1
                out.append((si.findtext(S + "t") or "") + "".join(r.findtext(S + "t") or "" for r in runs))
            if rich:
                self.note("Text with several styles inside one cell now uses one style.")
        return out

    def color(self, el):
        if el is None:
            return None
        if el.get("rgb"):
            return hexcolor(el.get("rgb")[-6:])
        if el.get("theme"):
            order = ["lt1", "dk1", "lt2", "dk2"] + [f"accent{i}" for i in range(1, 7)]
            i = int(el.get("theme"))
            c = self.theme.get(order[i]) if i < len(order) else None
            t = float(el.get("tint", 0))
            if c and t:
                c = tint(c, [("lumMod", 1 + t)] if t < 0 else [("lumMod", 1 - t), ("lumOff", t)])
            return c
        i = int(el.get("indexed", 64))
        return "#" + INDEXED[i % 8] if i < 16 else None

    def _styles(self, part):
        if not part or not self.pkg.has(part):
            return [{}]
        root = self.pkg.xml(part)
        codes = dict(BUILTIN)
        for n in root.iter(S + "numFmt"):
            codes[int(n.get("numFmtId"))] = n.get("formatCode")
        fonts, fills, borders = [], [], []
        base = None
        for f in root.findall(f"{S}fonts/{S}font"):
            on = lambda t: f.find(S + t) is not None and f.find(S + t).get("val", "1") not in ("0", "false")
            d = {"b": on("b"), "i": on("i"), "u": f.find(S + "u") is not None, "color": self.color(f.find(S + "color")),
                 "size": float(_val(f, "sz") or 11), "font": _val(f, "name")}
            base = base or d
            fonts.append(d)
        for f in root.findall(f"{S}fills/{S}fill"):
            p = f.find(S + "patternFill")
            fills.append(self.color(p.find(S + "fgColor")) if p is not None and p.get("patternType") not in (None, "none", "gray125") else None)
        for b in root.findall(f"{S}borders/{S}border"):
            borders.append(sum(1 for x in b if x.get("style") not in (None, "none")) >= 2)
        self.base_size = base["size"] if base else 11
        out = []
        for xf in root.findall(f"{S}cellXfs/{S}xf"):
            st = {}
            f = fonts[int(xf.get("fontId", 0))] if fonts and int(xf.get("fontId", 0)) < len(fonts) else {}
            for k in ("b", "i", "u"):
                if f.get(k):
                    st[k] = True
            if f.get("color") and f["color"] != "#000000":
                st["color"] = f["color"]
            if f and f["size"] != self.base_size:
                st["size"] = round(f["size"] * 10 / self.base_size, 1)
            if f and base and f["font"] and f["font"] != base["font"]:
                st["font"] = f["font"]
            i = int(xf.get("fillId", 0))
            if i < len(fills) and fills[i]:
                st["bg"] = fills[i]
            i = int(xf.get("borderId", 0))
            if i < len(borders) and borders[i]:
                st["bd"] = True
            code = codes.get(int(xf.get("numFmtId", 0)))
            if code and code.lower() != "general":
                st["fmt"] = NATIVE.get(code, code)
            al = xf.find(S + "alignment")
            if al is not None:
                if al.get("horizontal") in ("left", "center", "right"):
                    st["align"] = al.get("horizontal")
                if al.get("wrapText") in ("1", "true"):
                    st["wrap"] = True
                if al.get("vertical") == "top":
                    st["va"] = "top"
            out.append(st)
        return out or [{}]

    def sheet(self, name, part, sheet):
        root = self.pkg.xml(part)
        fmt = root.find(S + "sheetFormatPr")
        for c in root.findall(f"{S}cols/{S}col"):
            a, b = int(c.get("min")), int(c.get("max"))
            w = 0.0 if c.get("hidden") in ("1", "true") else float(c.get("width", 9)) * CHAR
            if c.get("hidden") in ("1", "true"):
                self.note("Hidden columns are shown.")
                w = float(c.get("width", 0) or 9) * CHAR
            if b - a < 400:
                for k in range(a - 1, b):
                    sheet.colw[k] = round(max(8, w), 1)
        if fmt is not None and fmt.get("defaultColWidth"):
            w = float(fmt.get("defaultColWidth")) * CHAR
            for k in range(40):
                sheet.colw.setdefault(k, round(w, 1))
        shared = {}
        date1904 = self.date1904
        count = 0
        for row in root.findall(f"{S}sheetData/{S}row"):
            ri = int(row.get("r", 0)) - 1 if row.get("r") else None
            if ri is not None and row.get("customHeight") in ("1", "true") and row.get("ht"):
                sheet.rowh[ri] = round(float(row.get("ht")) * 1.2, 1)
            if row.get("hidden") in ("1", "true"):
                self.note("Rows that were hidden or filtered are shown.")
            ci = -1
            for c in row.findall(S + "c"):
                ref = c.get("r")
                if ref:
                    m = re.match(r"([A-Z]+)(\d+)", ref)
                    ci, ri = fx.col_index(m[1]), int(m[2]) - 1
                else:
                    ci += 1
                st = self.xfs[int(c.get("s", 0))] if int(c.get("s", 0)) < len(self.xfs) else {}
                t, v, f = c.get("t", "n"), c.findtext(S + "v"), c.find(S + "f")
                raw = None
                if t == "s" and v is not None:
                    raw = self.strings[int(v)] if int(v) < len(self.strings) else ""
                elif t == "inlineStr":
                    raw = "".join(x.text or "" for x in c.iter(S + "t"))
                elif t == "b":
                    raw = v == "1"
                elif t in ("str", "e", "d"):
                    raw = v
                elif v not in (None, ""):
                    raw = float(v)
                    if date1904 and st.get("fmt") and fx and __import__("re").search("[ymd]", code_of(st["fmt"])):
                        raw += 1462
                form = None
                if f is not None:
                    text = f.text
                    if f.get("t") == "shared":
                        si = f.get("si")
                        if text:
                            shared[si] = (ri, ci, text)
                        elif si in shared:
                            r0, c0, base = shared[si]
                            text = fx.shift_copy("=" + base, ri - r0, ci - c0)[1:]
                    elif f.get("t") == "array":
                        self.note("Array formulas were brought in as ordinary formulas; check their results.")
                    elif f.get("t") == "dataTable":
                        text = None
                    if text:
                        form = self.formula(text, sheet.name, ri, ci, raw)
                if raw is None and not form and not st:
                    continue
                sheet.cells[(ri, ci)] = Cell(None if form else raw, dict(st), form)
                count += 1
                if count > 3_000_000:
                    raise core.OfficeError("This workbook has more than three million cells, which is more than Office Elite opens.")
        if root.find(f"{S}mergeCells/{S}mergeCell") is not None:
            self.note("Merged cells were split; their content is in the top-left cell.")
        if root.find(S + "conditionalFormatting") is not None:
            self.note("Conditional formatting was left out.")
        if root.find(f"{S}dataValidations") is not None:
            self.note("Drop-down lists and other data validation were left out.")
        pane = root.find(f"{S}sheetViews/{S}sheetView/{S}pane")
        if pane is not None and pane.get("state") in ("frozen", "frozenSplit"):
            sheet.freeze = (int(float(pane.get("ySplit", 0))), int(float(pane.get("xSplit", 0))))
        af = root.find(S + "autoFilter")
        if af is not None and ":" in af.get("ref", ""):
            try:
                sheet.filter = {"box": list(fx.tokenize(af.get("ref"))[0][1].box()), "hide": {}}
                if af.find(S + "filterColumn") is not None:
                    self.note("Filters start switched off, so every row shows.")
            except (fx.SyntaxProblem, AttributeError):
                pass
        rels = self.pkg.rels(part)
        for t, target, _ in rels.values():
            if t == "drawing" and self.pkg.has(target):
                d = self.pkg.xml(target)
                if any(x.tag.endswith("}graphicFrame") for x in d.iter()):
                    self._charts(sheet, target)
                if d.find(f".//{A}blip") is not None:
                    self.note("Pictures on sheets were left out.")
            elif t in ("comments", "threadedComment"):
                self.note("Cell comments were left out.")
            elif t == "pivotTable":
                self.note("Pivot tables were brought in as plain values.")
            elif t == "table":
                self.note("Excel tables were brought in as ordinary cells.")

    def _charts(self, sheet, part):
        """Simple charts whose series sit side by side in one block become native charts."""
        C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
        X = "{http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing}"
        rels = self.pkg.rels(part)
        for anchor in self.pkg.xml(part):
            ref = anchor.find(f".//{C}chart")
            r = rels.get(ref.get(R + "id")) if ref is not None else None
            if not r or not self.pkg.has(r[1]):
                continue
            root = self.pkg.xml(r[1])
            kinds = {"barChart": "column", "lineChart": "line", "areaChart": "area", "pieChart": "pie", "scatterChart": "scatter"}
            plot = next((e for e in root.iter() if e.tag.partition("}")[2] in kinds), None)
            try:
                kind = kinds[plot.tag.partition("}")[2]]
                if kind == "column" and plot.find(C + "barDir") is not None and plot.find(C + "barDir").get("val") == "bar":
                    kind = "bar"
                boxes, names, cat = [], 0, None
                for ser in plot.findall(C + "ser"):
                    v = fx.tokenize((ser.findtext(f"{C}val/{C}numRef/{C}f") or ser.findtext(f"{C}yVal/{C}numRef/{C}f")).strip())[0][1]
                    boxes.append(v)
                    names += ser.find(f"{C}tx/{C}strRef") is not None
                    q = next((ser.findtext(f"{C}{a}/{C}{b}/{C}f") for a in ("cat", "xVal") for b in ("strRef", "numRef") if ser.findtext(f"{C}{a}/{C}{b}/{C}f")), None)
                    cat = cat or (fx.tokenize(q.strip())[0][1] if q else None)
                b = [x.box() for x in boxes]
                if not b or any(x[1] != x[3] or x[0] != b[0][0] or x[2] != b[0][2] or x[1] != b[0][1] + i for i, x in enumerate(b)):
                    raise ValueError
                lab = cat is not None and cat.box()[1] == b[0][1] - 1
                top = b[0][0] - (1 if names else 0)
                rng = fx.sheet_prefix(boxes[0].sheet or sheet.name) + box_text((top, b[0][1] - (1 if lab else 0), b[0][2], b[-1][3]))
            except (AttributeError, ValueError, TypeError, KeyError, IndexError, fx.SyntaxProblem):
                self.note("A chart that Office Elite cannot rebuild was left out.")
                continue
            sheet.touch_geometry()
            at = []
            for tag in ("from", "to"):
                p = anchor.find(X + tag)
                at.append((sheet.col_x(int(p.findtext(X + "col"))), sheet.row_y(int(p.findtext(X + "row")))) if p is not None else None)
            x, y = at[0] or (20, 20)
            w, h = (max(160, at[1][0] - x), max(110, at[1][1] - y)) if at[1] else (380, 230)
            t = root.find(f"{C}chart/{C}title")
            title = "".join(q.text or "" for q in t.iter(A + "t")) if t is not None else ""
            sheet.charts.append({"id": core.new_id(), "type": kind, "title": title, "range": rng, "header": bool(names), "labels": lab,
                                 "x": x, "y": y, "w": w, "h": h})

    def formula(self, text, home, r, c, cached):
        text = UNKNOWN_PREFIX.sub("", text)
        f = "=" + text
        why = None
        try:
            ast = fx.parse(f)
        except (fx.SyntaxProblem, RecursionError):
            why = "links to another file" if "[" in text else "syntax"
        else:
            bad = _unknown(ast)
            if bad:
                why = bad
        if why is None:
            return f
        if cached is None and why not in ("links to another file", "syntax"):
            self.note(f"Formulas using {why} are not supported and show #NAME?.")
            return f
        if why == "links to another file":
            self.note("Formulas that link to other files were replaced by their last values.")
        elif why == "syntax":
            self.note("Some formulas could not be read and were replaced by their last values.")
        else:
            self.note(f"Formulas using {why} are not supported and were replaced by their last values.")
        return None

    def read(self):
        root = self.pkg.xml(self.part)
        pr = root.find(S + "workbookPr")
        self.date1904 = pr is not None and pr.get("date1904") in ("1", "true")
        entries = []
        for sh in root.findall(f"{S}sheets/{S}sheet"):
            r = self.rels.get(sh.get(R + "id"))
            if not r or not self.pkg.has(r[1]) or r[0] != "worksheet":
                self.note("Chart sheets or macro sheets were left out.")
                continue
            if sh.get("state") in ("hidden", "veryHidden"):
                self.note("Hidden sheets are shown.")
            entries.append((sh.get("name"), r[1]))
        if not entries:
            raise core.OfficeError("This workbook has no readable sheets.")
        self.s.sheets = [Sheet(n) for n, _ in entries]
        for (n, part), sheet in zip(entries, self.s.sheets):
            self.sheet(n, part, sheet)
        self._names(root)
        v = root.find(f"{S}bookViews/{S}workbookView")
        if v is not None:
            self.s.active = min(len(self.s.sheets) - 1, int(v.get("activeTab", 0)))
        self.s.rebuild()
        self.s.report = sorted(self.pkg.report)
        self.pkg.zip.close()
        return self.s

    def _names(self, root):
        """Named ranges are written out as the ranges they stand for."""
        names = {}
        for d in root.findall(f"{S}definedNames/{S}definedName"):
            t = (d.text or "").strip()
            if d.get("name", "").startswith("_xlnm.") or d.get("hidden") == "1":
                continue
            try:
                toks = fx.tokenize(t)
                if len(toks) == 1 and toks[0][0] in ("ref", "num"):
                    names[d.get("name").lower()] = t
            except fx.SyntaxProblem:
                pass
        if not names:
            return
        for sh in self.s.sheets:
            for k, x in list(sh.cells.items()):
                if x.f:
                    toks = fx.tokenize(x.f[1:])
                    if any(a == "name" and b.lower() in names for a, b in toks):
                        out = "".join(b.text() if a == "ref" else names.get(b.lower(), b) if a == "name" else b for a, b in toks)
                        sh.cells[k] = Cell(None, x.style, "=" + out)
        self.note("Named ranges were replaced by the cells they stand for.")


def _unknown(ast):
    """First function name this program does not have, or None."""
    stack = [ast]
    while stack:
        n = stack.pop()
        if n[0] == "call":
            if n[1] not in fx.FUNCS and n[1] not in fx.LAZY:
                return n[1]
            stack.extend(n[2])
        elif n[0] in ("bin", "neg", "pct"):
            stack.extend(x for x in n[1:] if isinstance(x, tuple))
    return None


def read(path):
    return _Reader(path).read()


# ---------------------------------------------------------------- writing

CT = "application/vnd.openxmlformats-officedocument.spreadsheetml."
NEWER = {"CONCAT", "TEXTJOIN", "IFS", "XLOOKUP", "STDEV.S", "STDEV.P", "VAR.S", "XOR", "IFNA", "DAYS"}


def _export_formula(f):
    """Excel stores newer functions with a prefix."""
    out = []
    toks = fx.tokenize(f[1:])
    for i, (k, v) in enumerate(toks):
        if k == "ref":
            out.append(v.text())
        elif k == "name" and v.upper() in NEWER and i + 1 < len(toks) and toks[i + 1] == ("op", "("):
            out.append("_xlfn." + v.upper())
        elif k == "op" and v == ";":
            out.append(",")
        else:
            out.append(v)
    return "".join(out)


class _Styles:
    def __init__(self, font):
        self.fonts = [f'<font><sz val="10"/><color rgb="FF000000"/><name val="{esc(font)}"/></font>']
        self.fills = ['<fill><patternFill patternType="none"/></fill>', '<fill><patternFill patternType="gray125"/></fill>']
        self.codes, self.xfs, self.base = {}, ['<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'], font
        self.seen = {}

    @staticmethod
    def _index(lst, x):
        if x not in lst:
            lst.append(x)
        return lst.index(x)

    def get(self, st):
        key = repr(sorted(st.items()))
        if key in self.seen:
            return self.seen[key]
        font = self._index(self.fonts, "<font>" + "".join(f"<{k}/>" for k in "biu" if st.get(k)) + f'<sz val="{st.get("size", 10):g}"/>'
                           f'<color rgb="FF{st.get("color", "#000000").lstrip("#").upper()}"/><name val="{esc(st.get("font") or self.base)}"/></font>')
        fill = 0
        if st.get("bg"):
            fill = self._index(self.fills, f'<fill><patternFill patternType="solid"><fgColor rgb="FF{st["bg"].lstrip("#").upper()}"/></patternFill></fill>')
        code = code_of(st.get("fmt"))
        num = 0 if code == "General" else 49 if code == "@" else self.codes.setdefault(code, 164 + len(self.codes))
        al = "".join(f' {a}="{v}"' for a, v in (("horizontal", st.get("align")), ("vertical", "top" if st.get("va") == "top" else "center"),
                                                ("wrapText", "1" if st.get("wrap") else None)) if v)
        self.xfs.append(f'<xf numFmtId="{num}" fontId="{font}" fillId="{fill}" borderId="{1 if st.get("bd") else 0}" xfId="0" applyNumberFormat="1" '
                        f'applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment{al}/></xf>')
        self.seen[key] = len(self.xfs) - 1
        return self.seen[key]

    def xml(self):
        side = "".join(f'<{e} style="thin"><color rgb="FF333D47"/></{e}>' for e in ("left", "right", "top", "bottom"))
        many = lambda t, x: f'<{t} count="{len(x)}">{"".join(x)}</{t}>'
        nf = many("numFmts", [f'<numFmt numFmtId="{i}" formatCode="{esc(c)}"/>' for c, i in self.codes.items()]) if self.codes else ""
        return (HEAD + f'<styleSheet xmlns="{S[1:-1]}">{nf}{many("fonts", self.fonts)}{many("fills", self.fills)}'
                f'<borders count="2"><border/><border>{side}</border></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>{many("cellXfs", self.xfs)}'
                '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def write(s):
    w, wb = Writer(), "xl/workbook.xml"
    styles = _Styles(default_font())
    sheets = ""
    n_chart = 0
    for i, sh in enumerate(s.sheets):
        part = f"xl/worksheets/sheet{i + 1}.xml"
        rows = {}
        for (r, c), x in sh.cells.items():
            rows.setdefault(r, []).append((c, x))
        for r in list(sh.rowh) + list(sh.auto):
            rows.setdefault(r, [])
        body = []
        for r in sorted(rows):
            h = sh.rowh.get(r, sh.auto.get(r))
            at = f' ht="{h / 1.2:.2f}" customHeight="1"' if h else ""
            if r in sh.hidden:
                at += ' hidden="1"'
            line = f'<row r="{r + 1}"{at}>'
            for c, x in sorted(rows[r], key=lambda t: t[0]):
                ref = fx.addr(r, c)
                st = f' s="{styles.get(x.style)}"' if x.style else ""
                v = sh.value(r, c)
                f = ""
                if x.f:
                    try:
                        f = f"<f>{esc(_export_formula(x.f))}</f>"
                    except fx.SyntaxProblem:
                        v = x.f                      # keep what was typed, as text
                if v is None:
                    line += f'<c r="{ref}"{st}>{f}</c>' if f else f'<c r="{ref}"{st}/>'
                elif isinstance(v, bool):
                    line += f'<c r="{ref}"{st} t="b">{f}<v>{int(v)}</v></c>'
                elif isinstance(v, float):
                    line += f'<c r="{ref}"{st}>{f}<v>{int(v) if v.is_integer() and abs(v) < 1e15 else repr(v)}</v></c>'
                elif isinstance(v, fx.Err):
                    code = v.code if v.code in ("#DIV/0!", "#NAME?", "#REF!", "#VALUE!", "#N/A", "#NUM!") else "#VALUE!"
                    line += f'<c r="{ref}"{st} t="e">{f}<v>{esc(code)}</v></c>'
                elif f:
                    line += f'<c r="{ref}"{st} t="str">{f}<v>{esc(v)}</v></c>'
                else:
                    line += f'<c r="{ref}"{st} t="inlineStr"><is><t xml:space="preserve">{esc(v)}</t></is></c>'
            body.append(line + "</row>")
        fr, fc = sh.freeze
        pane = ""
        if fr or fc:
            which = "bottomRight" if fr and fc else "bottomLeft" if fr else "topRight"
            pane = (f'<pane{f" xSplit=\"{fc}\"" if fc else ""}{f" ySplit=\"{fr}\"" if fr else ""} topLeftCell="{fx.addr(fr, fc)}" activePane="{which}" state="frozen"/>'
                    f'<selection pane="{which}"/>')
        cols = "".join(f'<col min="{c + 1}" max="{c + 1}" width="{v / CHAR:.3f}" customWidth="1"/>' for c, v in sorted(sh.colw.items()))
        flt = ""
        if sh.filter:
            b = sh.filter["box"]
            inner = ""
            for c, off in sorted(sh.filter["hide"].items()):
                on = sorted({s.shown(sh, r, c) for r in range(b[0] + 1, b[2] + 1)} - set(off))
                inner += (f'<filterColumn colId="{c - b[1]}"><filters{" blank=\"1\"" if "" in on else ""}>' + "".join(f'<filter val="{esc(t)}"/>' for t in on if t)
                          + "</filters></filterColumn>")
            flt = f'<autoFilter ref="{box_text(b)}">{inner}</autoFilter>'
        draw = ""
        if sh.charts:
            dpart = f"xl/drawings/drawing{i + 1}.xml"
            frames = ""
            for ch in sh.charts:
                got = _chart_xml(s, sh, ch)
                if not got:
                    continue
                n_chart += 1
                cpart = f"xl/charts/chart{n_chart}.xml"
                w.add(cpart, got, "application/vnd.openxmlformats-officedocument.drawingml.chart+xml")
                rid = w.rel(dpart, "chart", cpart)

                def mark(tag, x, y):
                    c, r = sh.col_at(x), sh.row_at(y)
                    return (f"<xdr:{tag}><xdr:col>{c}</xdr:col><xdr:colOff>{round((x - sh.col_x(c)) * 12700)}</xdr:colOff><xdr:row>{r}</xdr:row>"
                            f"<xdr:rowOff>{round((y - sh.row_y(r)) * 12700 / 1.2)}</xdr:rowOff></xdr:{tag}>")
                frames += (f'<xdr:twoCellAnchor>{mark("from", ch["x"], ch["y"])}{mark("to", ch["x"] + ch["w"], ch["y"] + ch["h"])}<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr>'
                           f'<xdr:cNvPr id="{n_chart + 1}" name="Chart {n_chart}"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" y="0"/>'
                           '<a:ext cx="0" cy="0"/></xdr:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
                           f'<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" r:id="{rid}"/></a:graphicData></a:graphic></xdr:graphicFrame>'
                           "<xdr:clientData/></xdr:twoCellAnchor>")
            if frames:
                w.add(dpart, HEAD + '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
                      f'xmlns:a="{A[1:-1]}" xmlns:r="{REL}">{frames}</xdr:wsDr>', "application/vnd.openxmlformats-officedocument.drawing+xml")
                draw = f'<drawing r:id="{w.rel(part, "drawing", dpart)}"/>'
        paper = {"Letter": 1, "Legal": 5, "A4": 9, "A5": 11, "Tabloid": 3}.get(s.setup["paper"], 1)
        fit = '<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>' if s.setup.get("fit") else ""
        w.add(part, HEAD + f'<worksheet xmlns="{S[1:-1]}" xmlns:r="{REL}">{fit}<sheetViews><sheetView workbookViewId="0"{" tabSelected=\"1\"" if i == s.active else ""}>'
              f'{pane}</sheetView></sheetViews><sheetFormatPr defaultRowHeight="15" defaultColWidth="{66 / CHAR:.2f}"/>'
              + (f"<cols>{cols}</cols>" if cols else "") + f'<sheetData>{"".join(body)}</sheetData>{flt}'
              f'<printOptions{" gridLines=\"1\"" if s.setup.get("grid") else ""}/><pageMargins left="0.55" right="0.55" top="0.55" bottom="0.75" header="0.3" footer="0.3"/>'
              f'<pageSetup paperSize="{paper}" orientation="{"landscape" if s.setup.get("landscape") else "portrait"}"{" fitToHeight=\"0\"" if fit else ""}/>{draw}</worksheet>',
              CT + "worksheet+xml")
        sheets += f'<sheet name="{esc(sh.name)}" sheetId="{i + 1}" r:id="{w.rel(wb, "worksheet", part)}"/>'
    names = "".join(f'<definedName name="_xlnm._FilterDatabase" localSheetId="{i}" hidden="1">{esc(fx.sheet_prefix(sh.name))}'
                    f'{esc(re.sub(r"([A-Z]+)([0-9]+)", r"$\1$\2", box_text(sh.filter["box"])))}</definedName>' for i, sh in enumerate(s.sheets) if sh.filter)
    w.add(wb, HEAD + f'<workbook xmlns="{S[1:-1]}" xmlns:r="{REL}"><bookViews><workbookView activeTab="{s.active}"/></bookViews><sheets>{sheets}</sheets>'
          + (f"<definedNames>{names}</definedNames>" if names else "") + '<calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>', CT + "sheet.main+xml")
    w.rel("", "officeDocument", wb)
    w.add("xl/styles.xml", styles.xml(), CT + "styles+xml")
    w.rel(wb, "styles", "xl/styles.xml")
    w.core_props(s.title)
    return w.bytes()


def _chart_xml(s, home, ch):
    """One chart part, or None when its range is gone."""
    try:
        sid, (r1, c1, r2, c2) = s.resolve(home, ch["range"])
    except (ValueError, KeyError, fx.SyntaxProblem):
        return None
    sh = s.by_id(sid)
    r2, c2 = min(r2, s.last_row(sid)), min(c2, s.last_col(sid))
    pre = fx.sheet_prefix(sh.name)
    ab = lambda a, b, c, d: esc(f"{pre}${fx.col_name(b)}${a + 1}:${fx.col_name(d)}${c + 1}")
    top = r1 + (1 if ch["header"] else 0)
    left = c1 + (1 if ch["labels"] else 0)
    if top > r2 or left > c2:
        return None
    data = s.chart_data(home, ch)
    kind = ch["type"]

    def nums(tag, c):
        pts = "".join(f'<c:pt idx="{i}"><c:v>{v!r}</c:v></c:pt>' for i, r in enumerate(range(top, r2 + 1))
                      for v in [sh.value(r, c)] if isinstance(v, float))
        return f"<c:{tag}><c:numRef><c:f>{ab(top, c, r2, c)}</c:f><c:numCache><c:formatCode>General</c:formatCode><c:ptCount val=\"{r2 - top + 1}\"/>{pts}</c:numCache></c:numRef></c:{tag}>"
    ser = ""
    for k, c in enumerate(range(left, c2 + 1 if kind != "pie" else left + 1)):
        col = PALETTE[k % 8].lstrip("#").upper()
        name = ""
        if ch["header"]:
            name = (f'<c:tx><c:strRef><c:f>{esc(pre)}${fx.col_name(c)}${r1 + 1}</c:f><c:strCache><c:ptCount val="1"/><c:pt idx="0"><c:v>{esc(s.shown(sh, r1, c))}</c:v></c:pt>'
                    "</c:strCache></c:strRef></c:tx>")
        fill = f'<a:solidFill><a:srgbClr val="{col}"/></a:solidFill>'
        look = (f'<c:spPr><a:ln w="25400">{fill}</a:ln></c:spPr>' if kind == "line" else
                '<c:spPr><a:ln w="19050"><a:noFill/></a:ln></c:spPr>' if kind == "scatter" else "" if kind == "pie" else f"<c:spPr>{fill}</c:spPr>")
        pts = "".join(f'<c:dPt><c:idx val="{i}"/><c:spPr><a:solidFill><a:srgbClr val="{PALETTE[i % 8].lstrip("#").upper()}"/></a:solidFill></c:spPr></c:dPt>'
                      for i in range(min(8, r2 - top + 1))) if kind == "pie" else ""
        cat = ""
        if ch["labels"]:
            if kind == "scatter":
                cat = nums("xVal", c1)
            else:
                lp = "".join(f'<c:pt idx="{i}"><c:v>{esc(s.shown(sh, r, c1))}</c:v></c:pt>' for i, r in enumerate(range(top, r2 + 1)))
                cat = f'<c:cat><c:strRef><c:f>{ab(top, c1, r2, c1)}</c:f><c:strCache><c:ptCount val="{r2 - top + 1}"/>{lp}</c:strCache></c:strRef></c:cat>'
        mark = (f'<c:marker><c:symbol val="circle"/><c:size val="6"/><c:spPr>{fill}</c:spPr></c:marker>' if kind in ("line", "scatter") else
                '<c:invertIfNegative val="0"/>' if kind in ("column", "bar") else "")
        ser += f'<c:ser><c:idx val="{k}"/><c:order val="{k}"/>{name}{look}{mark}{pts}{cat}{nums("yVal" if kind == "scatter" else "val", c)}' + (
            '<c:smooth val="0"/>' if kind in ("line", "scatter") else "") + "</c:ser>"
    ids = '<c:axId val="111"/><c:axId val="112"/>'
    plot = {"column": f'<c:barChart><c:barDir val="col"/><c:grouping val="clustered"/><c:varyColors val="0"/>{ser}<c:gapWidth val="50"/>{ids}</c:barChart>',
            "bar": f'<c:barChart><c:barDir val="bar"/><c:grouping val="clustered"/><c:varyColors val="0"/>{ser}<c:gapWidth val="50"/>{ids}</c:barChart>',
            "line": f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{ser}<c:marker val="1"/>{ids}</c:lineChart>',
            "area": f'<c:areaChart><c:grouping val="standard"/><c:varyColors val="0"/>{ser}{ids}</c:areaChart>',
            "scatter": f'<c:scatterChart><c:scatterStyle val="lineMarker"/><c:varyColors val="0"/>{ser}{ids}</c:scatterChart>',
            "pie": f'<c:pieChart><c:varyColors val="1"/>{ser}<c:firstSliceAng val="0"/></c:pieChart>'}[kind]
    if kind != "pie":
        flip = kind == "bar"
        grid = '<c:majorGridlines><c:spPr><a:ln w="6350"><a:solidFill><a:srgbClr val="DDE1E5"/></a:solidFill></a:ln></c:spPr></c:majorGridlines>'
        ax = lambda tag, i, j, pos, g: (f'<c:{tag}><c:axId val="{i}"/><c:scaling><c:orientation val="{"maxMin" if flip and tag == "catAx" else "minMax"}"/></c:scaling>'
                                        f'<c:delete val="0"/><c:axPos val="{pos}"/>{g}<c:numFmt formatCode="General" sourceLinked="0"/><c:tickLblPos val="low"/><c:crossAx val="{j}"/></c:{tag}>')
        plot += ax("valAx" if kind == "scatter" else "catAx", 111, 112, "l" if flip else "b", "") + ax("valAx", 112, 111, "b" if flip else "l", grid)
    title = (f'<c:title><c:tx><c:rich><a:bodyPr/><a:p><a:pPr><a:defRPr sz="1200" b="1"/></a:pPr><a:r><a:rPr lang="en-US" sz="1200" b="1"/><a:t>{esc(ch["title"])}</a:t></a:r></a:p></c:rich></c:tx>'
             '<c:overlay val="0"/></c:title>' if ch.get("title") else "")
    legend = '<c:legend><c:legendPos val="b"/><c:overlay val="0"/></c:legend>' if kind == "pie" or len(data["series"]) > 1 else ""
    return (HEAD + f'<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" xmlns:a="{A[1:-1]}" xmlns:r="{REL}"><c:roundedCorners val="0"/><c:chart>{title}'
            f'<c:autoTitleDeleted val="{0 if title else 1}"/><c:plotArea><c:layout/>{plot}</c:plotArea>{legend}<c:plotVisOnly val="1"/></c:chart></c:chartSpace>')


def losses(s):
    out = []
    if any(isinstance(v, fx.Err) and v == fx.CIRC for sh in s.sheets for v in sh.vals.values()):
        out.append("Circular references are kept as formulas; Excel will warn about them.")
    if any(len(sh.name) > 31 for sh in s.sheets):
        out.append("Sheet names over 31 characters are not allowed in Excel.")
    return out
