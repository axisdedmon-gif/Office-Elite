"""What differs between Windows and Linux: folders, bundled programs, scanners, opening links."""
import os
import subprocess
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"
HOME = Path(__file__).resolve().parent.parent.parent       # the unpacked folder: app, runtime
RUNTIME = HOME / "runtime"
BASE_ENV = dict(os.environ)                                # as it was before run.py added the bundled parts


def _known(name, default):
    """A Windows folder of the current user, wherever it was moved to."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, name)[0]))
    except OSError:
        return default


def settings_dir():
    if WINDOWS:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "Office Elite"
    return None


def drafts_dir():
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Office Elite"
    return None


def documents():
    return _known("Personal", Path.home() / "Documents") if WINDOWS else None


def alive(pid):
    """Is a process of ours with this number still running?"""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if WINDOWS:
        import ctypes
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, pid)              # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        h = ctypes.c_void_p(h)
        try:
            code, size, name = ctypes.c_ulong(), ctypes.c_ulong(1024), ctypes.create_unicode_buffer(1024)
            if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:
                return False
            return bool(k.QueryFullProcessImageNameW(h, 0, name, ctypes.byref(size))) and "python" in name.value.lower()
        finally:
            k.CloseHandle(h)
    try:
        return b"run.py" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False


def clean_env():
    """For programs that are not part of this folder."""
    return {k: BASE_ENV[k] for k in BASE_ENV}


def quiet():
    """Keeps console windows of helper programs hidden."""
    return {"creationflags": 0x08000000} if WINDOWS else {}


def open_address(url):
    if WINDOWS:
        os.startfile(url)
    else:
        subprocess.Popen(["xdg-open", url], env=clean_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def tesseract():
    """(program, folder of its language files) of the bundled word reader, or the system's own."""
    p = RUNTIME / ("Library/bin/tesseract.exe" if WINDOWS else "bin/tesseract")
    data = RUNTIME / "share/tessdata"
    return (str(p), str(data)) if p.exists() else ("tesseract", None)


def library(name):
    """The bundled copy of a shared library, which the toolkit also uses."""
    p = RUNTIME / (f"Library/bin/{name}-1.dll" if WINDOWS else f"lib/lib{name}.so.1")
    return str(p) if p.exists() else None


def plain(folder):
    """The same folder under a name of plain letters: the font reader cannot follow accents or other alphabets on Windows."""
    if not WINDOWS or str(folder).isascii():
        return str(folder)
    import ctypes
    import shutil
    b = ctypes.create_unicode_buffer(1024)
    if 0 < ctypes.windll.kernel32.GetShortPathNameW(str(folder), b, 1024) < 1024 and b.value.isascii() and not os.environ.get("OFFICE_ELITE_COPY_FONTS"):
        return b.value
    d = Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "Office Elite" / Path(folder).name
    try:
        for f in Path(folder).rglob("*"):
            t = d / f.relative_to(folder)
            if f.is_file() and not (t.exists() and t.stat().st_size == f.stat().st_size):
                t.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, t)
        return str(d)
    except OSError:
        return str(folder)


def private_fonts(folder):
    """Let Windows' own text drawing use the bundled fonts too, for this program only."""
    if WINDOWS:
        import ctypes
        for f in Path(folder).rglob("*.ttf"):
            ctypes.windll.gdi32.AddFontResourceExW(str(f), 0x10, None)


# ---------------------------------------------------------------- Windows scanners (WIA)

WIA = r'''
param([string]$Do, [string]$Id = "", [int]$Dpi = 300, [int]$Color = 1, [double]$W = 0, [double]$H = 0, [int]$Feeder = 0, [string]$Folder = "")
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
function Put($props, [string]$n, $v) { foreach ($p in $props) { if ([string]$p.PropertyID -eq $n) { try { $p.Value = $v } catch {} } } }
function Get1($props, [string]$n) { foreach ($p in $props) { if ([string]$p.PropertyID -eq $n) { return $p.Value } } return $null }
$m = New-Object -ComObject WIA.DeviceManager
if ($Do -eq "list") {
  foreach ($d in $m.DeviceInfos) {
    if ($d.Type -eq 1) {
      $f = 0
      try { $f = [int](Get1 ($d.Connect().Properties) "3086") } catch {}
      [Console]::Out.WriteLine($d.DeviceID + "`t" + $d.Properties.Item("Name").Value + "`t" + $f)
    }
  }
  exit 0
}
foreach ($d in $m.DeviceInfos) { if ($d.DeviceID -eq $Id) { $dev = $d.Connect() } }
if (-not $dev) { [Console]::Error.WriteLine("The scanner did not answer. Check that it is on and connected."); exit 2 }
if ($Feeder) { Put $dev.Properties "3088" 1 } else { Put $dev.Properties "3088" 2 }
$n = 0
while ($true) {
  $it = $dev.Items.Item(1)
  Put $it.Properties "6146" $(if ($Color) { 1 } else { 2 })
  Put $it.Properties "6147" $Dpi
  Put $it.Properties "6148" $Dpi
  if ($W -gt 0) {
    Put $it.Properties "6149" 0
    Put $it.Properties "6150" 0
    Put $it.Properties "6151" ([int]($W / 72 * $Dpi))
    Put $it.Properties "6152" ([int]($H / 72 * $Dpi))
  }
  try { $img = $it.Transfer("{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}") }
  catch {
    if ($n -gt 0) { exit 0 }
    $e = $_.Exception
    while ($e.InnerException) { $e = $e.InnerException }
    $h = "{0:X8}" -f $e.HResult
    $t = @{ "80210003" = "there is no paper in the feeder."; "80210002" = "the paper is jammed."; "80210016" = "the scanner's cover is open."; "80210006" = "the scanner is busy." }[$h]
    if (-not $t) { $t = $e.Message }
    [Console]::Error.WriteLine($t); exit 1
  }
  $n++
  if ($img.FormatID -ne "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}") {
    $c = New-Object -ComObject WIA.ImageProcess
    $c.Filters.Add($c.FilterInfos.Item("Convert").FilterID)
    $c.Filters.Item(1).Properties.Item("FormatID").Value = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"
    $img = $c.Apply($img)
  }
  $tmp = Join-Path $Folder ("t{0:0000}.tmp" -f $n)
  $img.SaveFile($tmp)
  Move-Item -LiteralPath $tmp -Destination (Join-Path $Folder ("p{0:0000}.png" -f $n))
  if (-not $Feeder) { exit 0 }
}
'''


def wia_script(folder):
    p = os.path.join(folder, "scan.ps1")
    with open(p, "w", encoding="utf-8-sig") as f:
        f.write(WIA)
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", p]
