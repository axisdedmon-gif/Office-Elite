"""Cell drawing shared by the grid, print preview, printing and PDF."""
from gi.repository import PangoCairo

from . import formula as fx
from .charts import draw_chart
from .numfmt import is_red, show
from .textlayout import PAPER, rgb, simple_layout, size_of

GRID = (.80, .83, .86)


def cell_align(v, style):
    return style.get("align") or ("center" if isinstance(v, (bool, fx.Err)) else "right" if isinstance(v, float) else "left")


def draw_text(cr, sess, s, r, c, x, y, w, h):
    cell = s.cells.get((r, c))
    if cell is None:
        return
    v = s.value(r, c)
    if v is None or v == "":
        return
    st = cell.style
    t = show(v, st.get("fmt"))
    al = cell_align(v, st)
    if st.get("wrap"):
        l = simple_layout(t, st.get("size", 10), st.get("font"), st.get("b"), max(4, w - 6), al, st.get("i"))
    else:
        l = simple_layout(t.replace("\n", " "), st.get("size", 10), st.get("font"), st.get("b"), italic=st.get("i"))
    tw, th = size_of(l)
    cx, cw = x, w
    if not st.get("wrap") and tw > w - 4:
        if isinstance(v, float):                       # a cut number would read as a different number
            hashes = "#" * max(1, int((w - 4) / 6))
            l = simple_layout(hashes, st.get("size", 10))
            tw, th = size_of(l)
        elif al == "left":                             # text runs over empty neighbours
            k = c + 1
            while tw > cw - 4 and k < c + 40 and (s.cells.get((r, k)) is None or s.cells[(r, k)].empty):
                cw += s.col_w(k)
                k += 1
    tx = x + 3
    if not st.get("wrap"):
        tx = x + w - tw - 3 if al == "right" else (x + (w - tw) / 2 if al == "center" else tx)
        if tw > cw - 4:
            tx = max(tx, x + 3)
    cr.save()
    cr.rectangle(cx, y, cw, h)
    cr.clip()
    color = st.get("color")
    if isinstance(v, fx.Err):
        color = color or "#b3261e"
    elif is_red(v, st.get("fmt")):
        color = "#c62828"
    cr.set_source_rgb(*(rgb(color) if color else (.08, .1, .12)))
    va = st.get("va", "middle")
    ty = y + (2 if va == "top" else h - th - 2 if va == "bottom" else (h - th) / 2)
    ty = max(y + 1, ty)
    cr.move_to(tx, ty)
    PangoCairo.show_layout(cr, l)
    if st.get("u"):
        cr.set_line_width(.8)
        base = ty + l.get_baseline() / 1024 + 1.6
        cr.move_to(tx, base)
        cr.line_to(tx + min(tw, cw), base)
        cr.stroke()
    cr.restore()


def draw_cells(cr, sess, s, r0, c0, r1, c1, ox, oy, grid=True, hair=.6):
    """Draw cells r0..r1, c0..c1 with sheet origin at (ox, oy)."""
    rows = [(r, oy + s.row_y(r), s.row_h(r)) for r in range(r0, r1 + 1) if s.row_h(r) > 0]
    cols = [(c, ox + s.col_x(c), s.col_w(c)) for c in range(c0, c1 + 1) if s.col_w(c) > 0]
    if not rows or not cols:
        return
    x0, x1 = cols[0][1], cols[-1][1] + cols[-1][2]
    y0, y1 = rows[0][1], rows[-1][1] + rows[-1][2]
    if grid:
        cr.set_source_rgb(*GRID)
        cr.set_line_width(hair)
        for _, y, h in rows:
            cr.move_to(x0, y + h)
            cr.line_to(x1, y + h)
        for _, x, w in cols:
            cr.move_to(x + w, y0)
            cr.line_to(x + w, y1)
        cr.stroke()
    cells = s.cells
    edges = []
    for r, y, h in rows:
        for c, x, w in cols:
            k = cells.get((r, c))
            if k is None or not k.style:
                continue
            if k.style.get("bg"):
                cr.set_source_rgb(*rgb(k.style["bg"]))
                cr.rectangle(x, y, w, h)
                cr.fill()
            if k.style.get("bd"):
                edges.append((x, y, w, h))
    # start left of the view so long text that began off screen still shows
    back = max(0, c0 - 12)
    for r, y, h in rows:
        for c in range(back, c1 + 1):
            if (r, c) in cells and s.col_w(c) > 0:
                draw_text(cr, sess, s, r, c, ox + s.col_x(c), y, s.col_w(c), h)
    if edges:
        cr.set_source_rgb(.2, .24, .28)
        cr.set_line_width(.9)
        for e in edges:
            cr.rectangle(*e)
        cr.stroke()


def sheet_pages(sess, s, force=False):
    """[(w, h, draw)] covering every used cell and chart. Rows and columns are never cut in half."""
    nr, nc = s.used()
    if not nr or not nc:
        if not force:
            return []
        nr = nc = 1
    for (r, c), x in s.cells.items():               # leave room for text that overflows the last column
        if c == nc - 1 and isinstance(s.value(r, c), str) and not x.style.get("wrap"):
            l = simple_layout(show(s.value(r, c), None), x.style.get("size", 10), x.style.get("font"), x.style.get("b"))
            while size_of(l)[0] > s.col_x(nc) - s.col_x(c) and nc < c + 12:
                nc += 1
    pw, ph = PAPER.get(sess.setup["paper"], PAPER["Letter"])
    if sess.setup.get("landscape"):
        pw, ph = ph, pw
    m, foot = 40, 24
    aw, ah = pw - 2 * m, ph - 2 * m - foot
    k = 1.0
    if sess.setup.get("fit"):
        k = min(1.0, aw / max(1, s.col_x(nc)))
    aw, ah = aw / k, ah / k

    def chunks(n, pos, size, room):
        out, a = [], 0
        while a < n:
            b = a + 1
            while b < n and pos(b + 1) - pos(a) <= room:
                b += 1
            out.append((a, b - 1))
            a = b
        return out
    pages = []
    for ca, cb in chunks(nc, s.col_x, s.col_w, aw):
        for ra, rb in chunks(nr, s.row_y, s.row_h, ah):
            pages.append((ra, rb, ca, cb))
    total = len(pages)

    def make(i, ra, rb, ca, cb):
        def draw(cr):
            cr.save()
            cr.translate(m, m)
            cr.scale(k, k)
            w, h = s.col_x(cb + 1) - s.col_x(ca), s.row_y(rb + 1) - s.row_y(ra)
            cr.rectangle(-1, -1, min(max(w, 1), aw) + 2, min(max(h, 1), ah) + 2)
            cr.clip()
            draw_cells(cr, sess, s, ra, ca, rb, cb, -s.col_x(ca), -s.row_y(ra), sess.setup.get("grid", True))
            for ch in s.charts:
                draw_chart(cr, ch["x"] - s.col_x(ca), ch["y"] - s.row_y(ra), ch["w"], ch["h"], ch, sess.chart_data(s, ch))
            cr.restore()
            l = simple_layout(f"{s.name}   {i + 1} / {total}", 8)
            cr.set_source_rgb(.36, .4, .45)
            cr.move_to((pw - size_of(l)[0]) / 2, ph - m - 6)
            PangoCairo.show_layout(cr, l)
        return draw
    return [(pw, ph, make(i, *p)) for i, p in enumerate(pages)]
