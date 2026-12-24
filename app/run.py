"""Starts Office Elite with the parts in this folder."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import importlib.util as _u  # noqa: E402
_s = _u.spec_from_file_location("office_elite.host", os.path.join(HERE, "office_elite", "host.py"))
host = _u.module_from_spec(_s)                             # by itself: the toolkit must not load before it is set up
_s.loader.exec_module(host)
sys.modules["office_elite.host"] = host                    # it remembers the system's own settings for the rest of the program

RT = str(host.RUNTIME)


def bundled():
    """Point the toolkit at the bundled parts."""
    e = os.environ
    for k in ("GTK_THEME", "GTK2_RC_FILES", "GTK_MODULES", "GTK_PATH", "GTK_EXE_PREFIX", "PYTHONPATH", "PYTHONHOME"):
        e.pop(k, None)
    if host.WINDOWS:
        lib = os.path.join(RT, "Library")
        e["PATH"] = os.pathsep.join([os.path.join(lib, "bin"), RT, e.get("PATH", "")])
        for d in (os.path.join(lib, "bin"), RT):
            os.add_dll_directory(d)
        e["GTK_CSD"] = "0"                                 # ordinary Windows title bars
        e["PANGOCAIRO_BACKEND"] = "fc"                     # the same type engine on both systems
    else:
        lib = RT
    share = os.path.join(lib, "share")
    if os.path.isdir(share):
        e["GI_TYPELIB_PATH"] = os.path.join(lib, "lib", "girepository-1.0")
        e["XDG_DATA_DIRS"] = os.pathsep.join([share] + ([] if host.WINDOWS else [e.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"]))
        e["GSETTINGS_SCHEMA_DIR"] = os.path.join(share, "glib-2.0", "schemas")
        if not host.WINDOWS:                               # on Windows the toolkit finds these beside its own files
            e["GTK_DATA_PREFIX"] = e["GTK_EXE_PREFIX"] = lib
            e["GTK_IM_MODULE_FILE"] = os.path.join(lib, "lib", "gtk-3.0", "3.0.0", "immodules.cache")
            e["GIO_MODULE_DIR"] = os.path.join(lib, "lib", "gio", "modules")
            cache = os.path.join(lib, "lib", "gdk-pixbuf-2.0", "2.10.0")
            e["GDK_PIXBUF_MODULE_FILE"] = pixbuf_cache(os.path.join(cache, "loaders.cache"), os.path.join(cache, "loaders"))
        fonts = host.plain(os.path.join(lib, "etc", "fonts"))
        if host.WINDOWS or not os.path.exists("/etc/fonts/fonts.conf"):
            e["FONTCONFIG_PATH"] = fonts
            e["FONTCONFIG_FILE"] = os.path.join(fonts, "fonts.conf")
        else:
            e["FONTCONFIG_PATH"] = "/etc/fonts"
            e["FONTCONFIG_FILE"] = "/etc/fonts/fonts.conf"


def pixbuf_cache(source, folder):
    """The list of picture formats names files by full path, so it is written for wherever this folder is now."""
    import tempfile
    from office_elite import core
    with open(source, encoding="utf-8") as f:
        text = f.read()
    text = text.replace("@LOADERS@", folder)
    d = core.state_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        p = d / "loaders.cache"
        if not p.exists() or p.read_text("utf-8") != text:
            core.atomic_write(p, text.encode())
        return str(p)
    except (OSError, core.OfficeError):
        fd, p = tempfile.mkstemp(suffix=".cache")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        return p


if os.path.isdir(RT):
    bundled()


def log():
    """Without a console, messages go to a small file that can be looked at when something goes wrong."""
    from office_elite import core
    try:
        core.state_dir().mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(core.state_dir() / "last-run.txt", "w", encoding="utf-8", buffering=1)
    except OSError:
        sys.stdout = sys.stderr = open(os.devnull, "w")


if __name__ == "__main__":
    if sys.stderr is None:
        log()
    from office_elite import app
    if os.environ.get("OE_PHONE"):
        from office_elite import phone
        phone.install(app)
    sys.exit(app.main())
