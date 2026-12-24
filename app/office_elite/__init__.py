"""Office Elite by Dedmon Technologies: documents, spreadsheets, presentations, images and PDF."""
VERSION = "1.3.0"
APP_ID = "com.dedmon.OfficeElite"
PRGNAME = "office-elite"
APP_NAME = "Office Elite\u2122 by Dedmon Technologies"

try:
    import gi
    for _n, _v in (("Gtk", "3.0"), ("Gdk", "3.0"), ("GdkPixbuf", "2.0"), ("Pango", "1.0"), ("PangoCairo", "1.0")):
        gi.require_version(_n, _v)
except (ImportError, ValueError):       # the self-test reports what is missing
    pass
