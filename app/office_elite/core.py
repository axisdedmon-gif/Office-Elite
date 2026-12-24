"""Shared document services: sessions, undo, native storage, atomic saves, recovery, preferences.

Nothing in this module imports GTK, so every service can be tested without a display.
"""
import hashlib
import io
import json
import os
import re
import stat
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from . import VERSION, host

FORMAT_VERSION = 1
KINDS = {
    # kind: (extension, mimetype, human name)
    "document": (".oedoc", "application/x-office-elite-document", "Document"),
    "spreadsheet": (".oesheet", "application/x-office-elite-spreadsheet", "Spreadsheet"),
    "presentation": (".oeslides", "application/x-office-elite-presentation", "Presentation"),
    "image": (".oeimage", "application/x-office-elite-image", "Image"),
    "pdf": (".oepdf", "application/x-office-elite-pdf", "PDF"),            # recovery drafts only; PDFs save as PDF
}
OPENXML = {"docx": "document", "xlsx": "spreadsheet", "pptx": "presentation"}
# what Save As offers, the default first
SAVE_AS = {"document": [(".docx", "Word document"), (".oedoc", "Office Elite document")],
           "spreadsheet": [(".xlsx", "Excel workbook"), (".oesheet", "Office Elite spreadsheet")],
           "presentation": [(".pptx", "PowerPoint presentation"), (".oeslides", "Office Elite presentation")],
           "image": [(".oeimage", "Office Elite image")], "pdf": [(".pdf", "PDF")]}
MAX_ENTRY = 1 << 30          # refuse to inflate a single archive member above 1 GiB
MAX_TOTAL = 3 << 30


class OfficeError(Exception):
    """An error with a message meant for the person using the program."""


class ConflictError(OfficeError):
    """The file on disk changed since it was opened or last saved."""


def new_id():
    return uuid.uuid4().hex[:12]


# ---------------------------------------------------------------- directories

def _xdg(var, default):
    value = os.environ.get(var, "")
    return Path(value) if value.startswith("/") else Path.home() / default


def config_dir():
    return host.settings_dir() or _xdg("XDG_CONFIG_HOME", ".config") / "office-elite"


def state_dir():
    return host.drafts_dir() or _xdg("XDG_STATE_HOME", ".local/state") / "office-elite"


def recovery_dir():
    return state_dir() / "recovery"


def documents_dir():
    """The person's XDG Documents folder, read from user-dirs.dirs."""
    if host.WINDOWS:
        p = host.documents()
        return p if p.is_dir() else Path.home()
    try:
        text = (_xdg("XDG_CONFIG_HOME", ".config") / "user-dirs.dirs").read_text("utf-8")
        m = re.search(r'^XDG_DOCUMENTS_DIR="(.*)"', text, re.M)
        if m:
            p = Path(m.group(1).replace("$HOME", str(Path.home())))
            if p.is_dir():
                return p
    except OSError:
        pass
    p = Path.home() / "Documents"
    return p if p.is_dir() else Path.home()


# ---------------------------------------------------------------- atomic files

def atomic_write(path, data):
    """Write bytes (or call data(fileobj)) through a temp file in the same directory.

    The previous file is untouched unless every byte reached the disk.
    """
    path = Path(os.path.realpath(path))        # save through symlinks, keep the link
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
        exists = True
    except FileNotFoundError:
        umask = os.umask(0)
        os.umask(umask)
        mode, exists = 0o666 & ~umask, False
    if exists and not os.access(path, os.W_OK):
        raise OfficeError(f"\u201c{path.name}\u201d is read-only. Use Save As to keep your work somewhere else.")
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".~" + path.name[:40] + ".", dir=path.parent)
        with os.fdopen(fd, "wb") as f:
            if callable(data):
                data(f)
            else:
                f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        tmp = None
        try:
            d = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
        except OSError:
            pass
    except OSError as e:
        raise OfficeError(f"Could not write \u201c{path.name}\u201d: {e.strerror or e}. "
                          "The previous file, if there was one, is unchanged.") from e
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def disk_signature(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return None


# ---------------------------------------------------------------- safe zip reading

class SafeZip:
    """Read-only zip wrapper with size limits. Member names are never used as paths."""

    def __init__(self, source):
        try:
            self.z = zipfile.ZipFile(source)
        except (zipfile.BadZipFile, OSError) as e:
            raise OfficeError("This file is damaged or is not the type its name says.") from e
        self.names = set(self.z.namelist())
        if sum(i.file_size for i in self.z.infolist()) > MAX_TOTAL:
            raise OfficeError("This file expands to more than 3 GB, so it was not opened.")

    def read(self, name):
        try:
            info = self.z.getinfo(name)
            if info.file_size > MAX_ENTRY:
                raise OfficeError("Part of this file is too large to open safely.")
            with self.z.open(info) as f:
                data = f.read(MAX_ENTRY + 1)
        except KeyError:
            raise OfficeError(f"This file is missing a required part ({name}).") from None
        except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, NotImplementedError) as e:
            raise OfficeError(f"This file is damaged: {name} could not be read.") from e
        except Exception as e:             # zlib.error
            raise OfficeError(f"This file is damaged: {name} could not be read.") from e
        return data

    def close(self):
        self.z.close()


# ---------------------------------------------------------------- media

IMAGE_MAGIC = [(b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF8", "gif"),
               (b"BM", "bmp"), (b"II*\x00", "tiff"), (b"MM\x00*", "tiff")]


def sniff_image(data):
    for magic, ext in IMAGE_MAGIC:
        if data.startswith(magic):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if b"<svg" in data[:2000]:
        return "svg"
    return None


class Media:
    """Content-addressed store of embedded pictures. Files hold the bytes, not links."""

    def __init__(self):
        self.items = {}

    def add(self, data):
        ext = sniff_image(data)
        if not ext:
            raise OfficeError("That file is not a picture Office Elite can read.")
        key = hashlib.sha256(data).hexdigest()[:24] + "." + ext
        self.items[key] = data
        return key

    def get(self, key):
        return self.items.get(key)


# ---------------------------------------------------------------- native container

def pack_native(kind, content, media=None, extra=None, fast=False):
    """Serialise one item. A zip holding mimetype, manifest.json, content.json and media/."""
    ext, mime, _ = KINDS[kind]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1 if fast else 6) as z:
        z.writestr(zipfile.ZipInfo("mimetype"), mime)
        z.writestr("manifest.json", json.dumps({
            "application": "Office Elite", "applicationVersion": VERSION,
            "format": kind, "formatVersion": FORMAT_VERSION}, indent=1))
        z.writestr("content.json", json.dumps(content, ensure_ascii=False, separators=(",", ":")))
        for name, data in (media or {}).items():
            z.writestr(zipfile.ZipInfo("media/" + name), data)
        for name, data in (extra or {}).items():
            z.writestr(zipfile.ZipInfo(name), data)
    return out.getvalue()


MIGRATIONS = {}   # (kind, from_version): function(content) -> content at from_version + 1


def unpack_native(source):
    """Return (kind, content, media dict, SafeZip)."""
    z = SafeZip(source)
    try:
        manifest = json.loads(z.read("manifest.json"))
        kind, version = manifest["format"], int(manifest["formatVersion"])
        if kind not in KINDS:
            raise OfficeError("This Office Elite file holds a content type this version does not know.")
        if version > FORMAT_VERSION:
            raise OfficeError("This file was made by a newer Office Elite. Update the program to open it.")
        content = json.loads(z.read("content.json"))
    except (ValueError, KeyError, TypeError) as e:
        raise OfficeError("This Office Elite file is damaged and could not be read.") from e
    while version < FORMAT_VERSION:
        content = MIGRATIONS[(kind, version)](content)
        version += 1
    media = {n[6:]: z.read(n) for n in z.names if n.startswith("media/") and n != "media/"}
    return kind, content, media, z


# ---------------------------------------------------------------- undo

class UndoStack:
    """Reversible commands. Each entry is (label, undo, redo, merge_key, cost)."""

    def __init__(self, limit=500, budget=700 << 20):
        self.done, self.undone = [], []
        self.limit, self.budget = limit, budget
        self._serial = 0
        self.state = 0            # identifies the current content revision
        self.on_change = lambda: None

    def push(self, label, undo, redo, merge=None, cost=0):
        self.undone.clear()
        before = self.state
        self._serial += 1
        self.state = self._serial
        now = time.monotonic()
        if (merge is not None and self.done and self.done[-1]["merge"] == merge
                and now - self.done[-1]["time"] < 2.0):
            last = self.done[-1]
            last["redo"], last["time"], last["after"] = redo, now, self.state
        else:
            self.done.append(dict(label=label, undo=undo, redo=redo, merge=merge, cost=cost,
                                  time=now, before=before, after=self.state))
            total = sum(e["cost"] for e in self.done)
            while len(self.done) > self.limit or (total > self.budget and len(self.done) > 1):
                total -= self.done.pop(0)["cost"]
        self.on_change()

    def seal(self):
        """Stop the next edit from merging into the last one."""
        if self.done:
            self.done[-1]["merge"] = None

    def undo(self):
        if not self.done:
            return False
        e = self.done.pop()
        e["undo"]()
        e["merge"] = None
        self.undone.append(e)
        self.state = e["before"]
        self.on_change()
        return True

    def redo(self):
        if not self.undone:
            return False
        e = self.undone.pop()
        e["redo"]()
        self.done.append(e)
        self.state = e["after"]
        self.on_change()
        return True

    @property
    def can_undo(self):
        return bool(self.done)

    @property
    def can_redo(self):
        return bool(self.undone)


def splice_diff(old, new):
    """Smallest (index, removed, added) turning tuple old into new, compared by identity."""
    n = min(len(old), len(new))
    i = 0
    while i < n and old[i] is new[i]:
        i += 1
    j = 0
    while j < n - i and old[-1 - j] is new[-1 - j]:
        j += 1
    return i, old[i:len(old) - j], new[i:len(new) - j]


# ---------------------------------------------------------------- sessions

class Session:
    """One open item: its type, path, dirty state, history and saved revision."""
    kind = None

    def __init__(self):
        self.id = new_id()
        self.path = None
        self.name = None                 # suggested name when there is no path yet
        self.folder = None
        self.media = Media()
        self.undo = UndoStack()
        self.saved_state = 0
        self.signature = None
        self.report = []                 # what an import could not keep
        self.autosaved_state = 0
        self.recovered = False
        self.foreign = False             # opened from another program's file and not saved here yet

    # subclasses implement these three
    def to_json(self):
        raise NotImplementedError

    def load_json(self, content):
        raise NotImplementedError

    def used_media(self):
        return set()

    def extra_parts(self, fast=False):
        return {}

    def load_extra(self, z):
        pass

    @property
    def dirty(self):
        return self.recovered or self.undo.state != self.saved_state

    @property
    def title(self):
        if self.path:
            return Path(self.path).name
        return self.name or "Untitled " + KINDS[self.kind][2]

    def pack(self, fast=False):
        media = {k: v for k, v in self.media.items.items() if k in self.used_media()}
        return pack_native(self.kind, self.to_json(), media, self.extra_parts(fast), fast)

    def save(self, path=None, force=False):
        target = str(path or self.path)
        same = self.path and os.path.realpath(target) == os.path.realpath(self.path)
        if same and not force and self.signature and disk_signature(target) not in (self.signature, None):
            raise ConflictError(f"\u201c{Path(target).name}\u201d was changed by another program "
                                "since you opened it.")
        ext = os.path.splitext(target)[1].lower().lstrip(".")
        if self.kind == "pdf":
            data = self.file_bytes()
        elif OPENXML.get(ext) == self.kind:
            from .interchange import write_openxml
            data = write_openxml(ext, self)
        else:
            data = self.pack()
        atomic_write(target, data)
        self.path, self.foreign = target, False
        self.signature = disk_signature(target)
        self.saved_state = self.undo.state
        self.recovered = False
        self.undo.seal()
        drop_recovery(self)

    @classmethod
    def load(cls, path):
        kind, content, media, z = unpack_native(path)
        if kind != cls.kind:
            raise OfficeError(f"This file holds a {kind}, not a {cls.kind}.")
        s = cls()
        s.media.items = media
        try:
            s.load_extra(z)
            s.load_json(content)
        except OfficeError:
            raise
        except (KeyError, TypeError, ValueError, IndexError, AttributeError) as e:
            raise OfficeError("This Office Elite file is damaged and could not be read.") from e
        finally:
            z.close()
        s.path = str(path)
        s.signature = disk_signature(path)
        return s


# ---------------------------------------------------------------- recovery

def autosave(session):
    """Write a recovery draft if there are unsaved changes since the last draft."""
    if not session.dirty or session.autosaved_state == session.undo.state:
        return False
    d = recovery_dir()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    state = session.undo.state
    base = d / session.id
    atomic_write(str(base) + KINDS[session.kind][0], session.pack(fast=True))
    atomic_write(str(base) + ".json", json.dumps({
        "kind": session.kind, "path": session.path, "title": session.title,
        "pid": os.getpid(), "time": time.time(), "file": base.name + KINDS[session.kind][0]}).encode())
    session.autosaved_state = state
    return True


def drop_recovery(session):
    for ext in (KINDS[session.kind][0], ".json"):
        try:
            os.unlink(str(recovery_dir() / session.id) + ext)
        except OSError:
            pass
    session.autosaved_state = session.undo.state


def _owner_alive(pid):
    """True while the Office Elite process that wrote a draft is still running."""
    return host.alive(pid)


def list_recovery():
    out = []
    try:
        entries = sorted(recovery_dir().glob("*.json"))
    except OSError:
        return out
    for meta in entries:
        try:
            info = json.loads(meta.read_text("utf-8"))
            f = recovery_dir() / os.path.basename(info["file"])
            if _owner_alive(info.get("pid")):
                continue
            if info["kind"] in KINDS and f.is_file():
                out.append(dict(info, draft=str(f), meta=str(meta)))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(out, key=lambda i: -i.get("time", 0))


def discard_draft(info):
    for p in (info["draft"], info["meta"]):
        try:
            os.unlink(p)
        except OSError:
            pass


# ---------------------------------------------------------------- preferences

class Prefs:
    def __init__(self):
        self.path = config_dir() / "preferences.json"
        try:
            self.data = json.loads(self.path.read_text("utf-8"))
            if not isinstance(self.data, dict):
                self.data = {}
        except (OSError, ValueError):
            self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, json.dumps(self.data, indent=1).encode())
        except (OSError, OfficeError):
            pass

    def add_recent(self, path):
        path = os.path.abspath(path)
        self.set("recent", ([path] + [p for p in self.get("recent", []) if p != path])[:15])

    def recent(self):
        return [p for p in self.get("recent", []) if isinstance(p, str) and os.path.exists(p)]
