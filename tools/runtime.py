"""Collects everything the phone app carries: python3 runtime.py ARCH ENV NATIVE OUT
ENV: the toolkit from conda-forge; NATIVE: Xvfb, screen, libshim.so, us.xkm. OUT gets parts/ (unpacked on the phone at the first start) and jni/."""
import glob, hashlib, json, os, re, shutil, struct, subprocess, sys, tempfile

ARCH, ENV, NATIVE, OUT = sys.argv[1:5]
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DL = os.environ.get("DL", HERE + "/work/dl")
T = f"{ARCH}-linux-gnu-"
ENV = ENV.rstrip("/")
if os.path.isdir(OUT):
    shutil.rmtree(OUT)
P = OUT + "/parts"
os.makedirs(P)
shutil.copytree(HERE + "/app", P + "/app", ignore=shutil.ignore_patterns("__pycache__", "samples"))
keep = set()


def add(*pats, skip=None):
    for p in pats:
        got = glob.glob(f"{ENV}/{p}", recursive=True)
        if not got:
            raise SystemExit("nothing for " + p)
        for g in got:
            for f in ([g] if os.path.isfile(g) else [os.path.join(d, x) for d, _, fs in os.walk(g) for x in fs]):
                r = os.path.relpath(f, ENV)
                if not (skip and re.search(skip, r)):
                    keep.add(r)


add("bin/python3.12", "lib/python3.12", skip=r"__pycache__|\.orig$|/(test|tests|idlelib|tkinter|ensurepip|lib2to3|turtledemo|pydoc_data|distutils|config-3[^/]*)/|site-packages/(pip|setuptools|wheel|"
    r"pkg_resources|_distutils_hack|distutils-precedence)|\.(pyi|h|lib|a|pyx|pxd|c)$|_tkinter|_test|readline|numpy/(f2py|distutils)/|turtle\.py|dist-info/(?!METADATA)|"
    r"site-packages/(fontTools|fonttools|brotli|munkres|unicodedata2|pylab)|site-packages/PIL/_(avif|imagingtk)")
add("lib/gdk-pixbuf-2.0/2.10.0/loaders", "bin/tesseract", "share/tessdata/eng.traineddata", "share/tessdata/configs/tsv")
add(*(f"lib/girepository-1.0/{n}.typelib" for n in ("Atk-1.0", "GLib-2.0", "GModule-2.0", "GObject-2.0", "Gdk-3.0", "GdkPixbuf-2.0", "Gio-2.0", "Gtk-3.0", "HarfBuzz-0.0", "Pango-1.0", "PangoCairo-1.0",
      "Poppler-0.18", "cairo-1.0", "freetype2-2.0", "xlib-2.0", "PangoFc-1.0", "PangoFT2-1.0", "GdkX11-3.0", "fontconfig-2.0", "GLibUnix-2.0", "GioUnix-2.0")))
add("share/icons/hicolor/index.theme", "share/icons/Adwaita", skip=r"/cursors/|\.cur$|/(256x256|512x512|96x96)/")
add("share/glib-2.0/schemas")
add("etc/fonts", "share/fontconfig")
add("share/xkeyboard-config-2/rules", "share/xkeyboard-config-2/symbols/us", "share/xkeyboard-config-2/symbols/pc", "share/xkeyboard-config-2/symbols/inet", "share/xkeyboard-config-2/types",
    "share/xkeyboard-config-2/compat", "share/xkeyboard-config-2/keycodes")

# ---- libraries, followed to the end
names = {f: "lib/" + f for f in os.listdir(ENV + "/lib") if ".so" in f}
GLIBC = {"libc.so.6", "libm.so.6", "libdl.so.2", "libpthread.so.0", "librt.so.1", "libutil.so.1", "libresolv.so.2"}
LOADER = {"aarch64": "ld-linux-aarch64.so.1", "x86_64": "ld-linux-x86-64.so.2"}[ARCH]
shared = {"libfontconfig.so.1"}
for r in keep:
    if r.endswith(".typelib"):
        s = subprocess.run(["strings", f"{ENV}/{r}"], capture_output=True, text=True).stdout
        shared |= {x.split("/")[-1] for m in re.findall(r"[\w.+/-]+\.so[.\d]*(?:,[\w.+/-]+)*", s) for x in m.split(",")}
for n in shared:
    if n in names:
        keep.add(names[n])
    elif "poppler" in n or "gtk" in n:
        raise SystemExit("missing library " + n)
todo, done = [f"{ENV}/{r}" for r in keep if re.search(r"\.so[.\d]*$|^bin/", r)] + [NATIVE + "/Xvfb", NATIVE + "/screen"], set()
while todo:
    p = todo.pop()
    if p in done:
        continue
    done.add(p)
    if p.startswith(ENV + "/"):
        keep.add(os.path.relpath(p, ENV))
    for n in re.findall(r"NEEDED.*\[(.+?)\]", subprocess.run(["readelf", "-d", p], capture_output=True, text=True).stdout):
        beside = os.path.join(os.path.dirname(p), n)
        if n in names:
            todo.append(f"{ENV}/{names[n]}")
        elif os.path.exists(beside):
            todo.append(beside)
        elif n not in GLIBC and n != LOADER:
            raise SystemExit(f"{p} needs {n}, which is nowhere")
for r in sorted(keep):
    d = f"{P}/runtime/{r}"
    os.makedirs(os.path.dirname(d), exist_ok=True)
    shutil.copy2(f"{ENV}/{r}", d)
big = "libopenblas.so.0"
shutil.copy2(f"{ENV}/lib/{big}", f"{P}/runtime/lib/{big}")
for n in ("libblas.so.3", "libcblas.so.3", "liblapack.so.3", "libopenblasp-r0*.so"):
    for p in glob.glob(f"{P}/runtime/lib/{n}"):
        os.unlink(p)
        if "openblasp" not in p:                           # three names of one big library: small stand-ins that load it
            subprocess.run([T + "gcc", "-shared", "-o", p, "-x", "c", "/dev/null", "-Wl,--no-as-needed", f"-Wl,-soname,{n}", "-Wl,-rpath,$ORIGIN", f"-L{P}/runtime/lib", f"-l:{big}"], check=True)
for n in ("Xvfb", "screen"):
    shutil.copy2(f"{NATIVE}/{n}", f"{P}/runtime/bin/{n}")
shutil.copy2(NATIVE + "/libshim.so", P + "/runtime/lib/libshim.so")
shutil.copy2(NATIVE + "/us.xkm", P + "/runtime/share/us.xkm")
for f in glob.glob(f"{P}/runtime/lib/**/*.so*", recursive=True) + glob.glob(f"{P}/runtime/bin/*"):
    subprocess.run([T + "strip", "--strip-unneeded", f], capture_output=True)

# ---- the C library, with the three start-up calls that Android refuses answered "not available"
REFUSED = {"aarch64": (99, 293, 435), "x86_64": (273, 334, 435)}[ARCH]           # set_robust_list, rseq, clone3


def calm(b, loader=False):
    b, n = bytearray(b), 0
    refused = REFUSED + ((21,) if loader and ARCH == "x86_64" else ())            # there the loader also asks for access(), before anything can help it
    if ARCH == "aarch64":
        w = list(struct.unpack(f"<{len(b) // 4}I", b[:len(b) // 4 * 4]))
        for i, x in enumerate(w):
            if x in [0xD2800008 | nr << 5 for nr in refused]:                    # mov x8, #nr
                for j in range(i + 1, i + 14):
                    if w[j] == 0xD4000001:                                       # svc #0  ->  mov x0, #-38
                        struct.pack_into("<I", b, j * 4, 0x928004A0)
                        n += 1
                        break
                    if w[j] & 0xFFE0001F == 0xD2800008:
                        break
    else:
        for nr in refused:
            code = b"\xb8" + struct.pack("<I", nr)
            at = b.find(code)
            while at >= 0:
                j = b.find(b"\x0f\x05", at, at + 40)
                if j == at + 5:
                    b[at:at + 7] = b"\x48\xc7\xc0\xda\xff\xff\xff"               # mov rax, -38
                    n += 1
                elif j > 0:
                    b[at + 1:at + 5] = struct.pack("<I", 74)                     # fsync of nothing: also just an error
                    n += 1
                at = b.find(code, at + 7)
    return bytes(b), n


tmp = tempfile.mkdtemp()
subprocess.run(["dpkg-deb", "-x", f"{DL}/libc6_2.39-0ubuntu8_{'arm64' if ARCH == 'aarch64' else 'amd64'}.deb", tmp], check=True)
os.makedirs(P + "/runtime/c")
os.makedirs(f"{OUT}/jni")
patched = {}
for n in sorted(GLIBC | {LOADER}):
    src = glob.glob(f"{tmp}/usr/lib/{ARCH}-linux-gnu/{n}")[0]
    data, k = calm(open(src, "rb").read(), n == LOADER)
    patched[n] = k
    d = f"{OUT}/jni/libloader.so" if n == LOADER else f"{P}/runtime/c/{n}"
    open(d, "wb").write(data)
    os.chmod(d, 0o755)
shutil.copy2(f"{OUT}/jni/libloader.so", f"{P}/runtime/c/{LOADER}")
print("calls answered in the C library:", {k: v for k, v in patched.items() if v})
assert patched[LOADER] and patched["libc.so.6"]

sd = P + "/runtime/share/glib-2.0/schemas"
tool = shutil.which("glib-compile-schemas") or "/usr/lib/x86_64-linux-gnu/glib-2.0/glib-compile-schemas"
subprocess.run([tool, sd], check=True, capture_output=True)
for f in glob.glob(sd + "/*.xml") + glob.glob(sd + "/*.dtd"):
    os.unlink(f)
assert os.path.getsize(sd + "/gschemas.compiled") > 1000

# ---- lists with full paths are written for wherever the folder ends up
lines = open(f"{HERE}/tools/loaders.cache").read().replace('"lib/gdk-pixbuf-2.0/2.10.0/loaders/', '"@LOADERS@/')
shutil.copytree("/usr/lib/locale/C.utf8", P + "/runtime/c/locale/C.utf8")
open(f"{P}/runtime/lib/gdk-pixbuf-2.0/2.10.0/loaders.cache", "w").write(lines)
for m in re.findall(r"@LOADERS@/([\w.+-]+)", lines):
    assert os.path.exists(f"{P}/runtime/lib/gdk-pixbuf-2.0/2.10.0/loaders/{m}"), m
os.makedirs(f"{P}/runtime/lib/gtk-3.0/3.0.0", exist_ok=True)
open(f"{P}/runtime/lib/gtk-3.0/3.0.0/immodules.cache", "w").write("")
fc = f"{P}/runtime/etc/fonts/fonts.conf"
s = "\n".join(x for x in open(fc, encoding="utf-8").read().split("\n") if "/opt/" not in x and ENV not in x)
open(fc, "w").write(s.replace("</fontconfig>", "\t<dir>/system/fonts</dir>\n</fontconfig>"))
for f in glob.glob("/usr/share/fonts/truetype/liberation*/Liberation*-*.ttf"):
    if "Narrow" not in f:
        shutil.copy(f, P + "/app/assets/fonts")
shutil.copytree(HERE + "/app/samples", P + "/samples")
py = os.environ.get("PYTHON312", "python3.12")
for d in ("app", "runtime/lib/python3.12"):
    subprocess.run([py, "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash", "-s", os.path.abspath(P) + "/", f"{P}/{d}"], check=True)

# ---- licenses
owner, used = {}, {}
for m in glob.glob(ENV + "/conda-meta/*.json"):
    j = json.load(open(m))
    for f in j["files"]:
        owner[f] = j
for r in keep:
    if r in owner:
        used[owner[r]["name"]] = owner[r]
ld = P + "/licenses"
os.makedirs(ld)
shutil.copy(HERE + "/app/LICENSE", ld + "/Office Elite.txt")
rows = []
for n, j in sorted(used.items()):
    info = j["extracted_package_dir"] + "/info"
    about = json.load(open(info + "/about.json")) if os.path.exists(info + "/about.json") else {}
    first = lambda v: v[0] if isinstance(v, list) and v else v or ""
    rows.append((n, j["version"], j.get("license") or "", first(about.get("dev_url")) or first(about.get("home"))))
    if os.path.isdir(info + "/licenses"):
        shutil.copytree(info + "/licenses", f"{ld}/{n}")
shutil.copy(f"{tmp}/usr/share/doc/libc6/copyright", ld + "/glibc.txt")
for n, f in (("xorg-server", "xorg-server-21.1.12/COPYING"), ("libXfont2", "libXfont2-2.0.6/COPYING"), ("libfontenc", "libfontenc-1.1.8/COPYING"), ("libxcvt", "libxcvt-0.1.2/COPYING")):
    shutil.copy(f"{HERE}/work/display-{ARCH}/{f}", f"{ld}/{n}.txt")
shutil.copytree("/usr/share/doc/fonts-liberation", ld + "/liberation-fonts", ignore=lambda d, fs: [f for f in fs if f.endswith((".ttf", ".gz"))])
with open(ld + "/PARTS.txt", "w") as f:
    f.write("Office Elite is open source under the MIT License. This app also contains the parts below, built by the conda-forge project, each under its own license.\n"
            "Source code: at the address listed; build recipes: https://github.com/conda-forge. Poppler, which reads PDF pages, is under the GNU General Public License.\n\n")
    for r in rows + [("glibc", "2.39", "LGPL-2.1-or-later", "https://sourceware.org/glibc (tools/runtime.py lists the change made)"), ("xorg-server", "21.1.12", "MIT", "https://gitlab.freedesktop.org/xorg/xserver (change: native/display.patch)"),
                     ("libXfont2, libfontenc, libxcvt", "", "MIT", "https://gitlab.freedesktop.org/xorg/lib"), ("liberation-fonts", "2", "OFL-1.1", "https://github.com/liberationfonts/liberation-fonts"), ("inter", "4", "OFL-1.1", "https://github.com/rsms/inter")]:
        f.write("%-32s %-14s %-44s %s\n" % r)
shutil.rmtree(tmp)
h = hashlib.sha256()
n = 0
for d, ds, fs in os.walk(P):
    ds.sort()
    for f in sorted(fs):
        p = os.path.join(d, f)
        h.update(os.path.relpath(p, P).encode() + hashlib.sha256(open(p, "rb").read()).digest())
        n += 1
open(OUT + "/version", "w").write(h.hexdigest()[:16])
print(n, "files,", len(rows), "parts, version", h.hexdigest()[:16])
