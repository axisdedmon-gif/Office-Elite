"""File routing: decide what a file is from its contents, then hand it to the right reader."""
import os
import zipfile
from pathlib import Path

from .. import core
from .ooxml import Package

OPEN_PATTERNS = ["*.oedoc", "*.oesheet", "*.oeslides", "*.oeimage", "*.docx", "*.xlsx", "*.pptx", "*.txt", "*.md",
                 "*.pdf", "*.csv", "*.tsv", "*.psd", "*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp", "*.gif", "*.tif", "*.tiff"]


def session_class(kind):
    if kind == "document":
        from ..document import DocumentSession as C
    elif kind == "spreadsheet":
        from ..sheet import SheetSession as C
    elif kind == "presentation":
        from ..slides import SlideSession as C
    elif kind == "pdf":
        from ..pdfdoc import PdfSession as C
    else:
        from ..raster import ImageSession as C
    return C


def identify(path):
    """native, docx, xlsx, pptx, pdf, psd, picture, csv, tsv or text."""
    with open(path, "rb") as f:
        head = f.read(4096)
    ext = Path(path).suffix.lower()
    if head[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
        except zipfile.BadZipFile:
            raise core.OfficeError("This file is damaged and could not be opened.") from None
        if "manifest.json" in names and "content.json" in names:
            return "native"
        for part, kind in (("word/", "docx"), ("xl/", "xlsx"), ("ppt/", "pptx")):
            if any(n.startswith(part) for n in names):
                return kind
        raise core.OfficeError("Office Elite does not open this kind of file"
                               + (f" ({ext})." if ext else "."))
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise core.OfficeError("This is an old binary Office file (.doc, .xls or .ppt) or a password-protected one. "
                               "Office Elite opens the newer .docx, .xlsx and .pptx formats without passwords.")
    if head[:4] == b"8BPS":
        return "psd"
    if core.sniff_image(head) not in (None, "svg"):
        return "picture"
    if head[:4] == b"%PDF":
        return "pdf"
    if b"\0" in head and not head.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise core.OfficeError("This does not look like a document, spreadsheet, presentation or picture.")
    return {".csv": "csv", ".tsv": "tsv", ".tab": "tsv"}.get(ext, "text")


def open_any(path, password=""):
    """Open any supported file as an editable session.

    Office Elite and Open XML files keep their path, so Save writes them again. When something in the file could not
    be brought in, it opens as a new item instead and saving never overwrites the original; session.report says what.
    session.foreign marks a file another program made, so the first Save can ask."""
    path = os.path.abspath(path)
    try:
        what = identify(path)
        if what == "native":
            kind = core.unpack_native(path)
            kind[3].close()
            return session_class(kind[0]).load(path)
        if what == "pdf":
            from ..pdfdoc import PdfSession
            return PdfSession.open(path, password)
        if what == "docx":
            from .docx_io import read
        elif what == "xlsx":
            from .xlsx_io import read
        elif what == "pptx":
            from .pptx_io import read
        elif what == "psd":
            from .psd_io import read
        elif what == "picture":
            from ..raster import read_picture as read
        else:
            from .text_io import READERS
            read = READERS[what]
        s = read(path)
        if what in core.OPENXML and all(n.startswith(("These fonts are not", "The font ")) for n in s.report):
            s.path, s.signature = path, core.disk_signature(path)
            s.foreign = not Package(path).ours
            return s
    except OSError as e:
        raise core.OfficeError(f"Could not read \u201c{Path(path).name}\u201d: {e.strerror or e}.") from e
    except (RecursionError, MemoryError):
        raise core.OfficeError("This file is too complex to open.") from None
    s.name = Path(path).stem
    s.folder = str(Path(path).parent)
    return s


def write_openxml(ext, session):
    if ext == "docx":
        from .docx_io import write
    elif ext == "xlsx":
        from .xlsx_io import write
    else:
        from .pptx_io import write
    return write(session)


def exports(kind):
    """[(extension, label, function(session) -> bytes, function(session) -> list of losses)]"""
    none = lambda s: []
    pdf = ("pdf", "PDF", lambda s: s.export_pdf(), none)
    if kind == "document":
        from . import docx_io, text_io
        return [pdf, ("docx", "Word document", docx_io.write, docx_io.losses),
                ("txt", "Plain text", text_io.write_text, text_io.text_losses)]
    if kind == "spreadsheet":
        from . import text_io, xlsx_io
        return [("xlsx", "Excel workbook", xlsx_io.write, xlsx_io.losses), pdf,
                ("csv", "CSV, current sheet", text_io.write_csv, text_io.csv_losses),
                ("tsv", "TSV, current sheet", text_io.write_tsv, text_io.csv_losses)]
    if kind == "pdf":
        from . import docx_io, text_io
        from ..pdfdoc import to_document
        return [("pdf", "PDF, marks made permanent", lambda s: s.export_pdf(), none),
                ("docx", "Word document", lambda s: docx_io.write(to_document(s)), lambda s: ["Words, headings and pictures are kept; tables and columns become plain lines."]),
                ("txt", "Plain text", lambda s: "\n\n".join(s.words(p).text for p in s.pages).encode(), none),
                ("png", "PNG, page on screen", lambda s: s.export_png(getattr(s, "seen", 0)), lambda s: ["Only the page on screen is exported."]
                 if len(s.pages) > 1 else [])]
    if kind == "presentation":
        from . import pptx_io
        return [pdf, ("pptx", "PowerPoint presentation", pptx_io.write, pptx_io.losses),
                ("png", "PNG, current slide", lambda s: s.export_png(s.current), lambda s: ["Only the current slide is exported."]
                 if len(s.slides) > 1 else [])]
    from . import psd_io
    flat = lambda s: ["Layers are merged into one picture."] if len(s.layers) > 1 else []
    return [("png", "PNG", lambda s: s.export_flat("png"), flat), ("jpg", "JPEG", lambda s: s.export_flat("jpg"),
            lambda s: flat(s) + ["JPEG has no transparency; clear areas become white."]),
            ("webp", "WebP", lambda s: s.export_flat("webp"), flat) if psd_io.webp_available() else None,
            ("psd", "Photoshop layers (PSD)", psd_io.write, psd_io.losses), pdf]
