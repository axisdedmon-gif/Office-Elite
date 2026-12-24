"""Headless check of every engine. Run with: office-elite --self-test"""
import os
import sys
import tempfile
import traceback


def _document(d):
    from . import textmodel as tm
    from .document import DocumentSession
    from .interchange import docx_io, open_any
    s = DocumentSession()
    b, p = tm.insert_text(s.blocks, ((0,), 0), "R\u00e9sum\u00e9\nSecond line", {})
    s.set_blocks(b + (tm.Table.blank(2, 2),))
    s.save(os.path.join(d, "t\u00ebst 1.oedoc"))
    r = open_any(s.path)
    assert r.to_json() == s.to_json()
    assert r.export_pdf().startswith(b"%PDF")
    f = os.path.join(d, "t.docx")
    open(f, "wb").write(docx_io.write(s))
    assert open_any(f).blocks[0].text == "R\u00e9sum\u00e9"
    s.undo.undo()
    assert len(s.blocks) == 1


def _sheet(d):
    from .interchange import open_any, xlsx_io
    from .sheet import SheetSession, make_cell
    s = SheetSession()
    s.rename(s.sheet, "Units")
    s.add_sheet()
    s.rename(s.sheet, "Summary")
    u, m = s.sheets
    s.set_cells(u, {(0, 0): make_cell("2"), (1, 0): make_cell("3")})
    s.set_cells(m, {(0, 0): make_cell("=SUM(Units!A1:A2)")})
    assert m.value(0, 0) == 5
    s.set_cells(u, {(1, 0): make_cell("8")})
    assert m.value(0, 0) == 10
    s.save(os.path.join(d, "t.oesheet"))
    r = open_any(s.path)
    assert r.sheets[1].cells[(0, 0)].f == "=SUM(Units!A1:A2)" and r.sheets[1].value(0, 0) == 10
    f = os.path.join(d, "t.xlsx")
    open(f, "wb").write(xlsx_io.write(s))
    assert open_any(f).sheets[1].value(0, 0) == 10
    assert s.export_pdf().startswith(b"%PDF")


def _slides(d):
    from .interchange import open_any, pptx_io
    from .slides import SlideSession, new_slide
    s = SlideSession()
    s.set_slides(s.slides + (new_slide("content", s.w, s.h),), "x")
    s.save(os.path.join(d, "t.oeslides"))
    assert open_any(s.path).to_json() == s.to_json()
    f = os.path.join(d, "t.pptx")
    open(f, "wb").write(pptx_io.write(s))
    assert len(open_any(f).slides) == 2
    assert s.export_png(0).startswith(b"\x89PNG")


def _image(d):
    from . import pixels as px
    from .interchange import open_any, psd_io
    from .raster import ImageSession
    s = ImageSession(64, 48, "#336699")
    s.apply("x", px.invert)
    s.save(os.path.join(d, "t.oeimage"))
    f = os.path.join(d, "t.psd")
    open(f, "wb").write(psd_io.write(s))
    for r in (open_any(s.path), open_any(f)):
        assert (px.view(r.flat()) == px.view(s.flat())).all()
    s.undo.undo()
    assert tuple(px.view(s.flat())[0, 0]) == (0x99, 0x66, 0x33, 255)


def _pdf(d):
    from . import pdfdoc
    from .interchange import open_any
    s = pdfdoc.PdfSession.blank()
    p = s.pages[0]
    m = {"id": "x", "t": "text", "x": 72, "y": 72, "w": 200, "h": 20, "text": "R\u00e9sum\u00e9", "size": 14, "font": "Liberation Sans", "color": "#c62828"}
    s.set_page(0, p.but(marks=[m]), "x")
    s.save(os.path.join(d, "t.pdf"))
    r = open_any(s.path)
    assert r.pages[0].marks[0]["text"] == m["text"]
    f = os.path.join(d, "f.pdf")
    open(f, "wb").write(s.export_pdf())
    r = open_any(f)
    assert "R\u00e9sum\u00e9" in r.words(r.pages[0]).text and not r.pages[0].marks


def run():
    bad = 0
    with tempfile.TemporaryDirectory(prefix="office-elite-") as d:
        for name, fn in (("Documents", _document), ("Spreadsheets", _sheet), ("Presentations", _slides), ("Images", _image), ("PDF", _pdf)):
            try:
                fn(d)
                print(f"{name}: OK")
            except Exception:
                bad += 1
                print(f"{name}: FAILED")
                traceback.print_exc()
    print("Self-test passed" if not bad else f"Self-test failed in {bad} part(s)")
    sys.stdout.flush()
    return 1 if bad else 0
