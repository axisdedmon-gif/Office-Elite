"""Presentation session: ordered slides of positioned objects, one renderer for editor, show, print and export."""
import io
import math

import cairo

from . import core, textmodel as tm
from .textlayout import FragSet, Look, default_font, draw_frag, draw_picture, media_surface, rgb, stack_paras, write_pdf

SIZES = {"16:9": (960, 540), "4:3": (720, 540), "16:10": (864, 540), "Portrait": (540, 720)}
THEMES = {
    "Silver": dict(bg="#ffffff", bg2="#e6eaef", title="#1f2a36", text="#2b3540", accent="#2a6cb0", soft="#d7e2ee"),
    "Graphite": dict(bg="#2a2f36", bg2="#15181c", title="#ffffff", text="#e3e8ed", accent="#6fb1ee", soft="#434b55"),
    "Paper": dict(bg="#ffffff", bg2="#ffffff", title="#15191e", text="#2f3842", accent="#c4511c", soft="#f1ece4"),
    "Midnight": dict(bg="#12233d", bg2="#0a1526", title="#ffffff", text="#dbe6f4", accent="#f2a600", soft="#24405f"),
    "Forest": dict(bg="#f7faf6", bg2="#dfeadd", title="#173d23", text="#26382b", accent="#2e7d4f", soft="#cfe3d2"),
}
LAYOUTS = [("title", "Title slide"), ("content", "Title and content"), ("two", "Two columns"), ("section", "Section heading"),
           ("picture", "Picture and caption"), ("title-only", "Title only"), ("blank", "Blank")]
SHAPES = ("rect", "round", "ellipse", "triangle", "star", "line", "arrow")
MARGIN = 7.0


def text_object(x, y, w, h, role=None, size=20, prompt="", align=None, valign="top", bold=False, paras=None, kind="text", **extra):
    attrs = {"align": align} if align else {}
    o = {"id": core.new_id(), "type": kind, "x": float(x), "y": float(y), "w": float(w), "h": float(h), "rot": 0.0,
         "paras": paras or (tm.Para((), attrs),), "size": size, "valign": valign, "fill": None, "stroke": None, "sw": 1.5}
    if role:
        o["role"] = role
    if prompt:
        o["prompt"] = prompt
    if bold:
        o["bold"] = True
    o.update(extra)
    return o


def layout_objects(name, W, H):
    m = W * .06
    title = lambda: text_object(m, H * .07, W - 2 * m, H * .15, "title", 34, "Click to add a title", valign="middle", bold=True)
    body = lambda x, w: text_object(x, H * .26, w, H * .64, "body", 20, "Click to add text",
                                    paras=(tm.Para((), {"list": "bullet"}),))
    if name == "title":
        return [text_object(W * .1, H * .27, W * .8, H * .24, "title", 46, "Click to add a title", "center", "bottom", True),
                text_object(W * .15, H * .55, W * .7, H * .16, "subtitle", 22, "Click to add a subtitle", "center")]
    if name == "content":
        return [title(), body(m, W - 2 * m)]
    if name == "two":
        w = (W - 2 * m - 24) / 2
        return [title(), body(m, w), body(m + w + 24, w)]
    if name == "section":
        return [text_object(m, H * .34, W - 2 * m, H * .2, "title", 42, "Section title", valign="bottom", bold=True),
                text_object(m, H * .56, W - 2 * m, H * .14, "subtitle", 20, "Short description")]
    if name == "picture":
        return [title(), text_object(W * .62, H * .28, W * .32, H * .56, "body", 18, "Caption", valign="middle")]
    if name == "title-only":
        return [title()]
    return []


def new_slide(layout, W, H):
    return {"id": core.new_id(), "layout": layout, "bg": None, "objects": tuple(layout_objects(layout, W, H)), "notes": ""}


def obj_to_json(o):
    d = dict(o)
    if "paras" in d:
        d["paras"] = [p.to_json() for p in d["paras"]]
    return d


def obj_from_json(d):
    o = dict(d)
    if "paras" in o:
        o["paras"] = tuple(tm.Para.from_json(p) for p in o["paras"])
    for k in ("x", "y", "w", "h"):
        o[k] = float(o[k])
    return o


def readable_on(color):
    """Black or white, whichever reads better on the color."""
    r, g, b = (c / 12.92 if c <= .04 else ((c + .055) / 1.055) ** 2.4 for c in rgb(color))
    return "#ffffff" if .2126 * r + .7152 * g + .0722 * b < .3 else "#15191e"


class BoxText(FragSet):
    """Text of one object placed inside its bounds, shrinking to fit when the object asks for it."""

    def __init__(self, o, theme, font):
        fill = theme.get(o.get("fill"), o.get("fill"))
        color = o.get("color") or (readable_on(fill) if fill else theme["title"] if o.get("role") == "title" else theme["text"])
        base = {"size": o.get("size", 20), "b": o.get("bold", False), "sa": o.get("size", 20) * .28, "ls": 1.08}
        inset = MARGIN + (min(o["w"], o["h"]) * .1 if o["type"] in ("ellipse", "star", "triangle") else 0)
        w = max(10, o["w"] - 2 * inset)
        room = o["h"] - 2 * MARGIN
        items = [((i,), p) for i, p in enumerate(o["paras"])]
        scale = 1.0
        while True:
            self.look = Look({"body": base}, o.get("font") or font, scale, color)
            frags, bottom = stack_paras(items, o["x"] + inset, 0, w, self.look)
            if bottom <= room + .5 or o["type"] == "text" and not o.get("role") or scale < .42:
                break
            scale = round(scale * .94, 3)
        self.height = bottom
        self.scale = scale
        dy = {"top": MARGIN, "middle": max(MARGIN, (o["h"] - bottom) / 2), "bottom": max(MARGIN, o["h"] - bottom - MARGIN)}[
            o.get("valign", "top")]
        for f in frags:
            f.y += o["y"] + dy
        super().__init__(frags)


def shape_path(cr, o):
    x, y, w, h, t = o["x"], o["y"], o["w"], o["h"], o["type"]
    cr.new_path()
    if t == "round":
        r = min(w, h) * .16
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
        cr.close_path()
    elif t == "ellipse":
        cr.save()
        cr.translate(x + w / 2, y + h / 2)
        cr.scale(max(w, .01) / 2, max(h, .01) / 2)
        cr.arc(0, 0, 1, 0, 2 * math.pi)
        cr.restore()
        cr.close_path()
    elif t == "triangle":
        cr.move_to(x + w / 2, y)
        cr.line_to(x + w, y + h)
        cr.line_to(x, y + h)
        cr.close_path()
    elif t == "star":
        for k in range(10):
            r = 1 if k % 2 == 0 else .4
            cr.line_to(x + w / 2 * (1 + r * math.sin(k * math.pi / 5)), y + h / 2 * (1 - r * math.cos(k * math.pi / 5)))
        cr.close_path()
    elif t in ("line", "arrow"):
        ya, yb = (y + h, y) if o.get("flip") else (y, y + h)
        cr.move_to(x, ya)
        cr.line_to(x + w, yb)
    else:
        cr.rectangle(x, y, w, h)


class SlideSession(core.Session):
    kind = "presentation"

    def __init__(self):
        super().__init__()
        self.w, self.h = SIZES["16:9"]
        self.theme, self.font, self.fade = "Silver", default_font(), False
        self.slides = (new_slide("title", self.w, self.h),)
        self.current = 0
        self._text = {}
        self.on_reset = lambda: None

    # -- storage
    def to_json(self):
        return {"size": [self.w, self.h], "theme": self.theme, "font": self.font, "fade": self.fade, "current": self.current,
                "slides": [{**s, "objects": [obj_to_json(o) for o in s["objects"]]} for s in self.slides]}

    def load_json(self, d):
        self.w, self.h = d["size"]
        self.theme, self.font, self.fade = d["theme"], d["font"], d.get("fade", False)
        self.slides = tuple({"id": s["id"], "layout": s.get("layout", "blank"), "bg": s.get("bg"), "notes": s.get("notes", ""),
                             "objects": tuple(obj_from_json(o) for o in s["objects"])} for s in d["slides"])
        if not self.slides:
            raise core.OfficeError("This presentation has no slides.")
        self.current = max(0, min(len(self.slides) - 1, int(d.get("current", 0))))

    def used_media(self):
        out = set()
        for s in self.slides:
            for o in s["objects"]:
                if o["type"] == "image":
                    out.add(o["m"])
                out |= tm.used_media(o["paras"]) if o.get("paras") else set()
        return out

    # -- edits
    @property
    def slide(self):
        self.current = max(0, min(self.current, len(self.slides) - 1))
        return self.slides[self.current]

    @property
    def colors(self):
        return THEMES.get(self.theme, THEMES["Silver"])

    def set_slides(self, slides, label, merge=None, current=None, restore=None):
        slides = tuple(slides)
        old, at, now = self.slides, self.current, self.current if current is None else current

        def put(v, c):
            self.slides, self.current = v, c
            self.on_reset()

        def undo():
            put(old, at)
            if restore:
                restore(0)

        def redo():
            put(slides, now)
            if restore:
                restore(1)
        self.slides, self.current = slides, now
        self.undo.push(label, undo, redo, merge, cost=2000 + 8 * len(slides))

    def set_slide(self, i, changes, label, merge=None, restore=None):
        s = list(self.slides)
        s[i] = {**s[i], **changes}
        self.set_slides(s, label, merge, restore=restore)

    def set_deck(self, label, **kw):
        old = {k: getattr(self, k) for k in kw}
        slides_old = self.slides
        slides_new = self.slides
        if "w" in kw and (kw["w"], kw["h"]) != (self.w, self.h):
            kx, ky = kw["w"] / self.w, kw["h"] / self.h
            k = min(kx, ky)
            out = []
            for s in self.slides:
                obs = []
                for o in s["objects"]:
                    n = dict(o)
                    if o["type"] == "image":           # pictures keep their proportions
                        n["w"], n["h"] = o["w"] * k, o["h"] * k
                        n["x"] = (o["x"] + o["w"] / 2) * kx - n["w"] / 2
                        n["y"] = (o["y"] + o["h"] / 2) * ky - n["h"] / 2
                    else:
                        n["x"], n["w"], n["y"], n["h"] = o["x"] * kx, o["w"] * kx, o["y"] * ky, o["h"] * ky
                    obs.append(n)
                out.append({**s, "objects": tuple(obs)})
            slides_new = tuple(out)

        def put(vals, slides):
            for k, v in vals.items():
                setattr(self, k, v)
            self.slides = slides
            self._text.clear()
            self.on_reset()
        put(kw, slides_new)
        self.undo.push(label, lambda: put(old, slides_old), lambda: put(kw, slides_new))

    # -- drawing
    def text_of(self, o):
        """Cached text placement. Objects are replaced, never changed, so identity is the key."""
        key = id(o)
        hit = self._text.get(key)
        if hit is None or hit[0] is not o:
            if len(self._text) > 400:
                self._text.clear()
            hit = self._text[key] = (o, BoxText(o, self.colors, self.font))
        return hit[1]

    def paint_color(self, c):
        return rgb(self.colors.get(c, c))

    def draw_background(self, cr, s):
        if s.get("bg"):
            cr.set_source_rgb(*self.paint_color(s["bg"]))
        else:
            g = cairo.LinearGradient(0, 0, self.w * .3, self.h)
            g.add_color_stop_rgb(0, *rgb(self.colors["bg"]))
            g.add_color_stop_rgb(1, *rgb(self.colors["bg2"]))
            cr.set_source(g)
        cr.rectangle(0, 0, self.w, self.h)
        cr.fill()

    def draw_object(self, cr, o, prompts=False):
        cr.save()
        if o.get("rot"):
            cx, cy = o["x"] + o["w"] / 2, o["y"] + o["h"] / 2
            cr.translate(cx, cy)
            cr.rotate(math.radians(o["rot"]))
            cr.translate(-cx, -cy)
        if o["type"] == "image":
            draw_picture(cr, media_surface(self.media, o["m"]), o["x"], o["y"], o["w"], o["h"])
        else:
            shape_path(cr, o)
            if o.get("fill") and o["type"] not in ("line", "arrow"):
                cr.set_source_rgb(*self.paint_color(o["fill"]))
                cr.fill_preserve()
            if o.get("stroke") and o.get("sw", 1.5) > 0:
                cr.set_source_rgb(*self.paint_color(o["stroke"]))
                cr.set_line_width(o.get("sw", 1.5))
                cr.set_line_join(cairo.LINE_JOIN_ROUND)
                cr.stroke()
                if o["type"] == "arrow":
                    self._arrow_head(cr, o)
            cr.new_path()
        if o.get("paras"):
            if any(len(p) for p in o["paras"]):
                for f in self.text_of(o).frags:
                    draw_frag(cr, f, self.media)
            elif prompts and o.get("prompt"):
                ghost = {**o, "paras": tuple(tm.Para([(o["prompt"], {"color": "#8b97a5"})], p.attrs) for p in o["paras"][:1]),
                         "bold": False}
                for f in BoxText(ghost, self.colors, self.font).frags:
                    draw_frag(cr, f, self.media)
        cr.restore()

    def _arrow_head(self, cr, o):
        dy = -o["h"] if o.get("flip") else o["h"]
        x, y = o["x"] + o["w"], o["y"] if o.get("flip") else o["y"] + o["h"]
        a, n = math.atan2(dy, o["w"]), 6 + o.get("sw", 1.5) * 3
        cr.move_to(x + math.cos(a) * n * .3, y + math.sin(a) * n * .3)
        for s in (2.65, -2.65):
            cr.line_to(x + n * math.cos(a + s), y + n * math.sin(a + s))
        cr.close_path()
        cr.fill()

    def draw_slide(self, cr, s, prompts=False, skip=None):
        cr.save()
        cr.rectangle(0, 0, self.w, self.h)
        cr.clip()
        self.draw_background(cr, s)
        for o in s["objects"]:
            if o["id"] != skip:
                self.draw_object(cr, o, prompts)
        cr.restore()

    # -- output
    def print_pages(self):
        return [(self.w, self.h, lambda cr, s=s: self.draw_slide(cr, s)) for s in self.slides]

    def export_pdf(self):
        out = io.BytesIO()
        write_pdf(out, self.print_pages(), self.title)
        return out.getvalue()

    def export_png(self, i, width=1920):
        k = width / self.w
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, width, round(self.h * k))
        cr = cairo.Context(surf)
        cr.scale(k, k)
        self.draw_slide(cr, self.slides[i])
        out = io.BytesIO()
        surf.write_to_png(out)
        return out.getvalue()
