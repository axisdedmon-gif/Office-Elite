"""Pieces shared by the DOCX, XLSX and PPTX readers and writers. Standard library XML only."""
import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape as _esc

from .. import core

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
STRICT = {"http://purl.oclc.org/ooxml/wordprocessingml/main": W, "http://purl.oclc.org/ooxml/drawingml/main": A,
          "http://purl.oclc.org/ooxml/presentationml/main": P, "http://purl.oclc.org/ooxml/spreadsheetml/main": S,
          "http://purl.oclc.org/ooxml/officeDocument/relationships": R,
          "http://purl.oclc.org/ooxml/drawingml/wordprocessingDrawing": WP}
EMU = 12700
MIME = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "bmp": "image/bmp", "tiff": "image/tiff", "webp": "image/webp",
        "svg": "image/svg+xml"}


def esc(s):
    """Escape text for XML and drop characters XML cannot hold."""
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", str(s))
    return _esc(s, {'"': "&quot;"})


class Package:
    """Reader for an Open Packaging container."""

    def __init__(self, path):
        self.zip = core.SafeZip(path)
        self.report = set()
        if any("vbaProject" in n for n in self.zip.names):
            self.report.add("Macros were left out and never run.")
        if any("/embeddings/" in n or "/activeX/" in n for n in self.zip.names):
            self.report.add("Embedded objects were left out.")

    @property
    def ours(self):
        """True for a file Office Elite wrote itself."""
        try:
            return b"<Application>Office Elite</Application>" in self.zip.read("docProps/app.xml")
        except core.OfficeError:
            return False

    def extras(self, rels):
        """What Office Elite adds for itself: facts with no place of their own in the format."""
        import json
        for t, target, ext in rels.values():
            if t == "customXml" and not ext and self.has(target):
                root = self.xml(target)
                if root.tag == "{urn:office-elite:1}data":
                    try:
                        d = json.loads(root.text or "{}")
                        return d if isinstance(d, dict) else {}
                    except ValueError:
                        return {}
        return {}

    def xml(self, name):
        data = self.zip.read(name)
        if b"<!DOCTYPE" in data[:2000] or b"<!ENTITY" in data:
            raise core.OfficeError("This file contains XML declarations that are not allowed in Office files.")
        try:
            root = ET.fromstring(data)
        except ET.ParseError as e:
            raise core.OfficeError(f"This file is damaged: {name} could not be read.") from e
        ns = root.tag[1:].partition("}")[0] if root.tag[0] == "{" else ""
        if ns in STRICT:                       # ISO strict files use other namespace names
            for el in root.iter():
                u, _, t = el.tag[1:].partition("}")
                if u in STRICT:
                    el.tag = STRICT[u] + t
                for k in list(el.attrib):
                    if k[0] == "{" and k[1:].partition("}")[0] in STRICT:
                        el.attrib[STRICT[k[1:].partition("}")[0]] + k.partition("}")[2]] = el.attrib.pop(k)
        return root

    def has(self, name):
        return name in self.zip.names

    def rels(self, part):
        """{id: (type suffix, target part or URL, external)}"""
        d, f = posixpath.split(part)
        name = posixpath.join(d, "_rels", f + ".rels")
        out = {}
        if self.has(name):
            for r in self.xml(name):
                t = r.get("Target", "")
                ext = r.get("TargetMode") == "External"
                out[r.get("Id")] = (r.get("Type", "").rsplit("/", 1)[-1],
                                    t if ext else posixpath.normpath(posixpath.join(d, t)) if not t.startswith("/") else t[1:], ext)
        return out

    def main(self, default):
        for t, target, _ in self.rels("").values():
            if t == "officeDocument" and self.has(target):
                return target
        return default

    def picture(self, rels, rid, session, what="A picture"):
        """Embed a related image into the session. Returns (key, width, height in px) or None."""
        from ..textlayout import GLib, load_pixbuf
        r = rels.get(rid)
        if not r or r[2] or not self.has(r[1]):
            self.report.add(f"{what} that is linked, not embedded, was left out.")
            return None
        data = self.zip.read(r[1])
        try:
            key = session.media.add(data)
            pb = load_pixbuf(data)
            return key, pb.get_width(), pb.get_height()
        except (core.OfficeError, GLib.Error):
            self.report.add(f"{what} in a format Office Elite cannot read (such as EMF or WMF) was left out.")
            return None


class Writer:
    """Builds a package: parts, content types and relationships."""

    def __init__(self):
        self.parts, self.types, self.rels, self.media = {}, {}, {}, {}

    def add(self, name, data, ctype=None):
        self.parts[name] = data.encode("utf-8") if isinstance(data, str) else data
        if ctype:
            self.types[name] = ctype

    def rel(self, part, kind, target, external=False):
        lst = self.rels.setdefault(part, [])
        for i, x in enumerate(lst):
            if x[1:] == (kind, target, external):
                return x[0]
        rid = f"rId{len(lst) + 1}"
        lst.append((rid, kind, target, external))
        return rid

    def picture(self, session, key, folder):
        """Store an embedded picture once. WebP and SVG become PNG, which every Office program reads."""
        if key not in self.media:
            data, ext = session.media.get(key), key.rsplit(".", 1)[1]
            if ext in ("webp", "svg", "bmp", "tiff"):
                from ..textlayout import load_pixbuf
                ok, png = load_pixbuf(data).save_to_bufferv("png", [], [])
                data, ext = bytes(png), "png"
            name = f"{folder}/media/image{len(self.media) + 1}.{'jpeg' if ext == 'jpg' else ext}"
            self.parts[name] = data
            self.media[key] = name
        return self.media[key]

    def bytes(self):
        out = io.BytesIO()
        exts = {"rels": "application/vnd.openxmlformats-package.relationships+xml", "xml": "application/xml", "jpeg": "image/jpeg"}
        for n in self.media.values():
            e = n.rsplit(".", 1)[1]
            exts[e] = MIME.get(e, "image/jpeg")
        ct = HEAD + f'<Types xmlns="{PKG}/content-types">' + "".join(
            f'<Default Extension="{e}" ContentType="{t}"/>' for e, t in exts.items()) + "".join(
            f'<Override PartName="/{n}" ContentType="{t}"/>' for n, t in self.types.items()) + "</Types>"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", ct)
            for part, lst in self.rels.items():
                d, f = posixpath.split(part)
                body = "".join(
                    f'<Relationship Id="{i}" Type="{k if ":" in k else REL + "/" + k}" Target="{esc(t if x or not part else posixpath.relpath(t, d or "."))}"'
                    + (' TargetMode="External"' if x else "") + "/>" for i, k, t, x in lst)
                z.writestr(posixpath.join(d, "_rels", f + ".rels"), HEAD + f'<Relationships xmlns="{PKG}/relationships">{body}</Relationships>')
            for n, d in self.parts.items():
                z.writestr(n, d)
        return out.getvalue()

    def core_props(self, title):
        import datetime
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.add("docProps/core.xml", HEAD + f'<cp:coreProperties xmlns:cp="{PKG}/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
                 'xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                 f'<dc:title>{esc(title)}</dc:title><dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created></cp:coreProperties>',
                 "application/vnd.openxmlformats-package.core-properties+xml")
        self.rel("", PKG + "/relationships/metadata/core-properties", "docProps/core.xml")
        self.add("docProps/app.xml", HEAD + '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
                 "<Application>Office Elite</Application></Properties>", "application/vnd.openxmlformats-officedocument.extended-properties+xml")
        self.rel("", "extended-properties", "docProps/app.xml")

    def extras(self, part, data):
        """Store small facts beside the document. Never its text, so nothing deleted elsewhere can linger here."""
        import json
        self.add("customXml/item1.xml", HEAD + f'<oe:data xmlns:oe="urn:office-elite:1">{esc(json.dumps(data, ensure_ascii=False))}</oe:data>')
        self.add("customXml/itemProps1.xml", HEAD + '<ds:datastoreItem ds:itemID="{6B1D3E52-0E11-4C55-9A21-0FF1CEE117E0}" '
                 'xmlns:ds="http://schemas.openxmlformats.org/officeDocument/2006/customXml"/>', "application/vnd.openxmlformats-officedocument.customXmlProperties+xml")
        self.rel("customXml/item1.xml", "customXmlProps", "customXml/itemProps1.xml")
        self.rel(part, "customXml", "customXml/item1.xml")


def hexcolor(s):
    return "#" + s.lower() if s and re.fullmatch(r"[0-9A-Fa-f]{6}", s) else None


def theme_colors(pkg, part):
    """{'dk1': '#...', 'accent1': ...} plus fonts under 'major' and 'minor'."""
    out = {}
    if not part or not pkg.has(part):
        return out
    root = pkg.xml(part)
    sch = root.find(f".//{A}clrScheme")
    for el in sch if sch is not None else []:
        c = el[0] if len(el) else None
        if c is not None:
            out[el.tag.partition("}")[2]] = hexcolor(c.get("lastClr") or c.get("val"))
    for k in ("major", "minor"):
        f = root.find(f".//{A}{k}Font/{A}latin")
        if f is not None and f.get("typeface"):
            out[k] = f.get("typeface")
    return out


def tint(color, mods):
    """Apply lumMod, lumOff, shade and tint fractions to a hex color."""
    import colorsys
    r, g, b = (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    for k, v in mods:
        if k in ("lumMod", "lumOff"):
            h, l, s = colorsys.rgb_to_hls(r, g, b)
            l = l * v if k == "lumMod" else l + v
            r, g, b = colorsys.hls_to_rgb(h, min(1, max(0, l)), s)
        elif k == "shade":
            r, g, b = r * v, g * v, b * v
        elif k == "tint":
            r, g, b = (1 - (1 - c) * v for c in (r, g, b))
    return "#%02x%02x%02x" % tuple(round(min(1, max(0, c)) * 255) for c in (r, g, b))
