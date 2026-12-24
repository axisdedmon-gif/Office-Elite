"""Photoshop PSD: read and write 8-bit RGB layers with masks, opacity, visibility and blend modes."""
import struct

import cairo
import numpy as np

from .. import core
from .. import pixels as px
from ..raster import ImageSession, Layer, check_size

BLEND = {"normal": b"norm", "multiply": b"mul ", "screen": b"scrn", "overlay": b"over", "darken": b"dark", "lighten": b"lite", "dodge": b"div ",
         "burn": b"idiv", "hard-light": b"hLit", "soft-light": b"sLit", "add": b"lddg", "difference": b"diff", "exclusion": b"smud", "hue": b"hue ",
         "saturation": b"sat ", "color": b"colr", "luminosity": b"lum "}
FROM = {v: k for k, v in BLEND.items()}


def webp_available():
    from ..textlayout import GdkPixbuf
    return any(f.get_name() == "webp" and f.is_writable() for f in GdkPixbuf.Pixbuf.get_formats())


# -- PackBits

def _unpack(data, pos, sizes, w):
    out = np.zeros((len(sizes), w), np.uint8)
    for r, n in enumerate(sizes):
        end, x, i = pos + n, 0, pos
        row = bytearray(w)
        while i < end and x < w:
            b = data[i]
            i += 1
            if b < 128:
                k = min(b + 1, w - x)
                chunk = data[i:i + k]
                row[x:x + len(chunk)] = chunk
                x += b + 1
                i += b + 1
            elif b > 128:
                k = min(257 - b, w - x)
                if i < end:
                    row[x:x + k] = data[i:i + 1] * k
                x += 257 - b
                i += 1
        out[r] = np.frombuffer(row, np.uint8)
        pos = end
    return out


def _pack_row(row):
    """PackBits for one row, working on runs found with NumPy."""
    n = len(row)
    cut = np.flatnonzero(np.diff(row)) + 1
    starts = np.concatenate(([0], cut))
    ends = np.concatenate((cut, [n]))
    data = row.tobytes()
    out, lit = bytearray(), 0
    keep = np.flatnonzero(ends - starts >= 3)
    for k in keep:
        a, b = int(starts[k]), int(ends[k])
        while lit < a:
            m = min(128, a - lit)
            out.append(m - 1)
            out += data[lit:lit + m]
            lit += m
        while b - a >= 2:
            m = min(128, b - a)
            out.append(257 - m)
            out.append(data[a])
            a += m
        lit = a
    while lit < n:
        m = min(128, n - lit)
        out.append(m - 1)
        out += data[lit:lit + m]
        lit += m
    return bytes(out)


def _pack(plane):
    rows = [_pack_row(r) for r in plane]
    return struct.pack(f">{len(rows)}H", *map(len, rows)) + b"".join(rows)


class _In:
    def __init__(self, d):
        self.d, self.p = d, 0

    def take(self, n):
        if n < 0 or self.p + n > len(self.d):
            raise core.OfficeError("This PSD file is cut short or damaged.")
        self.p += n
        return self.d[self.p - n:self.p]

    def u(self, fmt):
        v = struct.unpack(">" + fmt, self.take(struct.calcsize(">" + fmt)))
        return v[0] if len(v) == 1 else v


def _plane(d, pos, size, w, h, depth):
    """One channel: 2-byte compression code, then data."""
    if w <= 0 or h <= 0 or size < 2:
        return np.zeros((max(0, h), max(0, w)), np.uint8)
    kind = struct.unpack(">H", d[pos:pos + 2])[0]
    pos += 2
    if depth == 16:                      # keep the high byte of every sample
        if kind == 1:
            return _unpack(d, pos + 2 * h, struct.unpack(f">{h}H", d[pos:pos + 2 * h]), w * 2)[:, ::2].copy()
        raw = d[pos:pos + size - 2]
        if kind in (2, 3):
            import zlib
            raw = zlib.decompressobj().decompress(raw, w * h * 2)
        if len(raw) < w * h * 2:
            raise core.OfficeError("This PSD file is cut short or damaged.")
        a = np.frombuffer(raw, ">u2", w * h).reshape(h, w)
        if kind == 3:
            a = np.cumsum(a, axis=1, dtype=np.uint16)
        return (a >> 8).astype(np.uint8)
    if kind == 1:
        sizes = struct.unpack(f">{h}H", d[pos:pos + 2 * h])
        return _unpack(d, pos + 2 * h, sizes, w)
    raw = d[pos:pos + size - 2]
    if kind in (2, 3):
        import zlib
        raw = zlib.decompressobj().decompress(raw, w * h * 2 + 16)
        a = np.frombuffer(raw, np.uint8)[:w * h * depth // 8].reshape(h, -1)
        if kind == 3:
            a = np.cumsum(a, axis=1, dtype=np.uint8)
        return a[:, :w].copy()
    if len(raw) < w * h:
        raise core.OfficeError("This PSD file is cut short or damaged.")
    return np.frombuffer(raw, np.uint8, w * h).reshape(h, w).copy()


def _surface(r, g, b, a):
    h, w = r.shape
    s = px.new(max(1, w), max(1, h))
    if w and h:
        px.premultiply(np.stack([b, g, r], -1), a, px.view(s))
        s.mark_dirty()
    return s


def read(path):
    with open(path, "rb") as f:
        d = f.read()
    i = _In(d)
    if i.take(4) != b"8BPS" or i.u("H") != 1:
        raise core.OfficeError("This is a large-document PSB or an unknown PSD version, which Office Elite cannot open.")
    i.take(6)
    channels, H, W, depth, mode = i.u("HIIHH")
    check_size(W, H)
    if depth not in (8, 16) or mode not in (1, 3):
        raise core.OfficeError("Office Elite opens 8-bit and 16-bit PSD files in RGB or greyscale. Convert this one to RGB first.")
    i.take(i.u("I"))
    res_end = i.u("I") + i.p
    out = ImageSession(W, H, blank=False)
    while i.p < res_end - 11:
        if i.take(4) != b"8BIM":
            break
        rid = i.u("H")
        n = i.u("B")
        i.take(n + (0 if n % 2 else 1))
        size = i.u("I")
        body = i.take(size + size % 2)
        if rid == 1005 and size >= 4:
            out.dpi = max(36, min(1200, round(struct.unpack(">I", body[:4])[0] / 65536)))
    i.p = res_end
    lm = i.u("I")
    lm_end = i.p + lm
    note = {"16-bit color was reduced to 8-bit."} if depth == 16 else set()
    layers = []
    if lm:
        size = i.u("I")
        if size == 0 and depth == 16:            # deep files keep their layers in a tagged block
            i.take(i.u("I"))
            while i.p + 12 <= lm_end:
                if i.take(4) not in (b"8BIM", b"8B64"):
                    break
                key, size = i.take(4), i.u("I")
                if key == b"Lr16":
                    break
                i.take(size + -size % 4)
                size = 0
        start = i.p
        if size:
            count = abs(i.u("h"))
            recs = []
            for _ in range(count):
                t, l, b, r, nch = i.u("iiiiH")
                ch = [i.u("hI") for _ in range(nch)]
                i.take(4)
                blend = i.take(4)
                opacity, clip, flags, _ = i.u("BBBB")
                extra = i.u("I") + i.p
                ms = i.u("I")
                me = i.p + ms
                mask = i.u("iiiiBB") if ms >= 18 else None
                i.p = me
                i.take(i.u("I"))
                n = i.u("B")
                name = i.take(n).decode("mac-roman", "replace")
                i.take((4 - (n + 1) % 4) % 4)
                tags = {}
                while i.p + 12 <= extra:
                    if i.take(4) not in (b"8BIM", b"8B64"):
                        break
                    key = i.take(4)
                    n = i.u("I")
                    tags[key] = i.take(n)
                    if i.p % 2 and i.p < extra:
                        i.p += 1
                i.p = extra
                recs.append((t, l, b, r, ch, blend, opacity, clip, flags, mask, name, tags))
            for t, l, b, r, ch, blend, opacity, clip, flags, mask, name, tags in recs:
                w, h = r - l, b - t
                planes, mp = {}, None
                if w > 0 and h > 0:
                    check_size(w, h)
                for cid, n in ch:
                    if cid == -2 and mask:
                        mp = _plane(d, i.p, n, mask[3] - mask[1], mask[2] - mask[0], depth)
                    elif cid >= -1:
                        planes[cid] = _plane(d, i.p, n, w, h, depth)
                    i.p += n
                if b"luni" in tags:
                    n = struct.unpack(">I", tags[b"luni"][:4])[0]
                    name = tags[b"luni"][4:4 + 2 * n].decode("utf-16-be", "replace").rstrip("\0")
                if any(k in tags for k in (b"lsct", b"lsdk")):
                    note.add("Layer groups were taken apart.")
                    continue
                if any(k in tags for k in (b"levl", b"curv", b"hue2", b"brit", b"blnc", b"expA", b"vibA", b"blwh", b"phfl", b"mixr", b"nvrt", b"post", b"thrs", b"selc", b"grdm")):
                    note.add("Adjustment layers were left out; the picture may look different.")
                    continue
                if b"TySh" in tags:
                    note.add("Text layers were turned into pixels.")
                if b"lfx2" in tags or b"lrFX" in tags:
                    note.add("Layer effects such as shadows were left out.")
                if clip:
                    note.add("Clipping masks were left out.")
                if w <= 0 or h <= 0:
                    planes, w, h, l, t = {}, 1, 1, 0, 0
                    planes[0] = np.zeros((1, 1), np.uint8)
                    planes[-1] = np.zeros((1, 1), np.uint8)
                full = np.full((h, w), 255, np.uint8)
                red = planes.get(0, full * 0)
                s = _surface(red, planes.get(1, red), planes.get(2, red), planes.get(-1, full))
                n = Layer(name or "Layer", s, l, t)
                n.opacity, n.visible = opacity / 255, not flags & 2
                blend = blend if blend in FROM or blend[::-1] not in FROM else blend[::-1]     # some writers swap the bytes
                if blend not in FROM and blend != b"pass":
                    note.add("Some blend modes became Normal.")
                n.blend = FROM.get(blend, "normal")
                if mp is not None and not mask[5] & 2:
                    m = px.new(s.get_width(), s.get_height(), cairo.FORMAT_A8)
                    v = px.view(m)
                    v[...] = mask[4]
                    y0, x0 = mask[0] - t, mask[1] - l
                    a, b2, c, e = max(0, y0), max(0, x0), min(v.shape[0], y0 + mp.shape[0]), min(v.shape[1], x0 + mp.shape[1])
                    if c > a and e > b2:
                        v[a:c, b2:e] = mp[a - y0:c - y0, b2 - x0:e - x0]
                    m.mark_dirty()
                    n.mask = m
                layers.append(n)
        i.p = start + size
    i.p = lm_end
    if not layers:
        kind = i.u("H")
        planes = []
        bw = W * depth // 8
        if kind == 1:
            sizes = struct.unpack(f">{H * channels}H", i.take(2 * H * channels))
            pos = i.p
            for c in range(channels):
                planes.append(_unpack(d, pos, sizes[c * H:(c + 1) * H], bw)[:, ::depth // 8].copy())
                pos += sum(sizes[c * H:(c + 1) * H])
        else:
            for c in range(channels):
                planes.append(np.frombuffer(i.take(bw * H), np.uint8).reshape(H, bw)[:, ::depth // 8].copy())
        r = planes[0]
        g, b = (planes[1], planes[2]) if channels >= 3 else (r, r)
        layers = [Layer("Background", _surface(r, g, b, np.full((H, W), 255, np.uint8)))]
    out.layers = layers
    out.active = len(layers) - 1
    out.report = sorted(note)
    return out


def write(s):
    head = b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, s.h, s.w, 8, 3)
    res = struct.pack(">IHHIHH", int(s.dpi * 65536), 1, 1, int(s.dpi * 65536), 1, 1)
    resources = b"8BIM" + struct.pack(">HHI", 1005, 0, len(res)) + res
    records, data = b"", b""
    for l in s.layers:
        c, a = px.straight(px.view(l.surf))
        h, w = a.shape
        chans = [(-1, a), (0, c[..., 2]), (1, c[..., 1]), (2, c[..., 0])]
        mask = b""
        if l.mask is not None:
            chans.append((-2, px.view(l.mask)))
            mask = struct.pack(">iiiiBBxx", l.y, l.x, l.y + h, l.x + w, 0, 0)
        info = b""
        for cid, plane in chans:
            body = struct.pack(">H", 1) + _pack(plane)
            info += struct.pack(">hI", cid, len(body))
            data += body
        name = l.name.encode("mac-roman", "replace")[:255]
        pname = bytes([len(name)]) + name
        pname += b"\0" * (-len(pname) % 4)
        uni = l.name.encode("utf-16-be")
        luni = struct.pack(">I", len(uni) // 2) + uni
        luni += b"\0" * (-len(luni) % 4)
        extra = struct.pack(">I", len(mask)) + mask + struct.pack(">I", 0) + pname + b"8BIMluni" + struct.pack(">I", len(luni)) + luni
        records += (struct.pack(">iiiiH", l.y, l.x, l.y + h, l.x + w, len(chans)) + info + b"8BIM" + BLEND.get(l.blend, b"norm")
                    + struct.pack(">BBBB", round(l.opacity * 255), 0, 0 if l.visible else 2, 0) + struct.pack(">I", len(extra)) + extra)
    body = struct.pack(">h", len(s.layers)) + records + data
    body += b"\0" * (len(body) % 2)
    layer_info = struct.pack(">I", len(body)) + body + struct.pack(">I", 0)
    c, _ = px.straight(px.view(s.flat((1, 1, 1))))
    rows = [_pack_row(r) for k in (2, 1, 0) for r in c[..., k]]
    merged = struct.pack(">H", 1) + struct.pack(f">{len(rows)}H", *map(len, rows)) + b"".join(rows)
    return head + struct.pack(">I", 0) + struct.pack(">I", len(resources)) + resources + struct.pack(">I", len(layer_info)) + layer_info + merged


def losses(s):
    out = []
    if any(l.text for l in s.layers):
        out.append("Text layers become pixels.")
    return out
