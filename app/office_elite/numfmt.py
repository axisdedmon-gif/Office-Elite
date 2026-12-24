"""Number display: named formats plus the common part of Excel format codes."""
import datetime as dt
import re

from .formula import Err, from_serial, general

FORMATS = [("general", "General", "General"), ("number", "Number 1,234.50", "#,##0.00"), ("integer", "Whole number 1,235", "#,##0"),
           ("currency", "Currency $1,234.50", '"$"#,##0.00;[Red]-"$"#,##0.00'), ("percent", "Percent 12.5%", "0.0%"),
           ("scientific", "Scientific 1.23E+03", "0.00E+00"), ("date", "Date 2026-12-31", "yyyy-mm-dd"),
           ("date-us", "Date 12/31/2026", "mm/dd/yyyy"), ("date-long", "Date December 31, 2026", "mmmm d, yyyy"),
           ("time", "Time 14:30", "hh:mm"), ("datetime", "Date and time", "yyyy-mm-dd hh:mm"), ("text", "Text", "@")]
CODES = {k: c for k, _, c in FORMATS}
_QUOTED = re.compile(r'"[^"]*"|\\.|\[[^\]]*\]|_.|\*.')


def is_date_code(code):
    return bool(re.search(r"[ymdhs]", _QUOTED.sub("", code.split(";")[0]), re.I)) and "general" not in code.lower()


def _date(v, code):
    try:
        d = from_serial(v)
    except Err:
        return "########"
    if d.microsecond >= 500000:
        d += dt.timedelta(seconds=1)
    d = d.replace(microsecond=0)
    ampm = re.search(r"am/pm|a/p", code, re.I)
    toks = re.findall(r'"[^"]*"|\\.|\[[^\]]*\]|am/pm|a/p|y+|m+|d+|h+|s+|.', code, re.I)
    out, hour = [], False
    for i, t in enumerate(toks):
        l = t.lower()
        if t[0] == '"':
            out.append(t[1:-1])
        elif t[0] == "\\":
            out.append(t[1:])
        elif t[0] == "[":
            if l == "[h]":
                out.append(str(int(v * 24 + 1e-9)))
                hour = True
        elif l in ("am/pm", "a/p"):
            out.append("AM" if d.hour < 12 else "PM")
        elif l[0] == "y":
            out.append(d.strftime("%Y") if len(l) > 2 else d.strftime("%y"))
        elif l[0] == "m":
            nxt = next((x.lower() for x in toks[i + 1:] if x[0].isalpha()), "")
            if len(l) <= 2 and (hour or nxt.startswith("s")):
                out.append(f"{d.minute:02d}")
            else:
                out.append({1: str(d.month), 2: f"{d.month:02d}", 3: d.strftime("%b")}.get(len(l), d.strftime("%B")))
            hour = False
        elif l[0] == "d":
            out.append({1: str(d.day), 2: f"{d.day:02d}", 3: d.strftime("%a")}.get(len(l), d.strftime("%A")))
        elif l[0] == "h":
            h = (d.hour % 12 or 12) if ampm else d.hour
            out.append(f"{h:02d}" if len(l) > 1 else str(h))
            hour = True
        elif l[0] == "s":
            out.append(f"{d.second:02d}")
        else:
            out.append(t)
    return "".join(out)


def format_code(v, code):
    """Display text for a value under an Excel-style format code."""
    if v is None:
        return ""
    if isinstance(v, Err):
        return v.code
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    parts = re.findall(r'(?:"[^"]*"|\\.|[^;])+', code) or ["General"]
    if isinstance(v, str):
        return re.sub(r"@", lambda _: v, parts[3]).replace('"', "") if len(parts) > 3 else v
    if len(parts) > 1 and v < 0:
        part, v, neg = parts[1], -v, ""
    elif len(parts) > 2 and v == 0:
        part, neg = parts[2], ""
    else:
        part, neg = parts[0], "-" if v < 0 else ""
        if v < 0 and not is_date_code(part):
            v = -v
    if is_date_code(part):
        return _date(v, part)
    if part.strip().lower() in ("general", "@"):
        return neg + general(v)
    part = re.sub(r"\[[^\]]*\]|_.|\*.", "", part)
    m = re.search(r'[#0?][#0?,]*(?:\.[#0?]*)?(?:E[+-]0+)?|\.[#0?]+', _mask(part))
    if not m:
        return neg + _literal(part) if re.search(r'[^"\\]', part) or part else ""
    core = part[m.start():m.end()]
    pre, post = _literal(part[:m.start()]), _literal(part[m.end():])
    if "%" in _mask(part):
        v *= 100
    if "E" in core:
        dec = len(core.split("E")[0].partition(".")[2])
        s = f"{v:.{dec}E}"
    else:
        whole, _, frac = core.partition(".")
        while whole.endswith(","):
            whole, v = whole[:-1], v / 1000
        dec, least = len(frac), len(re.sub(r"[^0]", "", frac))
        from .formula import _round
        x = _round(v, dec, 0)
        s = f"{x:,.{dec}f}" if "," in whole else f"{x:.{dec}f}"
        if dec > least:
            a, b = s[:len(s) - dec], s[len(s) - dec:]
            while len(b) > least and b.endswith("0"):
                b = b[:-1]
            s = a + b if b else a.rstrip(".")
        zeros = whole.count("0")
        head, dot, tail = s.partition(".")
        if zeros > 1 and "," not in whole:
            head = head.rjust(zeros, "0")
        elif zeros == 0 and head == "0" and dec:
            head = ""
        s = head + dot + tail
        if neg and not re.search(r"[1-9]", s):
            neg = ""
    return neg + pre + s + post


def _mask(s):
    return re.sub(r'"[^"]*"|\\.', lambda m: "\0" * len(m[0]), s)


def _literal(s):
    return re.sub(r'"([^"]*)"|\\(.)', lambda m: m[1] if m[1] is not None else m[2], s)


def code_of(fmt):
    return CODES.get(fmt, fmt) if fmt else "General"


def show(v, fmt):
    return format_code(v, code_of(fmt))


def is_red(v, fmt):
    parts = code_of(fmt).split(";")
    return isinstance(v, float) and v < 0 and len(parts) > 1 and "[red]" in parts[1].lower()
