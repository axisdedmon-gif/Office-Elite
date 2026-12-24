"""Plain text, CSV and TSV."""
import csv
import io

from .. import core
from .. import textmodel as tm


def decode(data):
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            return data.decode(enc, "replace"), enc
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace"), "cp1252"


def _load(path):
    with open(path, "rb") as f:
        return decode(f.read())


def read_text(path):
    from ..document import DocumentSession
    text, enc = _load(path)
    s = DocumentSession()
    s.blocks = tuple(tm.Para([(line, {})]) for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"))
    if enc == "cp1252":
        s.report.append("The text was not UTF-8, so it was read as Windows-1252. Check accented letters.")
    return s


def write_text(s):
    return (tm.plain_text(s.blocks) + "\n").encode("utf-8")


def text_losses(s):
    return ["Plain text keeps the words only: formatting, pictures and page layout are left out."]


def _read_table(path, delimiter):
    """Numbers, dates and TRUE/FALSE become typed cells when nothing is lost by it. Text such as
    00123 or a 17-digit number stays text. A leading = stays text: CSV never brings in formulas."""
    from ..sheet import SheetSession, Cell, parse_input
    text, _ = _load(path)
    if delimiter == "," and text:
        first = text.split("\n", 1)[0]
        if first.count(";") > first.count(","):
            delimiter = ";"
    csv.field_size_limit(1 << 24)
    s = SheetSession()
    sh = s.sheets[0]
    try:
        for r, row in enumerate(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)):
            for c, v in enumerate(row):
                if v == "":
                    continue
                raw, style = parse_input(v, plain=True)
                sh.cells[(r, c)] = Cell(raw, style)
    except csv.Error as e:
        raise core.OfficeError(f"This table file could not be read: {e}.") from e
    s.rebuild()
    return s


def _write_table(s, delimiter):
    out = io.StringIO(newline="")
    w = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")
    sh = s.sheet
    rows, cols = sh.extent()
    for r in range(rows):
        row = [s.export_text(sh, r, c) for c in range(cols)]
        while row and row[-1] == "":
            row.pop()
        w.writerow(row)
    return out.getvalue().encode("utf-8")


def write_csv(s):
    return _write_table(s, ",")


def write_tsv(s):
    return _write_table(s, "\t")


def csv_losses(s):
    out = ["Only the current sheet\u2019s values are kept: no formulas, formatting or charts."]
    return out


READERS = {"text": read_text, "csv": lambda p: _read_table(p, ","), "tsv": lambda p: _read_table(p, "\t")}
