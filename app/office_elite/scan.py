"""Scanning, straightening photos of paper, and reading the words on a page. No GTK here.

Scanners are reached through Windows (WIA) or, on Linux, SANE's `scanimage`; words are read by Tesseract on this PC, nothing is sent anywhere.
Pictures are numpy arrays, height x width x 3, 8 bits, red first.
"""
import csv
import io
import os
import re
import shutil
import subprocess
import tempfile

import numpy as np

from . import core, host

PAPERS = {"Letter": (612, 792), "Legal": (612, 1008), "A4": (595.28, 841.89), "A5": (419.53, 595.28), "Receipt": (227, 700)}
LOOKS = [("paper", "Clean paper"), ("gray", "Gray"), ("bw", "Black and white"), ("photo", "As it is")]


# ---------------------------------------------------------------- scanners

class Scanner:
    def __init__(self, name, title):
        self.name, self.title = name, title
        self._options = None

    def options(self):
        """{option: [values] or (low, high)} the scanner offers."""
        if self._options is None:
            r = _run(["scanimage", "-d", self.name, "-A"], 40)
            self._options = parse_options(r.stdout)
        return self._options

    @property
    def sources(self):
        v = self.options().get("source")
        return v if isinstance(v, list) else []


def parse_options(text):
    out = {}
    for m in re.finditer(r"^\s+(?:--([\w-]+)|-([xylt]))(?:\[=\([^)]*\)\])?\s+([^\[\n]+?)\s*(?:\(in steps[^)]*\))?\s*\[([^\]]*)\]", text, re.M):
        name, v, now = m.group(1) or m.group(2), m.group(3), m.group(4)
        if now in ("inactive", "read-only"):
            continue
        r = re.match(r"^(-?[\d.]+)\.\.(-?[\d.]+)", v)
        out[name] = (float(r.group(1)), float(r.group(2))) if r else [x.strip() for x in v.split("|")]
    return out


def _run(cmd, timeout, **kw):
    if cmd[0] == "tesseract":
        prog, data = host.tesseract()
        cmd = [prog] + cmd[1:]
        env = dict(kw.pop("env", None) or os.environ)
        if data:
            env["TESSDATA_PREFIX"], kw["cwd"] = os.path.split(data)[1], os.path.dirname(data)      # relative, so any folder name will do
        kw["env"] = env
    if not shutil.which(cmd[0]):
        raise core.OfficeError("Scanning needs the SANE tools of your Linux system. Install the package \u201csane-utils\u201d or "
                               "\u201csane-backends\u201d, whichever your system offers, then try again." if cmd[0] == "scanimage" else
                               "The word reader is missing from this copy. Unpack the downloaded zip again, with all of its files.")
    if cmd[0] == "scanimage":
        kw["env"] = host.clean_env()
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, text=kw.pop("text", True), **host.quiet(), **kw)
    except subprocess.TimeoutExpired:
        raise core.OfficeError(f"{os.path.basename(cmd[0])} did not answer in time.") from None


def scanners():
    """Every scanner SANE can see. A webcam that calls itself a scanner is left out."""
    if host.WINDOWS:
        return _windows_scanners()
    r = _run(["scanimage", "-f", "%d%t%v %m%t%t%n"], 60)
    out = []
    for line in r.stdout.splitlines():
        p = line.split("\t")
        if len(p) >= 2 and not p[0].startswith("v4l:"):
            out.append(Scanner(p[0], " ".join(p[1].split()) or p[0]))
    return out


class _WiaScanner(Scanner):
    """A scanner Windows knows. Windows itself keeps the settings within what the device can do."""

    def __init__(self, name, title, feeder):
        super().__init__(name, title)
        self._options = {"source": ["Flatbed", "Document feeder"] if feeder else ["Flatbed"]}


def _windows_scanners():
    d = tempfile.mkdtemp(prefix="office-elite-scan-")
    try:
        r = subprocess.run(host.wia_script(d) + ["-Do", "list"], capture_output=True, timeout=60, encoding="utf-8", errors="replace", **host.quiet())
    except (OSError, subprocess.TimeoutExpired):
        return []
    finally:
        shutil.rmtree(d, ignore_errors=True)
    out = []
    for line in r.stdout.splitlines():
        p = line.split("\t")
        if len(p) == 3:
            out.append(_WiaScanner(p[0], p[1], p[2].isdigit() and int(p[2]) & 1))
    return out


def pick(values, *words):
    """The first offered value that contains one of the words."""
    for w in words:
        for v in values if isinstance(values, list) else ():
            if w in v.lower():
                return v
    return None


def scan_command(sc, dpi, color, paper, source=None):
    o = sc.options()
    cmd = ["scanimage", "-d", sc.name, "--format=png"]
    res = o.get("resolution")
    if isinstance(res, list):
        nums = [float(re.match(r"[\d.]+", v).group()) for v in res if re.match(r"[\d.]+", v)]
        dpi = min(nums, key=lambda n: abs(n - dpi)) if nums else dpi
    elif res:
        dpi = max(res[0], min(res[1], dpi))
    if res:
        cmd += ["--resolution", "%g" % dpi]
    mode = pick(o.get("mode"), "color", "colour") if color else pick(o.get("mode"), "gray", "grey", "true")
    if mode:
        cmd += ["--mode", mode]
    if source and source in sc.sources:
        cmd += ["--source", source]
    if paper in PAPERS:
        for k, v in zip("xy", PAPERS[paper]):
            if isinstance(o.get(k), tuple):
                cmd += [f"-{k}", "%.1f" % min(o[k][1], v / 72 * 25.4)]
    return cmd, dpi


class Scan:
    """One running scan. poll() gives finished pages; cancel() stops the scanner."""

    def __init__(self, sc, dpi=300, color=True, paper="Letter", source=None):
        self.feeder = bool(source and re.search("feed|adf|duplex", source.lower()))
        self.dir = tempfile.mkdtemp(prefix="office-elite-scan-")
        self.out, env = None, None
        if host.WINDOWS:
            self.dpi, (w, h) = dpi, PAPERS.get(paper, (0, 0))
            cmd = host.wia_script(self.dir) + ["-Do", "scan", "-Id", sc.name, "-Dpi", str(dpi), "-Color", str(int(color)), "-W", str(w), "-H", str(h),
                                               "-Feeder", str(int(self.feeder)), "-Folder", self.dir]
        else:
            cmd, self.dpi = scan_command(sc, dpi, color, paper, source)
            env = host.clean_env()
        if host.WINDOWS:
            pass
        elif self.feeder:
            cmd += ["--batch=" + self.dir + "/p%04d.png"]
        else:
            self.out = open(self.dir + "/one.png", "wb")
        self.err = open(self.dir + "/messages", "w+", errors="replace")
        self.p = subprocess.Popen(cmd, stdout=self.out or subprocess.DEVNULL, stderr=self.err, cwd=self.dir, env=env, **host.quiet())
        self.given, self.problem = set(), None

    def poll(self):
        """(finished pages as PNG bytes, still running)"""
        going = self.p.poll() is None
        names = sorted(n for n in os.listdir(self.dir) if n.endswith(".png") and n not in self.given)
        if going:                                          # the last one may still be growing
            names = (names if host.WINDOWS else names[:-1]) if self.feeder else []
        pages = []
        for n in names:
            with open(os.path.join(self.dir, n), "rb") as f:
                d = f.read()
            self.given.add(n)
            if d[:4] == b"\x89PNG":
                pages.append(d)
        if not going and self.p.returncode and not pages and not self.given - {"one.png"}:
            self.err.seek(0)
            t = [x for x in self.err.read().splitlines() if x.strip() and "rogress" not in x]
            t = re.sub(r"^scanimage: ", "", t[-1]) if t else "the scanner stopped."
            if "cover" in t.lower() or "out of documents" in t.lower() or "jammed" in t.lower():
                t = {"c": "the scanner\u2019s cover is open.", "o": "there is no paper in the feeder.", "j": "the paper is jammed."}[
                    "c" if "cover" in t.lower() else "o" if "out of doc" in t.lower() else "j"]
            self.problem = "The scan did not work: " + t
        return pages, going

    def cancel(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(8)
            except subprocess.TimeoutExpired:
                self.p.kill()

    def close(self):
        self.cancel()
        self.err.close()
        if self.out:
            self.out.close()
        shutil.rmtree(self.dir, ignore_errors=True)


# ---------------------------------------------------------------- pictures of paper

def to_array(data, limit=5000):
    """Picture bytes as an upright array, no side longer than limit."""
    from gi.repository import GdkPixbuf
    from .pdfdoc import pixbuf_of
    pb = pixbuf_of(data)
    w, h = pb.get_width(), pb.get_height()
    k = limit / max(w, h)
    if k < 1:
        w, h = round(w * k), round(h * k)
        pb = pb.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
    n = pb.get_n_channels()
    a = np.frombuffer(pb.get_pixels(), np.uint8)
    a = np.lib.stride_tricks.as_strided(a, (h, w, n), (pb.get_rowstride(), n, 1))
    if n == 4:
        al = a[..., 3:].astype(np.uint16)
        return ((a[..., :3] * al + 255 * (255 - al)) // 255).astype(np.uint8)
    return a.copy()


def to_pixbuf(a):
    from gi.repository import GdkPixbuf, GLib
    a = np.ascontiguousarray(a)
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(a.tobytes()), GdkPixbuf.Colorspace.RGB, False, 8, a.shape[1], a.shape[0], a.shape[1] * 3)


def encode(a, look):
    """File bytes for a page: PNG for black and white, JPEG for the rest."""
    pb = to_pixbuf(a)
    if look == "bw":
        return bytes(pb.save_to_bufferv("png", [], [])[1])
    return bytes(pb.save_to_bufferv("jpeg", ["quality"], ["86"])[1])


def _gray(a):
    v = a[..., 0].astype(np.uint32) * 77 + a[..., 1].astype(np.uint32) * 151 + a[..., 2].astype(np.uint32) * 28
    return (v >> 8).astype(np.uint8)


def _box(a, r):
    """Mean over a (2r+1) square."""
    p = np.pad(a.astype(np.float32), r + 1, mode="edge")
    c = p.cumsum(0).cumsum(1)
    n = 2 * r + 1
    return (c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n])[:a.shape[0], :a.shape[1]] / (n * n)


def find_corners(a):
    """The sheet of paper in a photo: four corners as fractions, clockwise from the top left. The whole picture when unsure."""
    whole = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    k = max(1, max(a.shape[:2]) // 240)
    s = a[::k, ::k].astype(np.float32)
    g = _box(s.mean(2), 2)
    sat = s.max(2) - s.min(2)
    h, w = g.shape
    hist, edges = np.histogram(g, 64)                      # Otsu: the split between paper and what it lies on
    c, m = hist.cumsum(), (hist * (edges[:-1] + edges[1:]) / 2).cumsum()
    with np.errstate(divide="ignore", invalid="ignore"):
        v = (m[-1] * c / c[-1] - m) ** 2 / (c * (c[-1] - c))
    t = edges[int(np.nanargmax(np.where(np.isfinite(v), v, 0))) + 1]
    on = (_box((g > t) & (sat < 90), 3) > .5)
    lab = _largest(on)
    if lab is None:
        return whole
    share = lab.mean()
    ys, xs = np.nonzero(lab)
    p, q = xs + ys, xs - ys
    pts = [(xs[i], ys[i]) for i in (p.argmin(), q.argmax(), p.argmax(), q.argmin())]
    area = abs(sum(pts[i][0] * pts[(i + 1) % 4][1] - pts[(i + 1) % 4][0] * pts[i][1] for i in range(4))) / 2 / (w * h)
    if share < .15 or area < .15 or area > .97 or share / area < .8:
        return whole
    try:
        pts = _sides(lab, pts)
    except (np.linalg.LinAlgError, ValueError, TypeError):
        pass
    return [(float(min(1, max(0, x / (w - 1)))), float(min(1, max(0, y / (h - 1))))) for x, y in pts]


def _sides(lab, pts):
    """Corners where straight lines through the four edges meet; truer than single points."""
    h, w = lab.shape
    lines = []
    for k in range(4):                                     # top, right, bottom, left
        (x0, y0), (x1, y1) = pts[k], pts[(k + 1) % 4]
        a, b = ((x0, x1) if k % 2 == 0 else (y0, y1))
        a, b = min(a, b), max(a, b)
        t = np.arange(int(a + (b - a) * .1), int(b - (b - a) * .1) + 1)
        m = lab[:, t] if k % 2 == 0 else lab[t].T
        n = m.shape[0]
        e = m.argmax(0) + .6 if k in (0, 3) else n - 1 - m[::-1].argmax(0) - .6
        for _ in range(3):                                 # leave out fingers and folds
            p = np.polyfit(t, e, 1)
            r = np.abs(np.polyval(p, t) - e)
            keep = r <= max(1.0, 2 * np.median(r))
            if keep.sum() < 8:
                break
            t, e = t[keep], e[keep]
        lines.append(p)
    out = []
    for k in range(4):                                     # the corner before side k
        flat, up = (lines[k], lines[k - 1]) if k % 2 == 0 else (lines[k - 1], lines[k])
        y = (flat[0] * up[1] + flat[1]) / (1 - flat[0] * up[0])
        out.append((up[0] * y + up[1], y))
    if max(abs(a - c) + abs(b - d) for (a, b), (c, d) in zip(out, pts)) > (w + h) * .08:
        return pts
    return out


def _largest(on):
    """The largest connected bright area, with holes (the writing) filled along rows."""
    h, w = on.shape
    lab = np.where(on, np.arange(1, h * w + 1).reshape(h, w), 0)
    for _ in range(h + w):                                 # spread the highest number through each area
        n = lab.copy()
        for ax in (0, 1):
            for rev in (False, True):
                x = np.flip(n, ax) if rev else n
                x = x if ax == 0 else x.T
                run = np.zeros(x.shape[1], n.dtype)
                y = np.empty_like(x)
                for i in range(x.shape[0]):
                    run = np.where(x[i] > 0, np.maximum(run, x[i]), 0)
                    y[i] = run
                y = y if ax == 0 else y.T
                n = np.flip(y, ax) if rev else y
        if (n == lab).all():
            break
        lab = n
    ids, cnt = np.unique(lab[lab > 0], return_counts=True)
    return lab == ids[cnt.argmax()] if len(ids) else None


def straighten(a, corners, limit=3500):
    """The four-cornered part of a picture as a flat, upright rectangle."""
    if [tuple(map(float, c)) for c in corners] == [(0, 0), (1, 0), (1, 1), (0, 1)]:
        return a
    h, w = a.shape[:2]
    p = np.array([(x * (w - 1), y * (h - 1)) for x, y in corners], np.float64)
    d = lambda i, j: float(np.hypot(*(p[i] - p[j])))
    W, H = max(d(0, 1), d(3, 2)), max(d(0, 3), d(1, 2))
    shapes = [r for pw, ph in ((8.5, 11), (210, 297), (8.5, 14)) for r in (pw / ph, ph / pw)]
    r = min(shapes, key=lambda r: abs(np.log(W / H / r)))  # a known paper shape, seen at an angle
    if abs(W / H / r - 1) < .1:
        W, H = (W, W / r) if W / H < r else (H * r, H)
    k = min(1, limit / max(W, H))
    W, H = max(8, round(W * k)), max(8, round(H * k))
    q = np.array([(0, 0), (W - 1, 0), (W - 1, H - 1), (0, H - 1)], np.float64)
    m, b = [], []
    for (x, y), (u, v) in zip(q, p):                       # from the flat page back to the photo
        m += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        b += [u, v]
    c = np.append(np.linalg.solve(np.array(m), np.array(b)), 1)
    out = np.empty((H, W, 3), np.uint8)
    xs = np.arange(W, dtype=np.float64)
    for y0 in range(0, H, 256):                            # in bands, to stay small in memory
        ys = np.arange(y0, min(H, y0 + 256), dtype=np.float64)[:, None]
        z = c[6] * xs + c[7] * ys + 1
        u = np.clip((c[0] * xs + c[1] * ys + c[2]) / z, 0, w - 1.001).astype(np.float32)
        v = np.clip((c[3] * xs + c[4] * ys + c[5]) / z, 0, h - 1.001).astype(np.float32)
        i, j = u.astype(np.int32), v.astype(np.int32)
        fu, fv = (u - i)[..., None], (v - j)[..., None]
        i1, j1 = np.minimum(i + 1, w - 1), np.minimum(j + 1, h - 1)
        out[y0:y0 + len(ys)] = ((a[j, i] * (1 - fu) + a[j, i1] * fu) * (1 - fv) + (a[j1, i] * (1 - fu) + a[j1, i1] * fu) * fv + .5).astype(np.uint8)
    return out


def tilt(a):
    """How many degrees the lines of writing lean, for a scan laid slightly askew."""
    k = max(1, max(a.shape[:2]) // 900)
    g = _gray(a[::k, ::k]).astype(np.float32)
    ink = np.clip(_box(g, 12) - g - 12, 0, 60)
    h, w = ink.shape
    if ink.mean() < .3:
        return 0.0
    ys, xs = np.nonzero(ink > 20)
    if len(ys) < 200:
        return 0.0
    if len(ys) > 60000:
        s = np.linspace(0, len(ys) - 1, 60000).astype(int)
        ys, xs = ys[s], xs[s]

    def sharp(d):
        r = ys - (xs - w / 2) * np.tan(np.radians(d))
        n = np.bincount(np.clip(np.round(r + h * .3).astype(int), 0, int(h * 1.6)), minlength=10).astype(np.float64)
        return float((np.diff(n) ** 2).sum())
    best = max(np.arange(-6, 6.01, .5), key=sharp)
    best = max(np.arange(best - .4, best + .41, .1), key=sharp)
    return float(best) if abs(best) >= .15 and sharp(best) > sharp(0) * 1.08 else 0.0


def level(a, degrees):
    """Turn a picture by a small angle, filling the corners with paper."""
    if abs(degrees) < .1:
        return a
    import cairo
    import math
    h, w = a.shape[:2]
    buf = np.full((h, w, 4), 255, np.uint8)
    buf[..., :3] = a[..., ::-1]
    src = cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_RGB24, w, h)
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    cr = cairo.Context(out)
    cr.set_source_rgb(*(np.percentile(a.reshape(-1, 3)[::97], 90, axis=0) / 255))
    cr.paint()
    cr.translate(w / 2, h / 2)
    cr.rotate(-math.radians(degrees))
    cr.translate(-w / 2, -h / 2)
    cr.set_source_surface(src)
    cr.paint()
    out.flush()
    return np.ndarray((h, w, 4), np.uint8, out.get_data(), strides=(out.get_stride(), 4, 1))[..., 2::-1].copy()


def clean(a, look):
    """paper: shadows gone and the paper white, colors kept. gray, bw: the same without color. photo: untouched."""
    if look == "photo":
        return a
    h, w = a.shape[:2]
    k = max(1, max(h, w) // 500)
    s = a[::k, ::k].astype(np.float32)
    r = max(4, max(s.shape[:2]) // 28)
    out = np.empty_like(a)
    g = s.max(2)
    top = _box(g, r)
    for _ in range(2):                                     # the paper's own brightness: a mean that ignores ink
        top = _box(np.maximum(g, top * .97), r)
    top = np.maximum(top, 40)
    light = _grow(top, h, w)
    for c in range(3):
        # each color is lifted by the paper's brightness; whites clip, ink gets a little darker
        ratio = _grow(np.maximum(_box(np.maximum(s[..., c], _box(s[..., c], r) * .97), r), 40), h, w) if look != "paper" else light
        v = a[..., c].astype(np.float32) / ratio
        out[..., c] = np.clip((v - .18) / (.93 - .18), 0, 1) ** 1.12 * 255
    if look == "paper":                                    # take out a color cast of the lamp
        big = out.reshape(-1, 3)[::53].astype(np.float32)
        white = np.percentile(big, 80, axis=0)
        out = np.clip(out * (255 / np.maximum(white, 120)), 0, 255).astype(np.uint8)
        return out
    y = _gray(out)
    if look == "bw":
        y = np.where(y > 165, 255, 0).astype(np.uint8)
    return np.repeat(y[..., None], 3, 2)


def _grow(s, h, w):
    """Smooth enlargement of a small float picture."""
    H, W = s.shape
    y, x = np.linspace(0, H - 1, h, dtype=np.float32), np.linspace(0, W - 1, w, dtype=np.float32)
    j, i = np.minimum(y.astype(int), H - 2), np.minimum(x.astype(int), W - 2)
    fy, fx = (y - j)[:, None], (x - i)[None]
    r = s[:, i] * (1 - fx) + s[:, i + 1] * fx
    return (r[j] * (1 - fy) + r[j + 1] * fy).astype(np.float32)


def turn(a, degrees):
    return np.rot90(a, -(degrees // 90) % 4).copy()


# ---------------------------------------------------------------- reading words

def languages():
    r = _run(["tesseract", "--list-langs"], 20)
    return [x.strip() for x in (r.stdout + r.stderr).splitlines()[1:] if x.strip() and x.strip() != "osd" and " " not in x.strip()]


def read_words(png, language="eng"):
    """[(word, x, y, w, h)] in pixels of the picture, words grouped into lines so that boxes of a line match."""
    r = _run(["tesseract", "stdin", "stdout", "-l", language, "--dpi", "300", "tsv"], 240, input=png, text=False,
             env={**os.environ, "OMP_THREAD_LIMIT": "2"})
    if r.returncode:
        raise core.OfficeError("The words could not be read: " + r.stderr.decode("utf-8", "replace").strip()[-300:])
    lines = {}
    for row in csv.DictReader(io.StringIO(r.stdout.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE):
        t = (row.get("text") or "").strip()
        if row.get("level") == "5" and t and float(row["conf"]) > 25:
            k = tuple(int(row[c]) for c in ("block_num", "par_num", "line_num"))
            lines.setdefault(k, []).append((t, *(int(row[c]) for c in ("left", "top", "width", "height"))))
    out = []
    for ws in lines.values():
        y0, y1 = min(w[2] for w in ws), max(w[2] + w[4] for w in ws)
        out += [(t, x, y0, w, y1 - y0) for t, x, _, w, _ in ws]
    return out


def read_page(session, page, language="eng", dpi=300):
    """Words of a page as the page keeps them: (word, x, y, w, h, turn) in filed points."""
    s = session.picture(page, dpi, marks=False)
    buf = io.BytesIO()
    s.write_to_png(buf)
    return words_on(session, page, buf.getvalue(), language, dpi)


def words_on(session, page, png, language="eng", dpi=300):
    from .pdfdoc import inverse, map_box, turned
    k = 72 / dpi
    back = inverse(turned(*session.size(page), page.turn))
    return [(t, *(round(v, 2) for v in map_box(back, x * k, y * k, w * k, h * k)), page.turn) for t, x, y, w, h in read_words(png, language)]
