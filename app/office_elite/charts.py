"""Charts drawn from real cell ranges with cairo. Used on screen, in print and in PDF."""
import math

from gi.repository import PangoCairo

from .textlayout import SCALE, rgb, simple_layout, size_of

PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
KINDS = [("column", "Column"), ("bar", "Bar"), ("line", "Line"), ("area", "Area"), ("pie", "Pie"), ("scatter", "Scatter")]
INK, DIM, GRID = (.12, .15, .19), (.36, .4, .45), (.87, .89, .91)


def nice_ticks(lo, hi, n=5):
    if hi == lo:
        hi = lo + (abs(lo) or 1)
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw * .999)
    a, b = math.floor(lo / step + 1e-9), math.ceil(hi / step - 1e-9)
    return [round(i * step, 12) for i in range(a, b + 1)]


def _num(v):
    if abs(v) >= 1e9:
        return f"{v / 1e9:g}B"
    if abs(v) >= 1e6:
        return f"{v / 1e6:g}M"
    if abs(v) >= 1e4:
        return f"{v / 1e3:g}K"
    return f"{v:,.6g}"


def _text(cr, s, x, y, size=8, ax=0, ay=0, color=DIM, bold=False, width=None):
    l = simple_layout(s, size, bold=bold)
    if width and size_of(l)[0] > width:
        l.set_width(int(width * SCALE))
        l.set_ellipsize(3)
        l.set_height(-1)
    w, h = size_of(l)
    cr.set_source_rgb(*color)
    cr.move_to(x - w * ax, y - h * ay)
    PangoCairo.show_layout(cr, l)
    return w, h


def _bar(cr, x, y, w, h, horizontal, positive):
    """Bar with the data end rounded and the baseline end square."""
    r = min(3, abs(w) / 2, abs(h) / 2)
    cr.new_path()
    if horizontal:
        x0, x1 = (x, x + w) if positive else (x + w, x)
        s = 1 if positive else -1
        cr.move_to(x0, y)
        cr.line_to(x1 - s * r, y)
        cr.curve_to(x1, y, x1, y, x1, y + r)
        cr.line_to(x1, y + h - r)
        cr.curve_to(x1, y + h, x1, y + h, x1 - s * r, y + h)
        cr.line_to(x0, y + h)
    else:
        y0, y1 = (y + h, y) if positive else (y, y + h)
        s = 1 if positive else -1
        cr.move_to(x, y0)
        cr.line_to(x, y1 + s * r)
        cr.curve_to(x, y1, x, y1, x + r, y1)
        cr.line_to(x + w - r, y1)
        cr.curve_to(x + w, y1, x + w, y1, x + w, y1 + s * r)
        cr.line_to(x + w, y0)
    cr.close_path()
    cr.fill()


def draw_chart(cr, x, y, w, h, spec, data):
    """data: {'labels': [str], 'series': [(name, [float or None])], 'xs': [float or None] for scatter}"""
    cr.save()
    cr.rectangle(x, y, w, h)
    cr.set_source_rgb(1, 1, 1)
    cr.fill_preserve()
    cr.set_source_rgb(.74, .78, .82)
    cr.set_line_width(.7)
    cr.stroke_preserve()
    cr.clip()
    top = y + 8
    if spec.get("title"):
        _, th = _text(cr, spec["title"], x + 10, top, 11, color=INK, bold=True, width=w - 20)
        top += th + 4
    series = data["series"]
    extra = max(0, len(series) - 8)
    series = series[:8]
    if not series or not any(v is not None for _, vs in series for v in vs):
        _text(cr, "No numbers in the chosen range", x + w / 2, y + h / 2, 9, .5, .5)
        cr.restore()
        return
    kind = spec.get("type", "column")
    if kind == "pie":
        _pie(cr, x, top, w, y + h - top, data["labels"], series[0][1])
        cr.restore()
        return
    if len(series) > 1:
        lx = x + 12
        for i, (name, _) in enumerate(series):
            cr.set_source_rgb(*rgb(PALETTE[i]))
            cr.rectangle(lx, top + 2, 8, 8)
            cr.fill()
            tw, _ = _text(cr, name or f"Series {i + 1}", lx + 11, top, 8, color=INK, width=110)
            lx += min(tw, 110) + 24
            if lx > x + w - 60 and i < len(series) - 1:
                lx, top = x + 12, top + 13
        if extra:
            _text(cr, f"+{extra} not shown", lx, top, 8)
        top += 16
    vals = [v for _, vs in series for v in vs if v is not None]
    lo, hi = min(vals), max(vals)
    if kind != "scatter" and kind != "line":
        lo, hi = min(0, lo), max(0, hi)
    elif lo > 0 and lo < hi * .5:
        lo = 0
    ticks = nice_ticks(lo, hi)
    lo, hi = ticks[0], ticks[-1]
    labels = data["labels"]
    n = max(len(labels), max(len(vs) for _, vs in series))
    tick_w = max(size_of(simple_layout(_num(t), 8))[0] for t in ticks)
    bottom = y + h - 22
    cr.set_line_width(.7)
    if kind == "bar":
        lab_w = min(w * .3, max([size_of(simple_layout(str(s), 8))[0] for s in labels[:60]] or [10]))
        px, pw = x + lab_w + 16, w - lab_w - 32
        X = lambda v: px + (v - lo) / (hi - lo) * pw
        for t in ticks:
            cr.set_source_rgb(*(GRID if t else (.55, .6, .65)))
            cr.move_to(X(t), top)
            cr.line_to(X(t), bottom)
            cr.stroke()
            _text(cr, _num(t), X(t), bottom + 4, 8, .5)
        slot = (bottom - top) / n
        bw = min(26, slot * .72 / len(series))
        every = max(1, math.ceil(11 / slot))
        for i in range(n):
            cy = top + slot * (i + .5)
            if i < len(labels) and i % every == 0:
                _text(cr, str(labels[i]), px - 6, cy, 8, 1, .5, width=lab_w)
            for k, (_, vs) in enumerate(series):
                v = vs[i] if i < len(vs) else None
                if v is None:
                    continue
                cr.set_source_rgb(*rgb(PALETTE[k]))
                a, b = X(0), X(v)
                _bar(cr, min(a, b), cy - bw * len(series) / 2 + k * bw + .5, abs(b - a), max(1, bw - 1), True, v >= 0)
        cr.restore()
        return
    px, pw = x + tick_w + 16, w - tick_w - 30
    Y = lambda v: bottom - (v - lo) / (hi - lo) * (bottom - top)
    for t in ticks:
        cr.set_source_rgb(*(GRID if t else (.55, .6, .65)))
        cr.move_to(px, Y(t))
        cr.line_to(px + pw, Y(t))
        cr.stroke()
        _text(cr, _num(t), px - 6, Y(t), 8, 1, .5)
    if kind == "scatter":
        xs = data.get("xs") or []
        good = [v for v in xs if v is not None]
        if not good:
            xs = good = [float(i + 1) for i in range(n)]
        xt = nice_ticks(min(good), max(good))
        X = lambda v: px + (v - xt[0]) / (xt[-1] - xt[0]) * pw
        for t in xt:
            _text(cr, _num(t), X(t), bottom + 4, 8, .5)
        for k, (_, vs) in enumerate(series):
            for a, b in zip(xs, vs):
                if a is not None and b is not None:
                    cr.arc(X(a), Y(b), 4.4, 0, 7)
                    cr.set_source_rgb(1, 1, 1)
                    cr.fill()
                    cr.arc(X(a), Y(b), 3.4, 0, 7)
                    cr.set_source_rgb(*rgb(PALETTE[k]))
                    cr.fill()
        cr.restore()
        return
    slot = pw / n
    widest = max([size_of(simple_layout(str(s), 8))[0] for s in labels[:200]] or [0])
    every = max(1, math.ceil((min(widest, 90) + 6) / slot))
    for i in range(0, min(n, len(labels)), every):
        _text(cr, str(labels[i]), px + slot * (i + .5), bottom + 4, 8, .5, width=slot * every - 2)
    if kind == "column":
        bw = min(40, slot * .74 / len(series))
        for k, (_, vs) in enumerate(series):
            cr.set_source_rgb(*rgb(PALETTE[k]))
            for i, v in enumerate(vs):
                if v is not None:
                    a, b = Y(0), Y(v)
                    _bar(cr, px + slot * (i + .5) - bw * len(series) / 2 + k * bw + .5, min(a, b), max(1, bw - 1), abs(b - a),
                         False, v >= 0)
    else:
        for k, (_, vs) in enumerate(series):
            pts, runs = [], []
            for i, v in enumerate(vs):
                if v is None:
                    if pts:
                        runs.append(pts)
                    pts = []
                else:
                    pts.append((px + slot * (i + .5), Y(v)))
            if pts:
                runs.append(pts)
            c = rgb(PALETTE[k])
            for pts in runs:
                if kind == "area" and len(pts) > 1:
                    cr.move_to(pts[0][0], Y(0))
                    for p in pts:
                        cr.line_to(*p)
                    cr.line_to(pts[-1][0], Y(0))
                    cr.close_path()
                    cr.set_source_rgba(*c, .22)
                    cr.fill()
                cr.set_source_rgb(*c)
                cr.set_line_width(2)
                cr.set_line_join(1)
                cr.move_to(*pts[0])
                for p in pts[1:]:
                    cr.line_to(*p)
                cr.stroke()
                if n <= 24:
                    for p in pts:
                        cr.arc(*p, 3, 0, 7)
                        cr.fill()
    cr.restore()


def _pie(cr, x, y, w, h, labels, vals):
    items = [(str(labels[i]) if i < len(labels) else f"Item {i + 1}", v) for i, v in enumerate(vals) if v is not None and v > 0]
    if len(items) > 7:                         # beyond the palette, small slices fold into Other
        items.sort(key=lambda t: -t[1])
        items = items[:7] + [("Other", sum(v for _, v in items[7:]))]
    total = sum(v for _, v in items)
    if not total:
        return _text(cr, "Pie charts need positive numbers", x + w / 2, y + h / 2, 9, .5, .5)
    r = max(10, min(w * .28, h / 2 - 10))
    cx, cy, a = x + 14 + r, y + h / 2 - 3, -math.pi / 2
    ly = cy - len(items) * 8
    for i, (name, v) in enumerate(items):
        b = a + 2 * math.pi * v / total
        cr.move_to(cx, cy)
        cr.arc(cx, cy, r, a, b)
        cr.close_path()
        cr.set_source_rgb(*rgb(PALETTE[i]))
        cr.fill_preserve()
        cr.set_source_rgb(1, 1, 1)
        cr.set_line_width(1.5)
        cr.stroke()
        a = b
        cr.set_source_rgb(*rgb(PALETTE[i]))
        cr.rectangle(cx + r + 18, ly + i * 16 + 2, 8, 8)
        cr.fill()
        _text(cr, f"{name}  {v / total * 100:.1f}%", cx + r + 31, ly + i * 16, 8, color=INK, width=max(30, x + w - cx - r - 40))
