"""Vector icons drawn by the program, so no icon theme is needed. Each is drawn on a 20 x 20 grid."""
import math
import os

import cairo
import numpy as np

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
INK = (0x21 / 255, 0x27 / 255, 0x2a / 255)
ACCENT = (0x3d / 255, 0x87 / 255, 0x78 / 255)      # also used for handles and selections


def _lines(cr, *pts, close=False):
    cr.move_to(*pts[0])
    for p in pts[1:]:
        cr.line_to(*p)
    if close:
        cr.close_path()


def _text(cr, s, bold=False, italic=False, size=15, x=10, y=15.2, serif=False):
    cr.select_font_face("serif" if serif else "sans", cairo.FONT_SLANT_ITALIC if italic else cairo.FONT_SLANT_NORMAL,
                        cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(size)
    e = cr.text_extents(s)
    cr.move_to(x - e.width / 2 - e.x_bearing, y)
    cr.show_text(s)


def _bars(cr, spec):
    for y, a, b in spec:
        cr.move_to(a, y)
        cr.line_to(b, y)
    cr.stroke()


def _page(cr):
    _lines(cr, (5, 2.5), (12, 2.5), (15.5, 6), (15.5, 17.5), (5, 17.5), close=True)
    cr.stroke()


def draw(cr, name):
    cr.set_line_width(1.5)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_source_rgb(*INK)
    n = name
    if n == "bold":
        _text(cr, "B", bold=True)
    elif n == "italic":
        _text(cr, "I", italic=True, serif=True, bold=True)
    elif n == "underline":
        _text(cr, "U", size=13, y=13.5)
        _bars(cr, [(17, 5, 15)])
    elif n == "strike":
        _text(cr, "S", size=14)
        _bars(cr, [(10.3, 4, 16)])
    elif n in ("super", "sub"):
        _text(cr, "x", size=13, x=8)
        _text(cr, "2", size=8, x=15.5, y=8 if n == "super" else 18)
    elif n == "left":
        _bars(cr, [(4.5, 3, 17), (8.2, 3, 12), (11.9, 3, 17), (15.6, 3, 12)])
    elif n == "center":
        _bars(cr, [(4.5, 3, 17), (8.2, 5.5, 14.5), (11.9, 3, 17), (15.6, 5.5, 14.5)])
    elif n == "right":
        _bars(cr, [(4.5, 3, 17), (8.2, 8, 17), (11.9, 3, 17), (15.6, 8, 17)])
    elif n == "justify":
        _bars(cr, [(4.5, 3, 17), (8.2, 3, 17), (11.9, 3, 17), (15.6, 3, 17)])
    elif n in ("bullets", "numbers"):
        _bars(cr, [(5, 8, 17), (10, 8, 17), (15, 8, 17)])
        for k, y in enumerate((5, 10, 15)):
            if n == "bullets":
                cr.arc(4, y, 1.4, 0, 7)
                cr.fill()
            else:
                _text(cr, str(k + 1), size=6.5, x=4, y=y + 2.3, bold=True)
    elif n in ("indent", "outdent"):
        _bars(cr, [(4, 3, 17), (8, 9, 17), (12, 9, 17), (16, 3, 17)])
        x = (3, 6) if n == "indent" else (6, 3)
        _lines(cr, (x[0], 7.5), (x[1], 10), (x[0], 12.5))
        cr.stroke()
    elif n in ("undo", "redo"):
        if n == "redo":
            cr.translate(20, 0)
            cr.scale(-1, 1)
        cr.arc(10.5, 11.5, 5, math.pi * 1.05, math.pi * .45)
        cr.stroke()
        _lines(cr, (2.6, 8), (5.5, 11.6), (8.8, 8.6))
        cr.stroke()
    elif n == "new":
        _page(cr)
        _lines(cr, (10.2, 9), (10.2, 14))
        _bars(cr, [(11.5, 7.8, 12.8)])
    elif n == "open":
        _lines(cr, (2.5, 16), (2.5, 4.5), (7.5, 4.5), (9, 6.5), (16, 6.5), (16, 9))
        cr.stroke()
        _lines(cr, (2.5, 16), (5, 9), (18, 9), (15.5, 16), close=True)
        cr.stroke()
    elif n == "save":
        _lines(cr, (3, 3), (14, 3), (17, 6), (17, 17), (3, 17), close=True)
        cr.stroke()
        cr.rectangle(6.5, 11, 7, 6)
        cr.rectangle(6.5, 3, 6, 4)
        cr.stroke()
    elif n == "print":
        cr.rectangle(3, 8, 14, 6.5)
        cr.rectangle(6, 3, 8, 5)
        cr.stroke()
        cr.rectangle(6, 12, 8, 5)
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_source_rgb(*INK)
        cr.stroke()
    elif n == "find":
        cr.arc(8.5, 8.5, 5, 0, 7)
        cr.stroke()
        _lines(cr, (12.3, 12.3), (17, 17))
        cr.set_line_width(2.2)
        cr.stroke()
    elif n == "image":
        cr.rectangle(2.5, 4, 15, 12)
        cr.stroke()
        cr.arc(7, 8, 1.5, 0, 7)
        cr.fill()
        _lines(cr, (3, 15), (8, 10.5), (11, 13), (14, 9.5), (17, 13))
        cr.stroke()
    elif n == "table":
        cr.rectangle(2.5, 4, 15, 12)
        _lines(cr, (2.5, 8), (17.5, 8))
        _lines(cr, (2.5, 12), (17.5, 12))
        _lines(cr, (7.5, 4), (7.5, 16))
        _lines(cr, (12.5, 4), (12.5, 16))
        cr.stroke()
    elif n == "link":
        for dx in (0, 5):
            cr.save()
            cr.translate(7.5 + dx, 12.5 - dx)
            cr.rotate(-math.pi / 4)
            cr.scale(1.5, .85)
            cr.arc(0, 0, 3, 0, 7)
            cr.restore()
            cr.stroke()
    elif n == "break":
        _lines(cr, (4, 8), (4, 3), (16, 3), (16, 8))
        _lines(cr, (4, 12), (4, 17), (16, 17), (16, 12))
        cr.stroke()
        cr.set_dash([2, 2.5])
        _bars(cr, [(10, 2, 18)])
    elif n == "sum":
        _lines(cr, (15, 5), (15, 3.5), (5, 3.5), (10.5, 10), (5, 16.5), (15, 16.5), (15, 15))
        cr.stroke()
    elif n == "chart":
        _lines(cr, (3, 3), (3, 17), (17.5, 17))
        cr.stroke()
        for x, y in ((6, 11), (10, 6), (14, 9)):
            cr.rectangle(x - 1, y, 2.6, 15.6 - y)
        cr.set_source_rgb(*ACCENT)
        cr.fill()
    elif n in ("sort-az", "sort-za"):
        a, b = ("A", "Z") if n == "sort-az" else ("Z", "A")
        _text(cr, a, size=9, x=6, y=9, bold=True)
        _text(cr, b, size=9, x=6, y=18, bold=True)
        _lines(cr, (14, 3), (14, 16.5))
        _lines(cr, (11.3, 13.8), (14, 16.5), (16.7, 13.8))
        cr.stroke()
    elif n == "filter":
        _lines(cr, (3, 4), (17, 4), (12, 10.5), (12, 16), (8, 14), (8, 10.5), close=True)
        cr.stroke()
    elif n == "textbox":
        cr.rectangle(2.5, 3.5, 15, 13)
        cr.stroke()
        _text(cr, "T", size=11, y=14.2, bold=True)
    elif n == "rect":
        cr.rectangle(3, 5, 14, 10)
        cr.stroke()
    elif n == "round":
        for a, b, s in ((14, 8, -math.pi / 2), (14, 12, 0), (6, 12, math.pi / 2), (6, 8, math.pi)):
            cr.arc(a, b, 3, s, s + math.pi / 2)
        cr.close_path()
        cr.stroke()
    elif n in ("ellipse", "sel-ellipse"):
        cr.save()
        cr.translate(10, 10)
        cr.scale(1.35, 1)
        cr.arc(0, 0, 5.4, 0, 7)
        cr.restore()
        if n[0] == "s":
            cr.set_dash([2.2, 2.4])
        cr.stroke()
    elif n == "triangle":
        _lines(cr, (10, 4), (17, 16), (3, 16), close=True)
        cr.stroke()
    elif n in ("line", "arrow"):
        _lines(cr, (3.5, 16.5), (16.5, 3.5))
        if n == "arrow":
            _lines(cr, (10.5, 3.5), (16.5, 3.5), (16.5, 9.5))
        cr.stroke()
    elif n == "star":
        _lines(cr, *[(10 + (7.5 if k % 2 == 0 else 3.2) * math.sin(k * math.pi / 5),
                      10.6 - (7.5 if k % 2 == 0 else 3.2) * math.cos(k * math.pi / 5)) for k in range(10)], close=True)
        cr.stroke()
    elif n == "play":
        _lines(cr, (5, 3.5), (16.5, 10), (5, 16.5), close=True)
        cr.set_source_rgb(*ACCENT)
        cr.fill()
    elif n == "add":
        cr.set_line_width(2)
        _lines(cr, (10, 4), (10, 16))
        _bars(cr, [(10, 4, 16)])
    elif n == "duplicate":
        cr.rectangle(3, 3, 10, 10)
        cr.stroke()
        _lines(cr, (16, 7), (17, 7), (17, 17), (7, 17), (7, 16))
        cr.stroke()
    elif n in ("delete", "close"):
        if n == "close":
            cr.set_line_width(1.8)
            _lines(cr, (6, 6), (14, 14))
            _lines(cr, (14, 6), (6, 14))
            cr.stroke()
            return
        _bars(cr, [(5, 3.5, 16.5)])
        _lines(cr, (5, 5), (6, 17), (14, 17), (15, 5))
        _lines(cr, (8, 5), (8, 3), (12, 3), (12, 5))
        _lines(cr, (8.6, 8), (8.6, 14))
        _lines(cr, (11.4, 8), (11.4, 14))
        cr.stroke()
    elif n in ("up", "down"):
        _lines(cr, (4.5, 12.5), (10, 7), (15.5, 12.5)) if n == "up" else _lines(cr, (4.5, 7.5), (10, 13), (15.5, 7.5))
        cr.set_line_width(2)
        cr.stroke()
    elif n in ("front", "back"):
        a, b = ((3, 3), (8, 8)) if n == "front" else ((8, 8), (3, 3))
        cr.rectangle(*a, 9, 9)
        cr.stroke()
        cr.rectangle(*b, 9, 9)
        cr.set_source_rgb(*ACCENT)
        cr.fill()
    elif n == "pagenum":
        _page(cr)
        _text(cr, "1", bold=True, size=8.5, x=10.2, y=14.5)
    elif n == "cite":
        for x in (3.2, 10.6):
            cr.arc(x + 2.6, 11.6, 2.7, 0, 7)
            cr.fill()
            cr.move_to(x + .7, 11.4)
            cr.curve_to(x + .6, 7.6, x + 2.2, 5.2, x + 5, 4.4)
            cr.stroke()
    elif n == "sources":
        for x, h in ((3, 13), (7, 15), (11, 12)):
            cr.rectangle(x, 17 - h, 3.6, h)
        _lines(cr, (15.6, 5.2), (18.2, 16.6))
        cr.stroke()
        _bars(cr, [(6.6, 7.8, 9.8), (8.4, 11.8, 13.8)])
    elif n == "paragraph":
        _bars(cr, [(4, 8, 17), (8, 3, 17), (12, 3, 17), (16, 3, 11)])
        _lines(cr, (3, 2.6), (5.2, 4), (3, 5.4), close=True)
        cr.fill()
    elif n == "picsize":
        cr.rectangle(2.5, 6.5, 9.5, 8)
        cr.stroke()
        cr.set_dash([1.6, 2])
        _lines(cr, (6, 3), (17.5, 3), (17.5, 12.5))
        cr.stroke()
        cr.set_dash([])
        _lines(cr, (12.8, 7), (16, 4.4))
        cr.stroke()
    elif n == "pagesetup":
        _page(cr)
        cr.set_line_width(1)
        cr.set_dash([1.5, 1.5])
        cr.rectangle(7.2, 7.5, 6, 7.5)
        cr.stroke()
    elif n == "clear-format":
        _text(cr, "A", bold=True, size=14, x=8, y=14)
        cr.set_source_rgb(.72, .22, .26)
        _lines(cr, (12, 11.5), (17.5, 17))
        _lines(cr, (17.5, 11.5), (12, 17))
        cr.stroke()
    elif n == "wrap":
        _bars(cr, [(4, 3, 17), (16, 3, 8)])
        _lines(cr, (3, 10), (14, 10))
        cr.stroke()
        cr.arc(14, 12.5, 2.5, -math.pi / 2, math.pi / 2)
        cr.line_to(11.5, 15)
        _lines(cr, (13, 13.3), (11.2, 15), (13, 16.7))
        cr.stroke()
    elif n == "number":
        _text(cr, "12", bold=True, size=11, x=8, y=13)
        _text(cr, "%", bold=True, size=8, x=16, y=17)
    elif n == "colwidth" or n == "rowheight":
        if n == "rowheight":
            cr.translate(20, 0)
            cr.rotate(math.pi / 2)
        _lines(cr, (3, 3), (3, 17))
        _lines(cr, (17, 3), (17, 17))
        _lines(cr, (5.5, 10), (14.5, 10))
        _lines(cr, (7.8, 7.6), (5.5, 10), (7.8, 12.4))
        _lines(cr, (12.2, 7.6), (14.5, 10), (12.2, 12.4))
        cr.stroke()
    elif n == "newslide":
        cr.rectangle(2.5, 4, 12, 9)
        cr.stroke()
        _lines(cr, (15, 11.5), (15, 18))
        _lines(cr, (11.8, 14.8), (18.2, 14.8))
        cr.set_line_width(2)
        cr.stroke()
    elif n == "palette":
        cr.arc(10, 10, 7.4, 0, 7)
        cr.stroke()
        for x, y, c in ((7, 7.4, (.78, .3, .34)), (12, 6.6, (.93, .7, .2)), (14, 11, (.24, .53, .47)), (7, 12.4, (.3, .42, .72))):
            cr.set_source_rgb(*c)
            cr.arc(x, y, 1.7, 0, 7)
            cr.fill()
    elif n == "background":
        cr.rectangle(2.5, 4, 15, 12)
        cr.stroke()
        for k in range(4):
            _lines(cr, (4 + k * 3.4, 15), (7 + k * 3.4, 5))
        cr.set_line_width(1)
        cr.stroke()
    elif n == "sheet-add":
        _page(cr)
        _lines(cr, (10.2, 8), (10.2, 14))
        _lines(cr, (7.2, 11), (13.2, 11))
        cr.stroke()
    elif n in TABLE_OPS:
        _table_op(cr, n)
    elif n == "doc":
        _page(cr)
        _bars(cr, [(8.5, 7.5, 13), (11.3, 7.5, 13), (14, 7.5, 11)])
    elif n == "slides":
        cr.rectangle(2.5, 3.5, 15, 9.5)
        cr.stroke()
        _lines(cr, (10, 13), (10, 15), (6.5, 17.8))
        _lines(cr, (10, 15), (13.5, 17.8))
        cr.stroke()
        _bars(cr, [(7, 6, 14), (9.6, 6, 11)])
    elif n == "saveas":
        _lines(cr, (3, 3), (12, 3), (14.5, 5.5), (14.5, 9))
        _lines(cr, (9, 15), (3, 15), (3, 3))
        cr.stroke()
        cr.rectangle(6, 3, 5, 3.6)
        cr.stroke()
        cr.set_line_width(2.6)
        _lines(cr, (11.4, 16), (16.8, 10.6))
        cr.stroke()
    elif n == "export":
        _lines(cr, (8, 6), (3.5, 6), (3.5, 17), (15.5, 17), (15.5, 13))
        _lines(cr, (7.5, 12.5), (17, 3.5))
        _lines(cr, (11.6, 3.2), (17.2, 3.2), (17.2, 8.8))
        cr.stroke()
    elif n == "pdf":
        _page(cr)
        cr.set_source_rgb(.74, .22, .27)
        cr.rectangle(3, 9, 14, 6)
        cr.fill()
        cr.set_source_rgb(1, 1, 1)
        _text(cr, "PDF", bold=True, size=5.6, x=10, y=14)
    elif n == "preview":
        _page(cr)
        cr.set_line_width(1.6)
        cr.arc(11.5, 11.5, 3.1, 0, 7)
        cr.stroke()
        cr.set_line_width(2.2)
        _lines(cr, (13.8, 13.8), (17, 17))
        cr.stroke()
    elif n == "quit":
        cr.set_line_width(2)
        cr.arc(10, 10.8, 6.2, -math.pi / 2 + .62, 1.5 * math.pi - .62)
        cr.stroke()
        _lines(cr, (10, 2.8), (10, 10))
        cr.stroke()
    elif n == "cut":
        for x in (5.6, 14.4):
            cr.arc(x, 15, 2.3, 0, 7)
            cr.stroke()
        _lines(cr, (6.9, 13), (13.2, 3))
        _lines(cr, (13.1, 13), (6.8, 3))
        cr.stroke()
    elif n == "copy":
        cr.rectangle(3, 3, 9.5, 11)
        cr.stroke()
        _lines(cr, (15, 6.5), (17, 6.5), (17, 17.2), (7.5, 17.2), (7.5, 16))
        cr.stroke()
    elif n in ("paste", "paste-plain"):
        cr.rectangle(3.5, 4.2, 13, 13.3)
        cr.stroke()
        cr.rectangle(7, 2.4, 6, 3.4)
        cr.fill()
        _bars(cr, [(9.4, 6.5, 13.5), (12, 6.5, 13.5), (14.6, 6.5, 10.5)] if n == "paste" else [])
        if n == "paste-plain":
            _text(cr, "T", bold=True, size=9, x=10, y=15.6)
    elif n == "selectall":
        cr.set_dash([2, 2.2])
        cr.rectangle(3, 3, 14, 14)
        cr.stroke()
        cr.set_dash([])
        _bars(cr, [(7.5, 6.5, 13.5), (10, 6.5, 13.5), (12.5, 6.5, 13.5)])
    elif n in ("zoom-in", "zoom-out"):
        cr.set_line_width(1.8)
        cr.arc(8.6, 8.6, 5.4, 0, 7)
        cr.stroke()
        _lines(cr, (6.2, 8.6), (11, 8.6))
        if n == "zoom-in":
            _lines(cr, (8.6, 6.2), (8.6, 11))
        cr.stroke()
        cr.set_line_width(2.6)
        _lines(cr, (13, 13), (17, 17))
        cr.stroke()
    elif n == "zoom-reset":
        _text(cr, "1:1", bold=True, size=9.5, y=13.4)
    elif n in ("fit", "fullscreen"):
        a, b = (3, 17) if n == "fullscreen" else (2.5, 17.5)
        for x, y, dx, dy in ((a, a, 1, 1), (b, a, -1, 1), (a, b, 1, -1), (b, b, -1, -1)):
            _lines(cr, (x + 4 * dx, y), (x, y), (x, y + 4 * dy))
        cr.stroke()
        if n == "fit":
            cr.rectangle(6, 6, 8, 8)
            cr.stroke()
    elif n in ("next-tab", "prev-tab"):
        if n == "prev-tab":
            cr.translate(20, 0)
            cr.scale(-1, 1)
        _lines(cr, (2.5, 15), (2.5, 6), (8, 6), (9.5, 8.5), (17.5, 8.5), (17.5, 15), close=True)
        cr.stroke()
        _lines(cr, (10.5, 3), (14.5, 3))
        _lines(cr, (12.8, 1.4), (14.6, 3), (12.8, 4.6))
        cr.stroke()
    elif n == "previews":
        cr.rectangle(2.5, 3, 8, 14)
        cr.stroke()
        for y in (3, 11):
            cr.rectangle(13, y, 4.5, 6)
        cr.stroke()
    elif n == "keyboard":
        cr.rectangle(2, 5.5, 16, 9.5)
        cr.stroke()
        for y, xs in ((8.3, (5, 8.3, 11.7, 15)), (10.6, (5, 8.3, 11.7, 15))):
            for x in xs:
                cr.arc(x, y, .9, 0, 7)
                cr.fill()
        _bars(cr, [(13, 7, 13)])
    elif n == "about":
        cr.arc(10, 10, 7.2, 0, 7)
        cr.stroke()
        _text(cr, "i", bold=True, size=11, y=14)
    # -- image tools
    elif n == "move":
        for a in range(4):
            cr.save()
            cr.translate(10, 10)
            cr.rotate(a * math.pi / 2)
            _lines(cr, (0, 0), (0, -7.5))
            _lines(cr, (-2.3, -5.2), (0, -7.5), (2.3, -5.2))
            cr.restore()
        cr.stroke()
    elif n == "sel-rect":
        cr.set_dash([2.2, 2.4])
        cr.rectangle(3, 4.5, 14, 11)
        cr.stroke()
    elif n == "lasso":
        cr.save()
        cr.translate(10.5, 8)
        cr.scale(1.5, 1)
        cr.arc(0, 0, 4.6, 0, 7)
        cr.restore()
        cr.stroke()
        cr.move_to(6, 11.5)
        cr.curve_to(3, 13, 7, 15, 4, 17.5)
        cr.stroke()
    elif n == "wand":
        cr.set_line_width(2)
        _lines(cr, (3.5, 16.5), (11.5, 8.5))
        cr.stroke()
        cr.set_line_width(1.3)
        for a in range(8):
            cr.move_to(13.5 + 2.2 * math.cos(a * math.pi / 4), 6.5 + 2.2 * math.sin(a * math.pi / 4))
            cr.line_to(13.5 + 4.4 * math.cos(a * math.pi / 4), 6.5 + 4.4 * math.sin(a * math.pi / 4))
        cr.stroke()
    elif n == "crop":
        _lines(cr, (6, 2), (6, 14), (18, 14))
        _lines(cr, (2, 6), (14, 6), (14, 18))
        cr.stroke()
    elif n == "brush":
        cr.set_line_width(2.4)
        _lines(cr, (17, 3), (9.5, 10.5))
        cr.stroke()
        cr.move_to(9.8, 10)
        cr.curve_to(5, 9, 6, 15, 2.5, 16.5)
        cr.curve_to(7, 18.5, 12, 16, 9.8, 10)
        cr.fill()
    elif n == "eraser":
        _lines(cr, (3, 12), (11, 4), (17, 10), (10.5, 16.5), (7, 16.5), close=True)
        _lines(cr, (7, 8), (13, 14))
        cr.stroke()
    elif n == "bucket":
        _lines(cr, (9, 3.5), (15.5, 10), (9, 16.5), (2.5, 10), close=True)
        cr.stroke()
        _lines(cr, (3, 10), (15, 10), (9, 16), close=True)
        cr.fill()
        cr.move_to(17.2, 11)
        cr.curve_to(19.5, 15.5, 15, 15.5, 17.2, 11)
        cr.fill()
    elif n == "gradient":
        g = cairo.LinearGradient(3, 0, 17, 0)
        g.add_color_stop_rgb(0, .15, .2, .25)
        g.add_color_stop_rgb(1, .95, .96, .97)
        cr.rectangle(3, 5, 14, 10)
        cr.set_source(g)
        cr.fill_preserve()
        cr.set_source_rgb(*INK)
        cr.set_line_width(1.2)
        cr.stroke()
    elif n == "text":
        _text(cr, "T", bold=True, size=16, y=16)
    elif n == "picker":
        _lines(cr, (3, 17), (4, 13.5), (11, 6.5), (13.5, 9), (6.5, 16), close=True)
        cr.stroke()
        cr.set_line_width(3)
        _lines(cr, (12.2, 4.8), (15.2, 7.8))
        _lines(cr, (14, 6), (16.3, 3.7))
        cr.stroke()
    elif n == "clone":
        cr.arc(10, 5, 2.6, 0, 7)
        cr.fill()
        _lines(cr, (10, 7), (10, 11))
        cr.set_line_width(2.4)
        cr.stroke()
        cr.rectangle(4, 11, 12, 3.4)
        cr.fill()
        cr.set_line_width(1.5)
        _bars(cr, [(17, 4, 16)])
    elif n == "hand":
        _lines(cr, (6, 11), (3.5, 9), (7.5, 16.5), (13.5, 16.5), (15.5, 12), (15.5, 6.5))
        for x, y in ((6, 5), (9, 3), (12, 3.6)):
            _lines(cr, (x + .3, y), (x + .3, 10))
        cr.stroke()
    elif n in ("eye", "eye-off"):
        cr.move_to(2.5, 10)
        cr.curve_to(6, 4, 14, 4, 17.5, 10)
        cr.curve_to(14, 16, 6, 16, 2.5, 10)
        if n == "eye-off":
            cr.set_source_rgba(*INK, .28)
            cr.stroke()
            return
        cr.stroke()
        cr.arc(10, 10, 2.4, 0, 7)
        cr.fill()
    elif n == "mask":
        cr.rectangle(3, 4, 14, 12)
        cr.fill()
        cr.arc(10, 10, 4, 0, 7)
        cr.set_source_rgb(1, 1, 1)
        cr.fill()
    elif n == "folder":
        draw(cr, "open")
    else:
        _more(cr, n)


def _stroke(cr, *pts, close=False):
    _lines(cr, *pts, close=close)
    cr.stroke()


def _arrow(cr, x, y, dx, dy, s=3.4):
    """An arrow head at x, y pointing along dx, dy."""
    _stroke(cr, (x - dx * s + dy * s * .8, y - dy * s - dx * s * .8), (x, y), (x - dx * s - dy * s * .8, y - dy * s + dx * s * .8))


def _dashes(cr, on=True):
    cr.set_dash([2.4, 2.2] if on else [])


def _more(cr, n):
    """Icons of the longer menus: arranging, picture adjustments and filters, and PDF tools."""
    red = (.76, .25, .3)
    if n in ("fill-right", "sheet-left", "sheet-right"):
        d = -1 if n == "sheet-left" else 1
        cr.move_to(10 - 6 * d, 10)
        cr.line_to(10 + 6 * d, 10)
        cr.stroke()
        _arrow(cr, 10 + 6.4 * d, 10, d, 0, 4)
    elif n.startswith("obj-"):
        side = n[4:]
        cr.save()
        if side in ("top", "middle", "bottom"):            # the same picture turned on its side
            cr.translate(0, 20)
            cr.rotate(-math.pi / 2)
            side = {"top": "right", "middle": "center", "bottom": "left"}[side]
        line = {"left": 3, "center": 10, "right": 17}[side]
        for y, w in ((4, 12), (11.5, 7)):
            cr.rectangle({"left": 3, "center": 10 - w / 2, "right": 17 - w}[side], y, w, 4.5)
            cr.stroke()
        cr.set_source_rgb(*ACCENT)
        _stroke(cr, (line, 1.5), (line, 18.5))
        cr.restore()
    elif n in ("rotate-right", "rotate-left", "rotate"):
        if n == "rotate-left":
            cr.translate(20, 0)
            cr.scale(-1, 1)
        cr.rectangle(3, 9, 9, 8.5)
        cr.stroke()
        cr.set_source_rgb(*ACCENT)
        cr.arc(9.5, 9.5, 6.8, -math.pi * .72, -.05)
        cr.stroke()
        _arrow(cr, 16.4, 10.4, .1, 1, 3.2)
    elif n in ("flip-h", "flip-v"):
        if n == "flip-v":
            cr.translate(0, 20)
            cr.rotate(-math.pi / 2)
        _stroke(cr, (7.5, 4), (7.5, 16), (2, 16), close=True)
        cr.set_source_rgb(*ACCENT)
        _stroke(cr, (12.5, 4), (12.5, 16), (18, 16), close=True)
        cr.set_source_rgb(*INK)
        cr.set_line_width(1.1)
        _dashes(cr)
        _stroke(cr, (10, 1.5), (10, 18.5))
        _dashes(cr, False)
    elif n in ("layer-options", "merge-down", "flatten"):
        for y in ((7,) if n == "flatten" else (6, 11) if n == "merge-down" else (6, 10, 14)):
            _stroke(cr, (10, y - 4), (17.5, y), (10, y + 4), (2.5, y), close=True)
        cr.set_source_rgb(*ACCENT)
        if n == "flatten":
            _stroke(cr, (2.5, 15.5), (17.5, 15.5))
            _arrow(cr, 10, 14.2, 0, 1, 2.4)
        elif n == "merge-down":
            _stroke(cr, (10, 13), (10, 18))
            _arrow(cr, 10, 18.4, 0, 1, 2.8)
    elif n in ("mask-edit", "mask-apply", "mask-delete"):
        cr.rectangle(2.5, 3.5, 13, 13)
        cr.stroke()
        cr.arc(9, 10, 3.4, 0, 7)
        cr.stroke()
        if n == "mask-edit":
            cr.set_source_rgb(*ACCENT)
            _stroke(cr, (11.5, 16.5), (18, 8.5))
        elif n == "mask-apply":
            cr.set_source_rgb(*ACCENT)
            _stroke(cr, (11, 14.5), (13.5, 17.2), (18.5, 11))
        else:
            cr.set_source_rgb(*red)
            _stroke(cr, (12.5, 12), (18, 17.5))
            _stroke(cr, (18, 12), (12.5, 17.5))
    elif n in ("invert-selection", "feather", "grow"):
        _dashes(cr)
        cr.rectangle(3, 3, 14, 14)
        cr.stroke()
        _dashes(cr, False)
        cr.set_source_rgb(*ACCENT)
        if n == "invert-selection":
            cr.rectangle(7, 7, 6, 6)
            cr.fill()
        elif n == "feather":
            for r, a in ((4.8, .28), (3.4, .5), (2, .9)):
                cr.set_source_rgba(*ACCENT, a)
                cr.arc(10, 10, r, 0, 7)
                cr.fill()
        else:
            _stroke(cr, (7, 13), (13, 7))
            _arrow(cr, 13.6, 6.4, .7, -.7, 3)
            _arrow(cr, 6.4, 13.6, -.7, .7, 3)
    elif n in ("bright-contrast", "exposure", "invert-colors", "black-white", "threshold"):
        if n in ("bright-contrast", "exposure"):
            for k in range(8):
                a = k * math.pi / 4
                _stroke(cr, (10 + 6.6 * math.cos(a), 10 + 6.6 * math.sin(a)), (10 + 8.6 * math.cos(a), 10 + 8.6 * math.sin(a)))
        r = {"bright-contrast": 4.2, "exposure": 4.2}.get(n, 7.2)
        cr.arc(10, 10, r, 0, 7)
        cr.stroke()
        if n == "exposure":
            cr.set_source_rgb(*ACCENT)
            _stroke(cr, (8.2, 10), (11.8, 10))
            _stroke(cr, (10, 8.2), (10, 11.8))
        else:
            if n == "invert-colors":
                cr.set_source_rgb(*ACCENT)
            a = math.pi / 4 if n == "threshold" else math.pi / 2
            cr.arc(10, 10, r - .4, -a, math.pi - a)
            cr.close_path()
            cr.fill()
    elif n == "levels":
        for x, y in ((4, 13), (7, 9), (10, 4), (13, 8), (16, 12)):
            _stroke(cr, (x, 15), (x, y))
        cr.set_source_rgb(*ACCENT)
        for x in (4, 16):
            _stroke(cr, (x, 16.4), (x - 1.8, 18.6), (x + 1.8, 18.6), close=True)
    elif n in ("sepia", "posterize", "pixelate", "vignette", "blur", "sharpen", "noise", "median", "edges", "emboss"):
        cr.rectangle(2.5, 3.5, 15, 13)
        cr.stroke()
        cr.set_source_rgb(*ACCENT)
        if n == "sepia":
            cr.set_source_rgb(.62, .44, .24)
            _stroke(cr, (4, 14.5), (8, 8.5), (11, 12), (13, 10), (16, 14.5), close=True)
        elif n == "posterize":
            for k, a in enumerate((.3, .6, 1)):
                cr.set_source_rgba(*ACCENT, a)
                cr.rectangle(4.5 + k * 3.8, 5.5, 3.4, 9)
                cr.fill()
        elif n == "pixelate":
            for x, y in ((0, 0), (2, 0), (1, 1), (0, 2), (2, 2)):
                cr.rectangle(5 + x * 3.4, 5 + y * 3.4, 3.2, 3.2)
                cr.fill()
        elif n == "vignette":
            cr.save()
            cr.translate(10, 10)
            cr.scale(1, .8)
            cr.arc(0, 0, 5.2, 0, 7)
            cr.restore()
            cr.stroke()
        elif n == "blur":
            for r, a in ((4.8, .25), (3.4, .45), (2, .8)):
                cr.set_source_rgba(*ACCENT, a)
                cr.arc(10, 10, r, 0, 7)
                cr.fill()
        elif n == "sharpen":
            _stroke(cr, (10, 5.8), (14, 13.8), (6, 13.8), close=True)
        elif n in ("noise", "median"):
            pts = ((5, 6), (9, 7.5), (13, 5.8), (15, 9), (6.5, 10.5), (11, 11), (5, 14), (9, 14), (14.5, 13.5))
            for x, y in pts if n == "noise" else pts[1::4]:
                cr.arc(x, y, 1.05, 0, 7)
                cr.fill()
            if n == "median":
                _stroke(cr, (5, 11.5), (7.5, 13.8), (14.5, 6.8))
        elif n == "edges":
            cr.arc(10, 10, 4, 0, 7)
            cr.stroke()
        else:
            cr.set_source_rgb(*INK)
            _stroke(cr, (6, 13.5), (14, 13.5), (14, 6.5))
            cr.set_source_rgb(*ACCENT)
            _stroke(cr, (6, 13.5), (6, 6.5), (14, 6.5))
    elif n == "pointer":
        _stroke(cr, (5, 2.5), (5, 15.5), (8.3, 12.6), (10.6, 17.6), (12.9, 16.5), (10.7, 11.7), (15, 11.4), close=True)
    elif n == "edittext":
        _stroke(cr, (3, 5.5), (3, 3.5), (12, 3.5), (12, 5.5))
        _stroke(cr, (7.5, 3.5), (7.5, 14.5))
        _stroke(cr, (5.8, 14.5), (9.2, 14.5))
        cr.set_source_rgb(*ACCENT)
        _stroke(cr, (16.5, 8), (18.4, 9.9), (12.6, 16), (10.4, 16.6), (11, 14.2), close=True)
    elif n == "blackout":
        for y, x in ((4, 17), (16, 12)):
            _stroke(cr, (3, y), (x, y))
        cr.set_source_rgb(.08, .1, .12)
        cr.rectangle(2.5, 7.2, 15, 5.6)
        cr.fill()
    elif n == "unfreeze":
        draw(cr, "table")
    elif n in ("scan", "scan-text"):
        for x, y, dx, dy in ((2.5, 2.5, 4, 4), (17.5, 2.5, -4, 4), (2.5, 17.5, 4, -4), (17.5, 17.5, -4, -4)):
            _stroke(cr, (x + dx, y), (x, y), (x, y + dy))
        if n == "scan":
            cr.rectangle(6, 5, 8, 10)
            cr.stroke()
            cr.set_source_rgb(*ACCENT)
            _stroke(cr, (1.5, 10), (18.5, 10))
        else:
            cr.set_source_rgb(*ACCENT)
            _stroke(cr, (6.5, 6.5), (13.5, 6.5))
            _stroke(cr, (10, 6.5), (10, 14))
    elif n == "camera":
        _stroke(cr, (2.5, 6), (6, 6), (7.5, 3.5), (12.5, 3.5), (14, 6), (17.5, 6), (17.5, 16), (2.5, 16), close=True)
        cr.set_source_rgb(*ACCENT)
        cr.arc(10, 10.8, 3.2, 0, 7)
        cr.stroke()
    elif n == "highlight":
        _stroke(cr, (7, 11.5), (13.5, 3), (17, 5.8), (10.5, 14), close=True)
        _stroke(cr, (7, 11.5), (6.2, 14.6), (10.5, 14))
        cr.set_source_rgb(.93, .74, .14)
        cr.set_line_width(2.6)
        _stroke(cr, (3, 17.6), (16.5, 17.6))
    elif n == "note":
        _stroke(cr, (2.5, 3.5), (17.5, 3.5), (17.5, 13.5), (10, 13.5), (6, 17.5), (6, 13.5), (2.5, 13.5), close=True)
        cr.set_source_rgb(*ACCENT)
        cr.set_line_width(1.2)
        _stroke(cr, (5.5, 7), (14.5, 7))
        _stroke(cr, (5.5, 10), (11.5, 10))
    elif n == "sign":
        cr.set_source_rgb(*ACCENT)
        cr.move_to(2.5, 13)
        cr.curve_to(6, 2, 9, 3, 6.5, 12)
        cr.curve_to(8, 8, 11, 7, 10, 12)
        cr.curve_to(12, 9, 13, 10, 13, 12)
        cr.curve_to(14, 12.6, 16, 12, 17.5, 10.5)
        cr.stroke()
        cr.set_source_rgb(*INK)
        _stroke(cr, (2.5, 16.8), (17.5, 16.8))
    elif n == "form":
        for y in (3.5, 11.5):
            cr.rectangle(2.5, y, 5, 5)
            cr.stroke()
            _stroke(cr, (10.5, y + 2.5), (17.5, y + 2.5))
        cr.set_source_rgb(*ACCENT)
        _stroke(cr, (3.8, 6), (5, 7.4), (8.2, 2.8))
    elif n in ("pages", "pages-merge", "pages-split", "page-in", "page-out", "page-up", "page-down"):
        cr.rectangle(3, 2.5, 9, 12)
        cr.stroke()
        if n == "pages":
            _stroke(cr, (15, 5.5), (15, 17.5), (6, 17.5))
            return
        cr.set_source_rgb(*(red if n == "page-out" else ACCENT))
        if n in ("page-up", "page-down"):
            d = -1 if n == "page-up" else 1
            _stroke(cr, (15.8, 10 - 6 * d), (15.8, 10 + 6 * d))
            _arrow(cr, 15.8, 10 + 6.4 * d, 0, d, 2.8)
        elif n == "page-out":
            _stroke(cr, (13, 13), (18, 18))
            _stroke(cr, (18, 13), (13, 18))
        elif n == "pages-split":
            _dashes(cr)
            _stroke(cr, (1.5, 8.5), (18.5, 8.5))
            _dashes(cr, False)
        else:
            _stroke(cr, (15.5, 12.5), (15.5, 18))
            _stroke(cr, (12.7, 15.2), (18.2, 15.2))
    elif n == "contents":
        for y, x in ((4, 3), (8, 6), (12, 6), (16, 3)):
            _stroke(cr, (x, y), (x + .1, y))
            _stroke(cr, (x + 3, y), (17, y))
    elif n == "lock":
        cr.rectangle(4, 9, 12, 8.5)
        cr.stroke()
        cr.arc(10, 8.5, 3.6, math.pi, 0)
        cr.stroke()
        cr.set_source_rgb(*ACCENT)
        _stroke(cr, (10, 12), (10, 14.4))


TABLE_OPS = ("row-above", "row-below", "col-left", "col-right", "row-delete", "col-delete", "table-delete")


def _table_op(cr, n):
    """A small table that shows what the command does: teal comes in, red goes away."""
    cr.set_line_width(1)
    red, new = (.76, .25, .3), ACCENT
    if n == "table-delete":
        cells = [(c, r, red) for c in range(3) for r in range(3)]
    elif n.startswith("row"):
        hot = {"row-above": 0, "row-below": 2, "row-delete": 1}[n]
        cells = [(c, r, (red if n == "row-delete" else new) if r == hot else None) for c in range(3) for r in range(3)]
    else:
        hot = {"col-left": 0, "col-right": 2, "col-delete": 1}[n]
        cells = [(c, r, (red if n == "col-delete" else new) if c == hot else None) for c in range(3) for r in range(3)]
    for c, r, hue in cells:
        cr.rectangle(2.5 + c * 5, 3 + r * 4.8, 5, 4.8)
        if hue:
            cr.set_source_rgba(*hue, .8)
            cr.fill_preserve()
        cr.set_source_rgb(*(hue or INK))
        cr.stroke()


# shapes whose closed outlines become panes of glass; letters and arrows stay open
GLASS = {"doc", "table", "slides", "image", "open", "folder", "save", "saveas", "export", "pdf", "preview", "print", "pagenum", "pagesetup", "break",
         "find", "zoom-in", "zoom-out", "copy", "paste", "paste-plain", "textbox", "rect", "round", "ellipse", "triangle", "star", "chart", "sheet-add",
         "newslide", "background", "keyboard", "about", "previews", "fit", "next-tab", "prev-tab", "picsize", "new", "duplicate", "front", "back",
         "sources", "mask", "eye", "scan", "sign", "stamp", "cut", "filter", "rotate", "form", "bucket",
         "rotate-left", "rotate-right", "flip-h", "flip-v", "layer-options", "merge-down", "flatten", "mask-edit", "mask-apply", "mask-delete",
         "obj-left", "obj-center", "obj-right", "obj-top", "obj-middle", "obj-bottom", "camera", "highlight", "note", "pages", "pages-merge",
         "pages-split", "page-in", "page-out", "page-up", "page-down", "lock", "pointer", "sharpen", "edges", "sepia"}
GLASS |= set(TABLE_OPS)
FLAT = {"gradient", "eye-off"}
_cache = {}


def surface(name, size=20, scale=1):
    """An icon of brushed steel lines with a lit edge, and panes of teal-tinted glass."""
    key = (name, size, scale)
    s = _cache.get(key)
    if s is None:
        px = size * scale
        if name in FLAT:
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
            cr = cairo.Context(s)
            cr.scale(px / 20, px / 20)
            draw(cr, name)
        else:
            s = _steel(name, px)
        s.set_device_scale(scale, scale)
        _cache[key] = s
    return s


def _blur(a, n):
    for _ in range(2):
        for ax in (0, 1):
            c = np.cumsum(np.pad(a, [(n + 1, n) if i == ax else (0, 0) for i in (0, 1)], mode="edge"), axis=ax)
            a = (c[2 * n + 1:] - c[:-2 * n - 1] if ax == 0 else c[:, 2 * n + 1:] - c[:, :-2 * n - 1]) / (2 * n + 1)
    return a


def _steel(name, px):
    k = max(2, math.ceil(120 / px))                        # worked at about 120 pixels, then reduced
    n = px * k
    raw = cairo.ImageSurface(cairo.FORMAT_ARGB32, n, n)
    cr = cairo.Context(raw)
    cr.scale(n / 20, n / 20)
    draw(cr, name)
    raw.flush()
    v = np.ndarray((n, n, 4), np.uint8, raw.get_data(), strides=(raw.get_stride(), 4, 1)).astype(np.float32) / 255
    a = v[..., 3]
    rgb_ = np.where(a[..., None] > .02, v[..., 2::-1] / np.maximum(a[..., None], .02), 0)
    plain = np.abs(rgb_ - np.array(INK, np.float32)).max(-1) < .06          # ink becomes steel, colors keep their hue
    u = n / 20
    h = _blur(a, max(1, round(u * .28)))
    gy, gx = np.gradient(h)
    lit = np.clip(-(gx * .55 + gy * .84) * u * -1.5, -1, 1)                  # light from the upper left
    y = np.linspace(0, 1, n, dtype=np.float32)[:, None]
    x = np.linspace(0, 1, n, dtype=np.float32)[None, :]
    band = .5 + .5 * np.sin((y * 1.25 + x * .5) * 6.283 - .6)
    steel = np.stack([.125 + .13 * band, .20 + .15 * band, .245 + .165 * band], -1)
    col = np.where(plain[..., None], steel, rgb_ * (.86 + .2 * (1 - y))[..., None])
    col = col + np.clip(lit, 0, 1)[..., None] * np.array([.62, .7, .72], np.float32) - np.clip(-lit, 0, 1)[..., None] * .10
    glow = np.clip((x + y - 1.0), 0, 1)[..., None] * np.array([.0, .16, .15], np.float32) * plain[..., None]
    col = np.clip(col + glow, 0, 1)
    out, cover = col * a[..., None], a.copy()
    if name in GLASS:
        free = a < .35
        seen = np.zeros_like(free)
        seen[0], seen[-1], seen[:, 0], seen[:, -1] = free[0], free[-1], free[:, 0], free[:, -1]
        while True:                                        # everything reachable from the edge is outside
            g = seen.copy()
            g[1:] |= seen[:-1]
            g[:-1] |= seen[1:]
            g[:, 1:] |= seen[:, :-1]
            g[:, :-1] |= seen[:, 1:]
            g &= free
            if (g == seen).all():
                break
            seen = g
        pane = _blur((~seen & (a < .98)).astype(np.float32), 1) * (1 - a)
        shine = np.clip(1.25 - 2.4 * np.abs(x + y * .8 - .62), 0, 1)
        tint = np.stack([.56 + .4 * shine + 0 * y, .80 + .18 * shine - .05 * y, .80 + .18 * shine - .03 * y], -1)
        k_ = pane * (.62 + .25 * shine)
        out += np.clip(tint, 0, 1) * k_[..., None]
        cover = cover + k_
    m = np.zeros((n, n, 4), np.float32)
    m[..., :3], m[..., 3] = out[..., ::-1], cover
    m = m.reshape(px, k, px, k, 4).mean((1, 3))
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
    d = np.ndarray((px, px, 4), np.uint8, s.get_data(), strides=(s.get_stride(), 4, 1))
    m[..., :3] = np.minimum(m[..., :3], m[..., 3:])
    d[...] = np.clip(m * 255 + .5, 0, 255).astype(np.uint8)
    s.mark_dirty()
    return s


# ---------------------------------------------------------------- application icon

def app_icon(size):
    """Title-bar and task-list picture: the OE monogram on a graphite glass tile."""
    return cairo.ImageSurface.create_from_png(os.path.join(ASSETS, f"office-elite-{size}.png"))
