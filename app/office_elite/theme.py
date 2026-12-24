"""The look of Office Elite: silver alloy, optical glass and Inter type."""
import ctypes
import ctypes.util
import os
from urllib.parse import quote

import cairo
from gi.repository import Gdk, Gtk

from . import host, textlayout

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
URL = "file://" + quote(ASSETS.replace(os.sep, "/") if os.sep == "/" else "/" + ASSETS.replace(os.sep, "/"), safe="/:")      # for the style sheet

# colors
INK = "#21272a"          # button text
TEXT = "#252a2d"         # body text
HEAD = "#344145"         # section headings
DIM = "#3d4549"          # secondary text
LINE = "#92999c"         # rules and borders
FOCUS = "#42585c"        # focus ring
SELECT = "#536c70"       # selected text and rows
TEAL = "#3d8778"         # the teal under the primary glass

# The active tab takes the tint of its editor.
KIND_SKIN = {None: "clear", "document": "teal", "spreadsheet": "violet", "presentation": "rose", "image": "amber", "pdf": "rose"}
CAST = {"clear": "rgba(82,97,109,.2)", "teal": "rgba(61,135,120,.31)", "violet": "rgba(117,97,155,.27)",
        "rose": "rgba(167,102,123,.25)", "amber": "rgba(185,133,72,.31)"}


def rgb(token):
    return tuple(int(token[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _glass(skin, h=14, rim=False):
    """One of the glass skins. GTK never paints the middle of a border image, so the two halves of the
    capsule meet in the centre (GTK scales 24px down to half the height). rim=True is for tall tiles: a
    17 x 20 rim, with the middle of the same picture behind the content."""
    size, mid = f"60 {h * 3 + 18} / 24px {h}px", "background-image: none;"
    if rim:
        size, mid = "51 60 / 17px 20px", (f'padding: 16px 19px; background-clip: content-box; background-size: 100% 100%; '
                                           f'background-image: url("{URL}/ui/glass-{skin}-mid.png");')
    return (f'border-image: url("{URL}/ui/glass-{skin}.png") {size} stretch; background-color: transparent; {mid} '
            f'box-shadow: 1px 2px 2px rgba(56,66,74,.15), 1px 3px 5px {CAST[skin]};')


FLAT = "border-image: none; background-image: none; background-color: transparent; box-shadow: none;"
CHANNEL = ("background-image: linear-gradient(to bottom, #929ba0 0%, #aeb6ba 21%, #c6cccf 68%, #d5dadd 100%); "
           "box-shadow: inset 0 2px 4px rgba(75,87,95,.42), inset 1px 0 2px rgba(105,119,127,.33), "
           "inset 0 -1px 1px rgba(245,248,249,.85), 0 1px 0 #e4e8ea;")
WELL = ("background-color: #d3d8da; background-image: linear-gradient(to bottom, rgba(129,144,151,.21), rgba(240,246,247,.33) 20%, "
        "rgba(201,210,211,.33) 64%, rgba(240,246,247,.55)); "
        "box-shadow: inset 0 2px 3px rgba(70,91,99,.31), inset 0 -1px 1px rgba(244,249,250,.79), 0 1px 2px rgba(99,109,115,.15);")
ALLOY = "linear-gradient(151deg, #d0d3d4 0%, #c5c9cb 45%, #b3b9bc 100%)"

CSS = f"""
window, dialog, messagedialog, popover, menu, menubar, tooltip {{ font-family: "Inter", "DejaVu Sans", sans-serif; font-size: 13px; }}
window.background, dialog, messagedialog {{ background-color: #c3c8ca; color: {TEXT}; }}
window.background.dialog, dialog, messagedialog {{ background-image: linear-gradient(to bottom, #d0d3d4, #b7bec0); }}
.dialog-vbox, .dialog-vbox .dialog-action-box, .dialog-action-area {{ background-color: transparent; background-image: none; }}
.dialog-action-area button {{ margin: 2px 3px 6px 3px; }}
label {{ color: {TEXT}; }}
label:disabled {{ color: #626a6e; }}
label.dim, .dim {{ color: {DIM}; }}
label.heading {{ font-weight: 700; color: {TEXT}; }}
label.section {{ font-size: 11px; font-weight: 700; letter-spacing: 1.5px; color: {HEAD}; }}
label selection, entry selection, textview text selection {{ background-color: {SELECT}; color: #fff; }}
separator {{ background-color: {LINE}; background-image: none; }}

/* buttons */
button, .oe button {{ min-height: 20px; min-width: 18px; padding: 5px 13px; border: 1px solid transparent; border-radius: 100px;
  color: {INK}; font-weight: 700; text-shadow: 0 1px 1px rgba(255,255,255,.56); outline-color: {FOCUS}; outline-offset: -4px;
  -gtk-outline-radius: 100px; -gtk-icon-shadow: none; {_glass("clear", 16)} }}
button label {{ color: inherit; font-weight: inherit; }}
button:hover {{ color: #141b1e; box-shadow: 1px 2px 3px rgba(54,69,79,.21), 1px 3px 6px rgba(82,97,109,.2), 0 0 4px rgba(238,245,246,.9); }}
button:active {{ -gtk-icon-effect: none; box-shadow: 0 1px 1px rgba(48,60,68,.25); }}
button:checked, button.suggested-action, button.primary, button.default {{ color: #192227; {_glass("teal", 16)} }}
button.destructive-action {{ color: #192227; {_glass("rose", 16)} }}
button:disabled {{ opacity: .52; box-shadow: 0 1px 2px rgba(65,75,83,.14); }}
button:focus {{ outline: 2px solid {FOCUS}; }}
button.close, button.titlebutton, spinbutton button, calendar button {{ {FLAT} }}

/* native menu bar: the same raised glass buttons as the toolbar; the open one sits pressed into the bar, as an idle tab does */
menubar {{ background-color: #d0d3d4; background-image: linear-gradient(to bottom, #d8dadb, #cdd0d1); color: {TEXT};
  box-shadow: inset 0 1px 0 #e5e7e8; border: none; padding: 5px 8px 3px 8px; }}
menubar > menuitem {{ min-height: 20px; padding: 3px 12px; margin: 0 3px 0 0; border: 1px solid transparent; border-radius: 100px; color: {INK};
  font-weight: 700; text-shadow: 0 1px 1px rgba(255,255,255,.56); {_glass("clear")} }}
menubar > menuitem label {{ color: inherit; font-weight: inherit; }}
menubar > menuitem:hover {{ color: #141b1e; box-shadow: 1px 2px 3px rgba(54,69,79,.21), 1px 3px 6px rgba(82,97,109,.2), 0 0 4px rgba(238,245,246,.9); }}
menubar > menuitem.open, menubar > menuitem.open:hover {{ color: #273237; border-image: none; {CHANNEL} }}
/* dropdowns, choice lists and right-click menus: the start screen's glass tile, holding a column of raised glass buttons */
window.popup.oe-clear {{ background-color: transparent; background-image: none; }}
popover.background {{ background-color: #d0d3d4; background-image: linear-gradient(to bottom, #dcdedf, #c5cacc); color: {TEXT}; border: 1px solid #8b9599; }}
menu, .menu {{ color: {TEXT}; border: none; {_glass("clear", rim=True)} padding: 11px 12px; box-shadow: none;
  background-color: #c6cbcd; background-image: {ALLOY}; background-clip: border-box; }}
window.popup.oe-clear menu {{ border-radius: 20px; }}
menu menuitem {{ min-height: 20px; padding: 3px 14px; margin: 1px 0 2px 0; border: 1px solid transparent; border-radius: 100px; color: {INK};
  font-weight: 700; text-shadow: 0 1px 1px rgba(255,255,255,.56); {_glass("clear")} }}
menu menuitem label, menu menuitem cellview {{ color: inherit; font-weight: inherit; }}
menu menuitem label {{ padding-right: 16px; }}                    /* room between a command and its shortcut */
menu menuitem.with-icon {{ padding: 4px 14px 4px 11px; }}
menu menuitem.tile {{ border-radius: 14px; margin: 2px; padding: 5px 4px 4px 4px; border: none; {_glass("clear", 9)} background-image: linear-gradient(to bottom, #e4e8e9, #c3cacd);
  background-clip: padding-box; box-shadow: inset 0 1px 1px rgba(255,255,255,.9), 1px 2px 3px rgba(56,66,74,.22); border-image: none; border: 1px solid #8d989d; border-radius: 12px; }}
menu menuitem.tile:hover, menu menuitem.tile.on {{ border-image: none; border: 1px solid #537f76; background-image: linear-gradient(to bottom, #e9fff8, #a9d7ca 55%, #c4ebe0);
  box-shadow: inset 0 1px 1px #fff, 1px 2px 3px rgba(46,99,87,.3); }}
menu menuitem.tile:disabled, menu menuitem.tile:disabled:hover {{ border: 1px solid #a5adb1; background-image: linear-gradient(to bottom, #ccd1d3, #c3c9cc); box-shadow: none; }}
menu menuitem.tile label.caption {{ font-size: 11px; font-weight: 700; padding: 0; }}
menu separator.head, menu menuitem.bare, menu menuitem.bare:hover {{ {FLAT} transition: none; min-height: 0; margin: 3px 0 0 0; padding: 2px 6px 0 6px; border: none; }}
menu separator.head label.section {{ color: {HEAD}; padding: 0; }}
menu > arrow {{ min-height: 16px; min-width: 16px; border: none; color: #30383b; background-color: #c6cbcd; background-image: none; }}
menu > arrow:disabled {{ color: #8f989c; }}
menu menuitem:hover {{ color: #192227; {_glass("teal")} }}
menu menuitem:disabled, menu menuitem:disabled label {{ color: #5f686c; }}
menu menuitem:disabled, menu menuitem:disabled:hover {{ {FLAT} {CHANNEL} text-shadow: none; }}
menu menuitem accelerator {{ color: #46514f; font-weight: 400; }}
menu separator {{ margin: 4px 10px 5px 10px; min-height: 1px; background-color: #8f989c; box-shadow: 0 1px 0 rgba(240,244,245,.8); }}
popover.background {{ border-radius: 12px; }}
popover.background.glass {{ background-color: transparent; background-image: none; border: none; box-shadow: none; padding: 0; }}
.glass-tile {{ color: {TEXT}; {_glass("clear", rim=True)} padding: 11px 8px 11px 12px; background-color: #c6cbcd; background-image: {ALLOY}; background-clip: border-box; border-radius: 20px;
  box-shadow: 1px 3px 7px rgba(56,66,74,.35); }}
.glass-tile scrolledwindow, .glass-tile viewport {{ background-color: transparent; background-image: none; border: none; }}
.glass-tile scrollbar {{ background-color: transparent; }}
.glass-tile scrollbar trough {{ border-radius: 100px; margin: 2px 0; }}
tooltip.background {{ background-color: #2a3235; border-radius: 7px; }}
tooltip label {{ color: #eef2f3; }}

/* document tabs: a recessed channel, only the current one rises out of it */
.oe notebook {{ background-color: #bfc3c5; }}
.oe notebook > header {{ background-color: #c6cacc; background-image: linear-gradient(to bottom, #cdd0d1, #c4c8ca); border: none; padding: 4px 8px 6px 8px; }}
.oe notebook > header.top > tabs {{ margin: 0; padding: 0; }}
.oe notebook > header tab {{ min-height: 20px; padding: 4px 13px; margin: 0 2px 0 0; border: 1px solid transparent; border-radius: 100px; color: #273237;
  {CHANNEL} }}
.oe notebook > header tab label {{ color: inherit; }}
.oe notebook > header tab:hover {{ color: #141b1f; background-image: linear-gradient(to bottom, #a3abb0 0%, #bcc3c7 21%, #d2d7d9 68%, #dde1e3 100%); }}
.oe notebook > header tab:checked {{ color: {INK}; {_glass("clear", 16)} }}
.oe notebook > header tab:checked label {{ font-weight: 700; text-shadow: 0 1px 1px rgba(255,255,255,.56); }}
{"".join('.oe notebook.kind-%s > header tab:checked { %s }' % (k, _glass(s, 16)) for k, s in KIND_SKIN.items() if k)}
.oe notebook > header tab button {{ min-height: 16px; min-width: 16px; padding: 1px; {FLAT} }}
.oe notebook > header tab button:hover {{ background-color: rgba(40,54,60,.18); }}
.oe notebook > stack {{ background-color: #bfc3c5; }}

/* toolbars */
.oe .chrome {{ background-color: #c3c8ca; background-image: linear-gradient(to bottom, #cfd2d3, #b9bfc1); color: #30383b;
  border-bottom: 1px solid {LINE}; box-shadow: inset 0 1px 0 rgba(233,235,236,.72); padding: 5px 8px 6px 8px; }}
.oe .chrome button, .oe .tool {{ min-height: 20px; min-width: 20px; padding: 3px 4px; {_glass("clear")} }}
.oe .chrome button.text-button {{ padding: 3px 12px; }}
.oe .chrome button:checked, .oe .tool:checked {{ {_glass("teal")} }}
.oe .sheet-tabs button.text-button {{ font-weight: 400; color: #273237; border-image: none; {CHANNEL} }}
.oe .sheet-tabs button.text-button:checked {{ font-weight: 700; {_glass("violet", 16)} }}
.oe .chrome button.go {{ {_glass("teal")} }}
.oe .chrome button:disabled {{ box-shadow: 0 1px 2px rgba(65,75,83,.14); }}
.oe .chrome separator {{ background-color: #9aa2a6; margin: 4px 5px; min-width: 1px; box-shadow: 1px 0 0 rgba(240,244,245,.8); }}

button.look, .oe button.look {{ -gtk-outline-radius: 10px; border-image: none; border: 1px solid #8d989d; border-radius: 12px; padding: 7px 4px 5px 4px; font-size: 12px; background-image: linear-gradient(to bottom, #e4e8e9, #c3cacd); }}
button.look:checked, .oe button.look:checked {{ border-image: none; border-color: #537f76; background-image: linear-gradient(to bottom, #e9fff8, #a9d7ca 55%, #c4ebe0); }}

/* recessed fields */
entry, .oe entry, spinbutton, combobox button.combo, .oe .chrome combobox button.combo {{ color: #232c30; min-height: 26px; padding: 0 11px;
  border: 1px solid #8e969a; border-radius: 100px; border-image: none; font-weight: 400; text-shadow: none; {WELL} }}
entry:focus, spinbutton:focus, .oe entry:focus {{ border-color: {FOCUS}; box-shadow: inset 0 0 0 1px {FOCUS}, inset 0 2px 3px rgba(70,91,99,.31); }}
entry image {{ color: #45555c; }}
entry placeholder {{ color: #59646a; }}
combobox button.combo, .oe .chrome combobox button.combo {{ padding: 0 9px 0 11px; }}
combobox button.combo:hover, .oe .chrome combobox button.combo:hover {{ border-color: #66757e; background-color: #dde1e2; }}
combobox arrow {{ color: #45555c; min-width: 14px; min-height: 14px; }}
combobox .linked > entry, .oe .chrome combobox .linked > entry {{ border-radius: 100px 0 0 100px; border-right-width: 0; padding-right: 4px; }}
combobox entry + button.combo, .oe .chrome combobox entry + button.combo {{ border-radius: 0 100px 100px 0; border-left-width: 0; padding: 0 8px 0 2px; }}
.oe .chrome .picklist button.pick {{ color: #232c30; min-height: 26px; padding: 0 9px 0 11px; border: 1px solid #8e969a; border-radius: 100px; border-image: none;
  font-weight: 400; text-shadow: none; {WELL} }}
.oe .chrome .picklist entry + button.pick {{ border-radius: 0 100px 100px 0; border-left-width: 0; padding: 0 8px 0 2px; }}
.oe .chrome .picklist entry {{ border-radius: 100px 0 0 100px; border-right-width: 0; padding-right: 4px; }}
.oe .chrome .picklist button.pick:hover, .oe .chrome .picklist button.pick.open {{ border-color: #66757e; background-color: #dde1e2; }}
.picklist image {{ color: #45555c; }}
spinbutton {{ padding: 0; }}
spinbutton entry, .oe spinbutton entry {{ background: none; border: none; box-shadow: none; padding: 0 4px 0 11px; }}
spinbutton button, .oe spinbutton button {{ padding: 0 7px; min-height: 16px; border-radius: 0; border-left: 1px solid #a9b1b4; color: #45555c; {FLAT} }}
spinbutton button:last-child {{ border-radius: 0 100px 100px 0; }}
spinbutton button:hover {{ background-color: rgba(255,255,255,.45); }}
textview, textview text {{ color: {TEXT}; background-color: #e4e7e8; }}
scrolledwindow.frame, frame > border {{ border: 1px solid #8e969a; border-radius: 6px; }}

/* glass sliders */
scale {{ min-height: 22px; padding: 0 4px; }}
scale trough {{ min-height: 8px; border: 1px solid #7f8e96; border-radius: 100px; background-color: #b4bcc0;
  background-image: linear-gradient(to bottom, rgba(235,246,250,.67) 0%, rgba(255,255,255,.34) 18%, rgba(255,255,255,0) 36%, rgba(55,73,81,.15) 65%, rgba(234,255,251,.9) 93%);
  box-shadow: inset 0 1px 2px rgba(54,75,83,.43), inset 0 -1px 1px rgba(245,255,255,.65), 0 1px 2px rgba(53,66,74,.16); outline-color: {FOCUS}; }}
scale highlight {{ border: 1px solid #537f76; border-radius: 100px; background-color: #6fb8a5;
  background-image: linear-gradient(to bottom, rgba(235,246,250,.67) 0%, rgba(255,255,255,.34) 18%, rgba(255,255,255,0) 36%, rgba(55,73,81,.15) 65%, rgba(234,255,251,.9) 93%),
    linear-gradient(to right, #559c8b, #8ad2be); }}
scale slider, scale slider:hover, scale slider:active {{ min-width: 20px; min-height: 20px; margin: -7px; border: none; border-radius: 50%; background-color: transparent;
  background-image: url("{URL}/ui/glass-thumb.png"); background-size: 100% 100%; background-repeat: no-repeat;
  box-shadow: 1px 2px 3px rgba(50,68,78,.35), 0 0 2px rgba(237,255,252,.55); }}
scale value {{ color: {DIM}; font-size: 12px; }}

/* choices */
check, radio {{ min-width: 14px; min-height: 14px; border: 1px solid #7f8b91; color: #10312a; -gtk-icon-shadow: none; {WELL} }}
check {{ border-radius: 5px; }}
check:checked, radio:checked, check:indeterminate, menuitem check:checked, menuitem radio:checked {{ color: #10312a; border-color: #537f76; background-color: #97e0ca;
  background-image: linear-gradient(to bottom, #6f8d87, #e5fff6 14%, #a9e0cf 45%, #8cc9b7 60%, #f3fff9 93%); }}
progressbar trough {{ border: 1px solid #7f8e96; background-color: #b4bcc0; background-image: none; border-radius: 100px; }}
progressbar progress {{ border: none; background-image: linear-gradient(to right, #559c8b, #8ad2be); border-radius: 100px; }}

/* panels and lists */
.oe .panel {{ background-color: #c5c9cb; background-image: {ALLOY}; border-left: 1px solid {LINE}; border-right: 1px solid {LINE};
  box-shadow: inset 1px 0 0 rgba(227,230,231,.6), inset -1px 0 1px rgba(124,133,138,.33); }}
.oe .toolbox {{ padding: 6px 5px; }}
list, .oe list {{ background-color: #dce0e1; color: {TEXT}; }}
list row {{ border: 1px solid transparent; border-radius: 9px; }}
list row:hover {{ background-color: rgba(255,255,255,.45); }}
list row:selected, .oe list row:selected {{ color: {INK}; {_glass("teal", 14)} }}
list row:selected label {{ color: {INK}; font-weight: 700; }}
treeview.view, .view, iconview {{ color: {TEXT}; background-color: #dce0e1; }}
treeview.view:selected, .view:selected, iconview:selected {{ color: #fff; background-color: {SELECT}; }}
treeview.view header button {{ border-radius: 0; border: none; border-right: 1px solid #a9b1b4; border-bottom: 1px solid {LINE}; color: {HEAD};
  border-image: none; box-shadow: none; background-image: linear-gradient(to bottom, #d8dbdc, #c3c8ca); }}
placessidebar, placessidebar list, .sidebar {{ background-color: #cbcfd1; color: {TEXT}; }}
.oe .status {{ color: #30383b; font-size: 12px; padding: 5px 16px; border-top: 1px solid {LINE};
  background-image: linear-gradient(to bottom, #cfd2d3, #b9bfc1); box-shadow: inset 0 1px 0 rgba(233,235,236,.72); }}
paned > separator {{ min-width: 5px; min-height: 5px; background-color: #aeb5b8; background-image: linear-gradient(to bottom, #d5dadd, #a4acb0); }}
scrollbar {{ background-color: #b9bfc1; border: none; }}
scrollbar trough {{ background-color: #b3babd; box-shadow: inset 0 0 3px rgba(75,87,95,.35); }}
scrollbar slider {{ min-width: 7px; min-height: 7px; border: 3px solid transparent; border-radius: 100px; background-color: #75858b; background-clip: padding-box; }}
scrollbar slider:hover {{ background-color: #5b6c72; }}
scrollbar slider:active {{ background-color: {FOCUS}; }}
scrollbar slider:disabled {{ background-color: transparent; }}
infobar.warning > revealer > box {{ background-color: #ecd9b4; background-image: linear-gradient(to bottom, #f3e4c6, #e4cda3); border-bottom: 1px solid #b98548; }}
infobar.warning label {{ color: #3a2a10; }}
infobar.info > revealer > box, infobar.question > revealer > box {{ background-color: #c4ddd6; background-image: linear-gradient(to bottom, #d9ebe6, #b4d3ca); border-bottom: 1px solid #537f76; }}
infobar.info label {{ color: #14302a; }}

/* live style boxes */
.oe .previews {{ background-color: #b3b9bc; padding: 10px 10px 10px 4px; }}
.oe .preview-box {{ padding: 9px 9px 9px 10px; border-radius: 16px; border: 1px solid #8d989d; background-image: linear-gradient(to bottom, #dfe3e4, #c3c9cc);
  box-shadow: inset 0 1px 1px #fff, 1px 3px 6px rgba(56,66,74,.3); }}
.oe .preview-box button.plain-button {{ min-height: 18px; padding: 2px 10px; font-size: 12px; {_glass("teal", 13)} }}

/* start screen */
.oe button.tile.template {{ {_glass("clear", rim=True)} padding: 11px 13px 9px 13px; background-clip: border-box; background-image: {ALLOY}; }}
.oe button.tile.template label.dim {{ font-size: 11px; }}
.oe button.tile.template:hover {{ {_glass("teal", rim=True)} padding: 11px 13px 9px 13px; }}
.oe .start {{ background-color: #c5c9cb; background-image: {ALLOY}; }}
.oe label.hero {{ font-size: 21px; font-weight: 700; letter-spacing: -.4px; color: #252b2d; }}
.oe button.tile {{ border-radius: 20px; -gtk-outline-radius: 18px; outline-offset: -5px; {_glass("clear", rim=True)} }}
.oe button.tile label.dim {{ font-weight: 400; font-size: 12px; text-shadow: none; }}
{"".join('.oe button.tile.kind-%s { %s }' % (k, _glass(s, rim=True)) for k, s in KIND_SKIN.items() if k)}
.oe button.tile:hover {{ box-shadow: 1px 2px 3px rgba(54,69,79,.21), 1px 4px 9px rgba(82,97,109,.28), 0 0 5px rgba(238,245,246,.95); }}
.oe .start list {{ border: 1px solid #8e969a; border-radius: 10px; padding: 3px; }}
"""


def load_fonts():
    """Make the bundled Inter available to this process when the system does not have it. Returns True if it was added."""
    try:
        fc = ctypes.CDLL(host.library("fontconfig") or ctypes.util.find_library("fontconfig") or "libfontconfig.so.1")
        vp, cp = ctypes.c_void_p, ctypes.c_char_p
        for name, res, args in (("FcNameParse", vp, [cp]), ("FcConfigSubstitute", ctypes.c_int, [vp, vp, ctypes.c_int]),
                                ("FcDefaultSubstitute", None, [vp]), ("FcFontMatch", vp, [vp, vp, ctypes.POINTER(ctypes.c_int)]),
                                ("FcPatternGetString", ctypes.c_int, [vp, cp, ctypes.c_int, ctypes.POINTER(cp)]),
                                ("FcPatternDestroy", None, [vp]), ("FcConfigAppFontAddDir", ctypes.c_int, [vp, cp])):
            f = getattr(fc, name)
            f.restype, f.argtypes = res, args
        pat = fc.FcNameParse(b"Inter")
        fc.FcConfigSubstitute(None, pat, 0)
        fc.FcDefaultSubstitute(pat)
        found = fc.FcFontMatch(None, pat, ctypes.byref(ctypes.c_int()))
        got = cp()
        have = bool(found) and fc.FcPatternGetString(found, b"family", 0, ctypes.byref(got)) == 0 and got.value == b"Inter" and not host.RUNTIME.is_dir()
        if found:
            fc.FcPatternDestroy(found)
        fc.FcPatternDestroy(pat)
        if have or not fc.FcConfigAppFontAddDir(None, os.fsencode(host.plain(ASSETS + "/fonts"))):
            return False
        textlayout.UI_ONLY.add("Inter")
        return True
    except (OSError, AttributeError):
        return False                                    # the style sheet falls back to DejaVu Sans


_skins = {}


def draw_pill(cr, skin, x, y, w, h):
    """One glass capsule, as the style sheet draws them, for lists that paint their own rows."""
    if skin not in _skins:
        _skins[skin] = cairo.ImageSurface.create_from_png(f"{ASSETS}/ui/glass-{skin}.png")
    s = _skins[skin]
    k, sw = h / s.get_height(), s.get_width()
    cap = 60                                               # the round ends keep their shape; the middle stretches
    cr.save()
    cr.translate(x, y)
    for sx, width, dx, dw in ((0, cap, 0, cap * k), (cap, sw - 2 * cap, cap * k, w - 2 * cap * k), (sw - cap, cap, w - cap * k, cap * k)):
        cr.save()
        cr.rectangle(dx, 0, dw + .4, h)
        cr.clip()
        cr.translate(dx, 0)
        cr.scale(dw / width, k)
        cr.set_source_surface(s, -sx, 0)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.paint()
        cr.restore()
    cr.restore()


def round_menu(widget):
    """Give a menu, or a choice box's list, see-through corners. Without a compositor it stays a square glass panel."""
    for menu in [widget] if isinstance(widget, Gtk.Menu) else Gtk.Menu.get_for_attach_widget(widget):
        top = menu.get_toplevel()
        visual = top.get_screen().get_rgba_visual()
        if visual and not host.WINDOWS and top.get_screen().is_composited() and not top.get_realized():
            top.set_visual(visual)
            top.get_style_context().add_class("oe-clear")
    return widget


# no room for a shadow around menus and tips: some Windows setups would show it black
WINDOWS_CSS = "\nwindow.popup decoration, .popup.csd decoration, tooltip.csd decoration { margin: 0; padding: 0; border-radius: 0; box-shadow: none; }\n"


def install():
    st = Gtk.Settings.get_default()
    st.set_property("gtk-theme-name", "Adwaita")          # ships inside GTK 3
    st.set_property("gtk-application-prefer-dark-theme", False)
    p = Gtk.CssProvider()
    p.load_from_data((CSS + (WINDOWS_CSS if host.WINDOWS else '')).encode())
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), p, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
