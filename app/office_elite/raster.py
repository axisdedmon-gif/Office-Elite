"""Image session: layers, masks, blend modes, selection, reversible pixel and structure edits, output."""
import io
import json
import zlib

import cairo

from . import core
from .textlayout import GdkPixbuf, GLib, load_pixbuf, pixbuf_surface

BLENDS = [("normal", "Normal", cairo.OPERATOR_OVER), ("multiply", "Multiply", cairo.OPERATOR_MULTIPLY),
          ("screen", "Screen", cairo.OPERATOR_SCREEN), ("overlay", "Overlay", cairo.OPERATOR_OVERLAY),
          ("darken", "Darken", cairo.OPERATOR_DARKEN), ("lighten", "Lighten", cairo.OPERATOR_LIGHTEN),
          ("dodge", "Color dodge", cairo.OPERATOR_COLOR_DODGE), ("burn", "Color burn", cairo.OPERATOR_COLOR_BURN),
          ("hard-light", "Hard light", cairo.OPERATOR_HARD_LIGHT), ("soft-light", "Soft light", cairo.OPERATOR_SOFT_LIGHT),
          ("add", "Add", cairo.OPERATOR_ADD), ("difference", "Difference", cairo.OPERATOR_DIFFERENCE),
          ("exclusion", "Exclusion", cairo.OPERATOR_EXCLUSION), ("hue", "Hue", cairo.OPERATOR_HSL_HUE),
          ("saturation", "Saturation", cairo.OPERATOR_HSL_SATURATION), ("color", "Color", cairo.OPERATOR_HSL_COLOR),
          ("luminosity", "Luminosity", cairo.OPERATOR_HSL_LUMINOSITY)]
OPS = {k: o for k, _, o in BLENDS}
MAX_SIDE, MAX_PIXELS = 20000, 120_000_000


class Layer:
    __slots__ = ("id", "name", "surf", "x", "y", "opacity", "blend", "visible", "mask", "text", "proxy", "matrix")

    def __init__(self, name, surf, x=0, y=0):
        self.id, self.name, self.surf, self.x, self.y = core.new_id(), name, surf, x, y
        self.opacity, self.blend, self.visible, self.mask, self.text = 1.0, "normal", True, None, None
        self.proxy = None            # small stand-in shown while an adjustment is previewed
        self.matrix = None           # live free transform

    def clone(self, **kw):
        n = Layer.__new__(Layer)
        for s in Layer.__slots__:
            setattr(n, s, getattr(self, s))
        n.proxy = n.matrix = None
        for k, v in kw.items():
            setattr(n, k, v)
        return n

    @property
    def rect(self):
        return self.x, self.y, self.x + self.surf.get_width(), self.y + self.surf.get_height()


def check_size(w, h):
    if not (1 <= w <= MAX_SIDE and 1 <= h <= MAX_SIDE and w * h <= MAX_PIXELS):
        raise core.OfficeError("Images can be up to 20,000 pixels on a side and 120 megapixels in all.")


class ImageSession(core.Session):
    kind = "image"

    def __init__(self, w=1600, h=1000, fill="#ffffff", blank=True):
        super().__init__()
        self.undo.budget = 1200 << 20
        self.w, self.h, self.dpi = int(w), int(h), 150
        self.layers = []
        self.active = 0
        self.selection = None        # A8 surface the size of the image, or None
        self.on_reset = lambda: None
        self.on_damage = lambda box: None
        self.comp = None
        self.mips = []
        if blank:
            check_size(w, h)
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.w, self.h)
            if fill:
                from .textlayout import rgb
                cr = cairo.Context(s)
                cr.set_source_rgb(*rgb(fill))
                cr.paint()
            self.layers = [Layer("Background", s)]

    # -- storage: every layer is a PNG inside the file
    def to_json(self):
        return {"w": self.w, "h": self.h, "dpi": self.dpi, "active": self.active, "layers": [
            {"id": l.id, "name": l.name, "x": l.x, "y": l.y, "opacity": l.opacity, "blend": l.blend, "visible": l.visible,
             "mask": l.mask is not None, "text": l.text} for l in self.layers]}

    @staticmethod
    def _part(s, fast):
        if fast:                     # recovery copies favour speed over size
            head = json.dumps([s.get_width(), s.get_height(), s.get_stride(), int(s.get_format())]).encode() + b"\n"
            s.flush()
            return "raw", head + zlib.compress(bytes(s.get_data()), 1)
        if s.get_format() == cairo.FORMAT_A8:
            n = cairo.ImageSurface(cairo.FORMAT_ARGB32, s.get_width(), s.get_height())
            cr = cairo.Context(n)
            cr.mask_surface(s, 0, 0)
            s = n
        out = io.BytesIO()
        s.write_to_png(out)
        return "png", out.getvalue()

    def extra_parts(self, fast=False):
        out = {}
        for l in self.layers:
            ext, d = self._part(l.surf, fast)
            out[f"layers/{l.id}.{ext}"] = d
            if l.mask:
                ext, d = self._part(l.mask, fast)
                out[f"layers/{l.id}.mask.{ext}"] = d
        return out

    def load_extra(self, z):
        self._zip = z

    def _load_part(self, name, mask=False):
        z = self._zip
        if name + ".raw" in z.names:
            head, _, body = z.read(name + ".raw").partition(b"\n")
            w, h, stride, fmt = json.loads(head)
            check_size(w, h)
            d = zlib.decompressobj().decompress(body, stride * h)
            s = cairo.ImageSurface(cairo.Format(fmt), w, h)
            if s.get_stride() != stride or len(d) != stride * h:
                raise core.OfficeError("A layer in this image is damaged.")
            s.get_data()[:] = d
            s.mark_dirty()
            return s
        try:
            s = cairo.ImageSurface.create_from_png(io.BytesIO(z.read(name + ".png")))
        except (cairo.Error, MemoryError) as e:
            raise core.OfficeError("A layer in this image is damaged.") from e
        check_size(s.get_width(), s.get_height())
        n = cairo.ImageSurface(cairo.FORMAT_A8 if mask else cairo.FORMAT_ARGB32, s.get_width(), s.get_height())
        cr = cairo.Context(n)
        cr.set_source_surface(s, 0, 0)
        cr.paint()
        return n

    def load_json(self, d):
        self.w, self.h, self.dpi = int(d["w"]), int(d["h"]), d.get("dpi", 150)
        check_size(self.w, self.h)
        self.layers = []
        for x in d["layers"]:
            l = Layer(x["name"], self._load_part("layers/" + x["id"]), int(x["x"]), int(x["y"]))
            l.id, l.opacity, l.visible, l.text = x["id"], float(x["opacity"]), bool(x["visible"]), x.get("text")
            l.blend = x["blend"] if x["blend"] in OPS else "normal"
            if x.get("mask"):
                l.mask = self._load_part("layers/" + x["id"] + ".mask", True)
            self.layers.append(l)
        if not self.layers:
            raise core.OfficeError("This image has no layers.")
        self.active = max(0, min(len(self.layers) - 1, d.get("active", 0)))
        self._zip = None

    # -- compositing
    @property
    def layer(self):
        self.active = max(0, min(self.active, len(self.layers) - 1))
        return self.layers[self.active]

    def by_id(self, lid):
        return next((l for l in self.layers if l.id == lid), None)

    @staticmethod
    def paint_layer(cr, l, op=None):
        """Paint one layer at its place through its mask, blend mode and opacity."""
        cr.save()
        complex_ = l.mask is not None
        if complex_:
            cr.push_group()
        cr.save()
        if l.matrix is not None:
            cr.transform(l.matrix)
        cr.translate(l.x, l.y)
        if l.proxy is not None:
            s, k = l.proxy
            cr.scale(k, k)
        else:
            s = l.surf
        if complex_:
            cr.set_source_surface(s, 0, 0)
            if l.proxy is not None:
                cr.push_group()
                cr.set_source_surface(s, 0, 0)
                cr.paint()
                cr.pop_group_to_source()
                cr.scale(1 / l.proxy[1], 1 / l.proxy[1])
            cr.mask_surface(l.mask, 0, 0)
            cr.restore()
            cr.pop_group_to_source()
        else:
            cr.set_source_surface(s, 0, 0)
            cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.set_operator(op if op is not None else OPS[l.blend])
        if complex_ or l.matrix is not None or l.proxy is not None:
            cr.paint_with_alpha(l.opacity)
        elif l.opacity < 1:
            cr.paint_with_alpha(l.opacity)
        else:
            cr.paint()
        if not complex_:
            cr.restore()
        cr.restore()

    def compose(self, cr, layers=None):
        for l in (layers if layers is not None else self.layers):
            if l.visible:
                self.paint_layer(cr, l)

    def damage(self, box=None):
        """Recompose part of the cached picture and its half-size copies."""
        from . import pixels as px
        full = (0, 0, self.w, self.h)
        if self.comp is None or self.comp.get_width() != self.w or self.comp.get_height() != self.h:
            self.comp, self.mips, box = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.w, self.h), [], full
        if box is None:
            box = full
        x0, y0, x1, y1 = max(0, int(box[0]) - 1), max(0, int(box[1]) - 1), min(self.w, int(box[2]) + 2), min(self.h, int(box[3]) + 2)
        if x1 <= x0 or y1 <= y0:
            return
        cr = cairo.Context(self.comp)
        cr.rectangle(x0, y0, x1 - x0, y1 - y0)
        cr.clip()
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        self.compose(cr)
        self.comp.flush()
        src, b = self.comp, (x0, y0, x1, y1)
        for i in range(8):
            if src.get_width() <= 512 and src.get_height() <= 512:
                break
            if i < len(self.mips):
                px.halve(src, b, self.mips[i])
            else:
                self.mips.append(px.halve(src))
            src = self.mips[i]
            b = (b[0] // 2, b[1] // 2, b[2] // 2 + 1, b[3] // 2 + 1)
        self.on_damage((x0, y0, x1, y1))

    def flat(self, background=None):
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.w, self.h)
        cr = cairo.Context(s)
        if background:
            cr.set_source_rgb(*background)
            cr.paint()
        self.compose(cr)
        return s

    # -- reversible edits
    def _install(self, st):
        self.layers, self.active, self.w, self.h, self.selection = list(st[0]), st[1], st[2], st[3], st[4]
        self.damage()
        self.on_reset()

    def state(self):
        return [l.clone() for l in self.layers], self.active, self.w, self.h, self.selection

    def change(self, label, fn, merge=None):
        """Run fn() that replaces layers, sizes or the selection. Surfaces already in use are never modified by it."""
        before = self.state()
        try:
            out = fn()
        except BaseException:
            self._install(before)
            raise
        after = self.state()
        seen = {id(l.surf) for l in before[0]}
        cost = 4000 + sum(l.surf.get_stride() * l.surf.get_height() for l in after[0] if id(l.surf) not in seen)
        copies = lambda st: ([l.clone() for l in st[0]],) + st[1:]
        self.undo.push(label, lambda: self._install(copies(before)), lambda: self._install(copies(after)), merge, cost)
        self.damage()
        self.on_reset()
        return out

    def patch(self, label, layer, before, box, mask=False):
        """Record an in-place change of layer pixels. before is the untouched copy, box is in layer pixels."""
        from . import pixels as px
        x0, y0, x1, y1 = box
        surf = layer.mask if mask else layer.surf
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(surf.get_width(), x1), min(surf.get_height(), y1)
        if x1 <= x0 or y1 <= y0:
            return
        old = px.view(before)[y0:y1, x0:x1].copy()
        new = px.view(surf)[y0:y1, x0:x1].copy()
        lid = layer.id

        def put(data):
            l = self.by_id(lid)
            s = l.mask if mask else l.surf
            px.view(s)[y0:y1, x0:x1] = data
            s.mark_dirty()
            self.damage((l.x + x0, l.y + y0, l.x + x1, l.y + y1))
            self.on_reset()
        self.undo.push(label, lambda: put(old), lambda: put(new), cost=old.nbytes * 2)

    def set_selection(self, m, label="Selection"):
        from . import pixels as px
        if m is not None and px.bounds(m) is None:
            m = None
        if m is None and self.selection is None:
            return
        old = self.selection

        def put(v):
            self.selection = v
            self.on_reset()
        put(m)
        self.undo.push(label, lambda: put(old), lambda: put(m), cost=self.w * self.h if m else 100)

    def selection_for(self, l):
        """The selection moved into a layer's own pixel grid, or None."""
        if self.selection is None:
            return None
        s = cairo.ImageSurface(cairo.FORMAT_A8, l.surf.get_width(), l.surf.get_height())
        cr = cairo.Context(s)
        cr.set_source_surface(self.selection, -l.x, -l.y)
        cr.paint()
        return s

    def cover_canvas(self, l):
        """Give a layer pixels for the whole image so it can be painted anywhere. Not a visible change."""
        x0, y0, x1, y1 = l.rect
        a, b, c, d = min(x0, 0), min(y0, 0), max(x1, self.w), max(y1, self.h)
        if (a, b, c, d) == (x0, y0, x1, y1):
            return False
        for name, fmt in (("surf", cairo.FORMAT_ARGB32), ("mask", cairo.FORMAT_A8)):
            s = getattr(l, name)
            if s is None:
                continue
            n = cairo.ImageSurface(fmt, c - a, d - b)
            cr = cairo.Context(n)
            if name == "mask":
                cr.paint()
                cr.set_operator(cairo.OPERATOR_SOURCE)
                cr.rectangle(x0 - a, y0 - b, x1 - x0, y1 - y0)
                cr.clip()
            cr.set_source_surface(s, x0 - a, y0 - b)
            cr.paint()
            setattr(l, name, n)
        l.x, l.y = a, b
        return True

    def apply(self, label, fn, params=None):
        """Run a pixel function on the active layer inside the selection."""
        from . import pixels as px
        l = self.layer
        out = fn(l.surf, params or {}, 1)
        sel = self.selection_for(l)
        if sel is not None:
            out = px.mix(l.surf, out, sel)

        def go():
            i = self.active
            self.layers[i] = l.clone(surf=out, text=None)
        self.change(label, go)

    # -- output
    def print_pages(self):
        w, h = self.w * 72 / self.dpi, self.h * 72 / self.dpi

        def draw(cr):
            s = self.flat()
            cr.scale(72 / self.dpi, 72 / self.dpi)
            cr.set_source_surface(s, 0, 0)
            cr.paint()
        return [(w, h, draw)]

    def export_pdf(self):
        from .textlayout import write_pdf
        out = io.BytesIO()
        write_pdf(out, self.print_pages(), self.title)
        return out.getvalue()

    def export_flat(self, ext):
        if ext == "png":
            out = io.BytesIO()
            self.flat().write_to_png(out)
            return out.getvalue()
        from gi.repository import Gdk
        s = self.flat((1, 1, 1) if ext == "jpg" else None)
        pb = Gdk.pixbuf_get_from_surface(s, 0, 0, self.w, self.h)
        try:
            if ext == "jpg":
                bg = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, self.w, self.h)
                pb.copy_area(0, 0, self.w, self.h, bg, 0, 0) if not pb.get_has_alpha() else pb.composite(
                    bg, 0, 0, self.w, self.h, 0, 0, 1, 1, GdkPixbuf.InterpType.NEAREST, 255)
                ok, data = bg.save_to_bufferv("jpeg", ["quality"], ["92"])
            else:
                ok, data = pb.save_to_bufferv(ext, ["quality"], ["90"])
        except GLib.Error as e:
            raise core.OfficeError(f"This picture could not be written: {e.message}") from e
        return bytes(data)


def surface_from_bytes(data):
    """Decode a picture into an ARGB32 surface."""
    try:
        pb = load_pixbuf(data)
    except GLib.Error as e:
        raise core.OfficeError(f"This picture could not be read: {e.message}") from e
    check_size(pb.get_width(), pb.get_height())
    src = pixbuf_surface(pb)
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, pb.get_width(), pb.get_height())
    cr = cairo.Context(s)
    cr.set_source_surface(src, 0, 0)
    cr.paint()
    return s


def read_picture(path):
    with open(path, "rb") as f:
        s = surface_from_bytes(f.read())
    out = ImageSession(s.get_width(), s.get_height(), blank=False)
    out.layers = [Layer("Background", s)]
    return out
