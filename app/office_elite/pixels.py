"""Pixel work on cairo ARGB32 surfaces with NumPy: adjustments, filters, flood selection. No GTK."""
import cairo
import numpy as np


def new(w, h, fmt=cairo.FORMAT_ARGB32):
    return cairo.ImageSurface(fmt, int(w), int(h))


def view(s):
    """Writable array over a surface: (h, w, 4) BGRA premultiplied, or (h, w) for an A8 surface."""
    s.flush()
    h, st = s.get_height(), s.get_stride()
    a = np.frombuffer(s.get_data(), np.uint8).reshape(h, st)
    if s.get_format() == cairo.FORMAT_A8:
        return a[:, :s.get_width()]
    return a.reshape(h, st // 4, 4)[:, :s.get_width()]


def copy(s):
    out = new(s.get_width(), s.get_height(), s.get_format())
    view(out)[...] = view(s)
    out.mark_dirty()
    return out


def legal(s):
    """Sharp resampling can overshoot. Keep color within alpha so files store every pixel exactly."""
    if s.get_format() == cairo.FORMAT_ARGB32:
        a = view(s)
        np.minimum(a[..., :3], a[..., 3:], out=a[..., :3])
        s.mark_dirty()
    return s


def straight(p):
    """Premultiplied BGRA uint8 to (BGR uint8, alpha uint8)."""
    a = p[..., 3]
    c = p[..., :3]
    if a.min(initial=255) == 255:
        return c.copy(), a.copy()
    d = np.maximum(a, 1).astype(np.uint32)[..., None]
    return np.minimum(255, (c.astype(np.uint32) * 255 + d // 2) // d).astype(np.uint8), a.copy()


def premultiply(c, a, out):
    if a.min(initial=255) == 255:
        out[..., :3] = c
    else:
        t = c.astype(np.uint16) * a[..., None].astype(np.uint16) + 128
        out[..., :3] = (t + (t >> 8)) >> 8
    out[..., 3] = a


def banded(src, fn, rows=512):
    """Apply fn(BGR float32 0..255) -> same, in bands, leaving alpha alone."""
    out = new(src.get_width(), src.get_height())
    a, b = view(src), view(out)
    for y in range(0, a.shape[0], rows):
        c, al = straight(a[y:y + rows])
        r = fn(c.astype(np.float32), y)
        premultiply(np.clip(r + .5, 0, 255).astype(np.uint8), al, b[y:y + rows])
    out.mark_dirty()
    return out


def lut(src, table):
    """table: 256 entries, or (256, 3) in BGR order."""
    t = np.clip(np.asarray(table) + .5, 0, 255).astype(np.uint8)
    out = new(src.get_width(), src.get_height())
    a, b = view(src), view(out)
    for y in range(0, a.shape[0], 512):
        c, al = straight(a[y:y + 512])
        c = t[c] if t.ndim == 1 else np.stack([t[c[..., i], i] for i in range(3)], -1)
        premultiply(c, al, b[y:y + 512])
    out.mark_dirty()
    return out


RAMP = np.arange(256, dtype=np.float32)
LUMA = np.array([.0722, .7152, .2126], np.float32)          # BGR


# ---------------------------------------------------------------- adjustments. k is the preview scale.

def bright_contrast(s, p, k=1):
    c = p["contrast"] / 100
    g = (1 + c) / (1.0001 - c) if c > 0 else 1 + c
    return lut(s, (RAMP + p["brightness"] * 1.27 - 127.5) * g + 127.5)


def levels(s, p, k=1):
    lo, hi = p["black"], max(p["white"], p["black"] + 1)
    x = np.clip((RAMP - lo) / (hi - lo), 0, 1) ** (1 / max(.05, p["gamma"]))
    return lut(s, p["out_black"] + x * (p["out_white"] - p["out_black"]))


def exposure(s, p, k=1):
    lin = (RAMP / 255) ** 2.2 * 2 ** p["ev"] + p["offset"] / 100
    return lut(s, np.clip(lin, 0, 1) ** (1 / 2.2) * 255)


def color_balance(s, p, k=1):
    t = np.stack([RAMP + 127.5 * v / 100 * (1 - np.abs(RAMP / 127.5 - 1) * .6) for v in (p["b"], p["g"], p["r"])], -1)
    return lut(s, t)


def invert(s, p=None, k=1):
    return lut(s, 255 - RAMP)


def posterize(s, p, k=1):
    n = max(2, int(p["levels"]))
    return lut(s, np.round(RAMP / 255 * (n - 1)) / (n - 1) * 255)


def threshold(s, p, k=1):
    return banded(s, lambda c, y: np.where((c @ LUMA)[..., None] >= p["level"], 255.0, 0.0).repeat(3, -1))


def black_white(s, p=None, k=1):
    return banded(s, lambda c, y: (c @ LUMA)[..., None].repeat(3, -1))


def sepia(s, p=None, k=1):
    m = np.array([[.131, .534, .272], [.168, .686, .349], [.189, .769, .393]], np.float32)
    return banded(s, lambda c, y: c @ m.T)


def hue_sat(s, p, k=1):
    """Hue rotation about the grey axis, then saturation and lightness."""
    import math
    a = math.radians(p["hue"])
    cs, sn, third, q = math.cos(a), math.sin(a), 1 / 3, math.sqrt(1 / 3)
    m = np.empty((3, 3), np.float32)
    for i in range(3):
        for j in range(3):
            m[i, j] = cs + (1 - cs) * third if i == j else third * (1 - cs) + (q * sn if (j - i) % 3 == 1 else -q * sn)
    sat = 1 + p["saturation"] / 100 * (1 if p["saturation"] < 0 else 2)
    sm = np.eye(3, dtype=np.float32) * sat + (1 - sat) * LUMA[None, :]
    full = sm @ m
    lt = p["lightness"] / 100

    def f(c, y):
        r = c @ full.T
        return r * (1 - abs(lt)) + (255 * lt if lt > 0 else 0)
    return banded(s, f)


# ---------------------------------------------------------------- filters

def _resize(s, w, h, flt=cairo.FILTER_BILINEAR):
    out = new(max(1, w), max(1, h), s.get_format())
    cr = cairo.Context(out)
    cr.scale(out.get_width() / s.get_width(), out.get_height() / s.get_height())
    cr.set_source_surface(s, 0, 0)
    cr.get_source().set_filter(flt)
    cr.get_source().set_extend(cairo.EXTEND_PAD)
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.paint()
    return legal(out)


def resize(s, w, h, smooth=True):
    """High quality scaling: halve repeatedly, then one good step."""
    if not smooth:
        return _resize(s, w, h, cairo.FILTER_NEAREST)
    while s.get_width() >= 2 * w and s.get_height() >= 2 * h and min(w, h) > 0:
        s = halve(s)
    return _resize(s, w, h, cairo.FILTER_BEST if s.get_width() * s.get_height() < 40e6 else cairo.FILTER_GOOD)


def halve(s, box=None, into=None):
    """Average 2 x 2 blocks. With box and into, refresh only that part of an existing half-size copy."""
    a = view(s)
    h, w = a.shape[:2]
    out = into or new((w + 1) // 2, (h + 1) // 2, s.get_format())
    x0, y0, x1, y1 = box or (0, 0, w, h)
    x0, y0, x1, y1 = x0 & ~1, y0 & ~1, min(w, x1 + 1), min(h, y1 + 1)
    p = a[y0:y1, x0:x1]
    if p.size == 0:
        return out
    if p.shape[0] % 2 or p.shape[1] % 2:
        p = np.pad(p, ((0, p.shape[0] % 2), (0, p.shape[1] % 2)) + ((0, 0),) * (p.ndim - 2), mode="edge")
    q = p.astype(np.uint16)
    q = (q[::2, ::2] + q[1::2, ::2] + q[::2, 1::2] + q[1::2, 1::2] + 2) >> 2
    view(out)[y0 // 2:y0 // 2 + q.shape[0], x0 // 2:x0 // 2 + q.shape[1]] = q
    out.mark_dirty()
    return out


def _conv(a, k, axis):
    r = len(k) // 2
    p = np.pad(a, [(r, r) if i == axis else (0, 0) for i in range(a.ndim)], mode="edge")
    n = a.shape[axis]
    sl = lambda i: tuple(slice(i, i + n) if j == axis else slice(None) for j in range(a.ndim))
    out = p[sl(r)] * k[r]
    for i in range(r):
        out += (p[sl(i)] + p[sl(2 * r - i)]) * k[i]          # symmetric kernel
    return out


def blur_array(a, sigma):
    r = max(1, int(sigma * 3 + .5))
    x = np.arange(-r, r + 1, dtype=np.float32)
    k = np.exp(-x * x / (2 * sigma * sigma))
    k = (k / k.sum()).astype(np.float32)
    return _conv(_conv(a.astype(np.float32), k, 0), k, 1)


def gaussian(s, sigma):
    if sigma < .2:
        return copy(s)
    small, f = s, 1
    while sigma / f > 2.4 and min(small.get_width(), small.get_height()) > 8:
        small, f = halve(small), f * 2                       # wide blurs are done on a smaller copy
    out = new(small.get_width(), small.get_height(), s.get_format())
    view(out)[...] = np.clip(blur_array(view(small), sigma / f) + .5, 0, 255).astype(np.uint8)
    out.mark_dirty()
    return out if f == 1 else _resize(out, s.get_width(), s.get_height())


def blur(s, p, k=1):
    return gaussian(s, p["radius"] * k)


def sharpen(s, p, k=1):
    soft = view(gaussian(s, max(.3, p["radius"] * k)))
    out = new(s.get_width(), s.get_height())
    a, b = view(s), view(out)
    amt = p["amount"] / 100
    for y in range(0, a.shape[0], 512):
        x = a[y:y + 512].astype(np.float32)
        r = x + amt * (x - soft[y:y + 512])
        al = a[y:y + 512, :, 3:]
        b[y:y + 512, :, :3] = np.minimum(np.clip(r[..., :3] + .5, 0, 255).astype(np.uint8), al)
        b[y:y + 512, :, 3:] = al
    out.mark_dirty()
    return out


def noise(s, p, k=1):
    rng = np.random.default_rng(7)

    def f(c, y):
        n = rng.normal(0, p["amount"] * 1.27, c.shape[:2] + ((1,) if p.get("mono") else (3,))).astype(np.float32)
        return c + n
    return banded(s, f)


def median(s, p=None, k=1):
    out = copy(s)
    a, b = view(s), view(out)
    pad = np.pad(a, ((1, 1), (1, 1), (0, 0)), mode="edge")
    h, w = a.shape[:2]
    for y in range(0, h, 256):
        e = min(h, y + 256)
        st = np.stack([pad[y + dy:e + dy, dx:w + dx] for dy in range(3) for dx in range(3)])
        b[y:e] = np.partition(st, 4, axis=0)[4]
    b[..., :3] = np.minimum(b[..., :3], b[..., 3:])
    out.mark_dirty()
    return out


def pixelate(s, p, k=1):
    n = max(1, int(round(p["size"] * k)))
    a = view(s)
    h, w = a.shape[:2]
    ys, xs = np.arange(0, h, n), np.arange(0, w, n)
    t = np.add.reduceat(np.add.reduceat(a.astype(np.uint32), ys, 0), xs, 1)
    area = np.diff(np.append(ys, h))[:, None] * np.diff(np.append(xs, w))[None, :]
    t = (t // area[..., None]).astype(np.uint8)
    out = new(w, h)
    view(out)[...] = t.repeat(n, 0)[:h].repeat(n, 1)[:, :w]
    out.mark_dirty()
    return out


def _grey(s):
    c, _ = straight(view(s))
    return c.astype(np.float32) @ LUMA


def _from_grey(s, g):
    out = new(s.get_width(), s.get_height())
    premultiply(np.clip(g + .5, 0, 255).astype(np.uint8)[..., None].repeat(3, -1), view(s)[..., 3], view(out))
    out.mark_dirty()
    return out


def edges(s, p=None, k=1):
    g = np.pad(_grey(s), 1, mode="edge")
    gx = (g[:-2, 2:] + 2 * g[1:-1, 2:] + g[2:, 2:]) - (g[:-2, :-2] + 2 * g[1:-1, :-2] + g[2:, :-2])
    gy = (g[2:, :-2] + 2 * g[2:, 1:-1] + g[2:, 2:]) - (g[:-2, :-2] + 2 * g[:-2, 1:-1] + g[:-2, 2:])
    return _from_grey(s, 255 - np.hypot(gx, gy))


def emboss(s, p=None, k=1):
    g = np.pad(_grey(s), 1, mode="edge")
    return _from_grey(s, 128 + (g[2:, 2:] - g[:-2, :-2]))


def vignette(s, p, k=1):
    h, w = s.get_height(), s.get_width()
    x = np.linspace(-1, 1, w, dtype=np.float32)[None, :] ** 2

    def f(c, y):
        yy = ((np.arange(y, y + c.shape[0], dtype=np.float32) + .5) / h * 2 - 1)[:, None] ** 2
        d = np.clip((np.sqrt(x + yy) - .45) / .95, 0, 1)
        return c * (1 - p["amount"] / 100 * d * d * (3 - 2 * d))[..., None]
    return banded(s, f)


# ---------------------------------------------------------------- selections (A8 surfaces)

def similar(s, x, y, tol, contiguous=True):
    """A8 mask of pixels like the one at x, y. Contiguous search walks runs, so it is quick on photos."""
    a = view(s)
    h, w = a.shape[:2]
    ref = a[y, x].astype(np.int16)
    ok = np.empty((h, w), bool)
    for r in range(0, h, 512):
        ok[r:r + 512] = np.abs(a[r:r + 512].astype(np.int16) - ref).max(-1) <= tol
    out = new(w, h, cairo.FORMAT_A8)
    o = view(out)
    if not contiguous:
        o[...] = ok * np.uint8(255)
        out.mark_dirty()
        return out
    runs = {}

    def row(r):
        if r not in runs:
            d = np.flatnonzero(np.diff(np.concatenate(([0], ok[r].view(np.int8), [0]))))
            runs[r] = (d[::2], d[1::2], np.zeros(len(d) // 2, bool))
        return runs[r]
    st, en, seen = row(y)
    i = int(np.searchsorted(st, x, "right")) - 1
    seen[i] = True
    stack = [(y, int(st[i]), int(en[i]))]
    while stack:
        r, a0, b0 = stack.pop()
        o[r, a0:b0] = 255
        for q in (r - 1, r + 1):
            if 0 <= q < h:
                st, en, seen = row(q)
                i, j = int(np.searchsorted(en, a0, "right")), int(np.searchsorted(st, b0, "left"))
                for k in range(i, j):
                    if not seen[k]:
                        seen[k] = True
                        stack.append((q, int(st[k]), int(en[k])))
    out.mark_dirty()
    return out


def grow(m, n):
    """Grow (n > 0) or shrink an A8 mask by about n pixels, with a round shape."""
    if n == 0:
        return copy(m)
    a = view(m)
    if n < 0:
        a = 255 - a
    r = abs(n)
    h, w = a.shape
    out = a.copy()
    p = np.pad(a, r, mode="constant" if n > 0 else "edge")
    # horizontal spans of a disc: the maximum over a span comes from doubling windows
    spans = {}
    for dy in range(-r, r + 1):
        spans.setdefault(int((r * r - dy * dy) ** .5), []).append(dy)
    for half, dys in spans.items():
        size, cur, width = 2 * half + 1, p, 1
        while width * 2 <= size:
            nxt = cur.copy()
            np.maximum(cur[:, :-width], cur[:, width:], out=nxt[:, :-width])
            cur, width = nxt, width * 2
        if width < size:
            d = size - width
            nxt = cur.copy()
            np.maximum(cur[:, :-d], cur[:, d:], out=nxt[:, :-d])
            cur = nxt
        for dy in dys:
            np.maximum(out, cur[r + dy:r + dy + h, r - half:r - half + w], out=out)
    s = new(w, h, cairo.FORMAT_A8)
    view(s)[...] = out if n > 0 else 255 - out
    s.mark_dirty()
    return s


def combine(a, b, how):
    """how: 'add', 'subtract' or 'intersect'."""
    out = new(b.get_width(), b.get_height(), cairo.FORMAT_A8)
    x, y = view(a), view(b)
    view(out)[...] = np.maximum(x, y) if how == "add" else np.minimum(x, 255 - y) if how == "subtract" else np.minimum(x, y)
    out.mark_dirty()
    return out


def bounds(m):
    """(x0, y0, x1, y1) of non-zero pixels, or None. Works for masks and for layers (by alpha)."""
    a = view(m)
    a = a if a.ndim == 2 else a[..., 3]
    ys = np.flatnonzero(a.max(1, initial=0))
    if not len(ys):
        return None
    xs = np.flatnonzero(a[ys[0]:ys[-1] + 1].max(0))
    return int(xs[0]), int(ys[0]), int(xs[-1]) + 1, int(ys[-1]) + 1


def mix(before, after, mask):
    """before where mask is 0, after where it is 255."""
    out = new(before.get_width(), before.get_height())
    a, b, o = view(before), view(after), view(out)
    m = view(mask)
    for y in range(0, a.shape[0], 512):
        k = m[y:y + 512, :, None].astype(np.uint16)
        t = a[y:y + 512].astype(np.uint16) * (255 - k) + b[y:y + 512].astype(np.uint16) * k + 127
        o[y:y + 512] = t // 255
    out.mark_dirty()
    return out
