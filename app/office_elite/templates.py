"""Starting points for new files, and small pictures of them. Each picture is the real first page, drawn small."""
import datetime

import cairo

from . import core, paper, textmodel as tm

P = tm.Para

LIST = {
    "document": [("mla", "MLA paper", "English, arts"), ("apa", "APA paper", "Sciences, education"), ("chicago", "Chicago paper", "History, footnotes"),
                 ("letter", "Letter", "Formal or personal"), ("resume", "Resume", "One page"), ("blank", "Blank page", "Start fresh")],
    "spreadsheet": [("budget", "Monthly budget", "Totals and a chart"), ("invoice", "Invoice", "Adds itself up"), ("schedule", "Weekly schedule", "Seven days"),
                    ("grades", "Grade book", "Averages by formula"), ("tasks", "Task list", "Due dates, progress"), ("blank", "Blank sheet", "Start fresh")],
    "presentation": [("report", "Report", "Clean silver"), ("pitch", "Pitch", "Dark graphite"), ("lesson", "Lesson", "Light green"),
                     ("story", "Story", "Midnight blue"), ("photo", "Photo talk", "Pictures first"), ("blank", "Blank slides", "Start fresh")],
    "pdf": [("scan", "Scan", "Paper or photos"), ("combine", "Combine PDFs", "Files into one"), ("blank", "Blank PDF", "Write and draw")],
}


def _new(s):
    s.undo = core.UndoStack()
    s.saved_state = s.autosaved_state = 0
    return s


def _today():
    t = datetime.date.today()
    return f"{paper.MONTHS[t.month - 1]} {t.day}, {t.year}"


# ---------------------------------------------------------------- documents

LOREM = ("Every town keeps two maps. One is folded in the glove box; the other is carried by the people who remember what stood on the "
         "corner before the bank did. This paper follows the second map. ")


def document(key, author="", sample=False):
    from .document import DocumentSession
    if key in paper.NAMES:
        s = DocumentSession.new_paper(key, author)
        if sample:
            words = {"author": "Jordan Avery", "school": "Lakeview College", "instructor": "Professor Reed", "course": "English 201",
                     "title": "The Second Map", "title2": "The Second Map"}
            s.blocks = tuple(P([(words.get(b.attrs.get("style"), b.text), {})], b.attrs) if b.attrs.get("style") else P([(LOREM * 3, {})], b.attrs)
                             for b in s.blocks) + (P([(LOREM * 3, {})]), P([(LOREM * 2, {})]))
        return _new(s)
    s = DocumentSession()
    h = lambda t, st, **a: P([(t, {})], {"style": st, **a})
    if key == "letter":
        s.blocks = (P([(author or "Your Name", {"b": True, "size": 14})], {"align": "right", "sa": 0}), P([("Street address, City, State ZIP", {"color": "#5b6775"})], {"align": "right", "sa": 0}),
                    P([("email@example.com", {"color": "#5b6775"})], {"align": "right", "sa": 24}), P([(_today(), {})], {"sa": 18}),
                    P([("Recipient Name", {})], {"sa": 0}), P([("Company or street address", {})], {"sa": 0}), P([("City, State ZIP", {})], {"sa": 18}),
                    P([("Dear Recipient Name,", {})], {"sa": 10}),
                    P([("Say why you are writing in the first sentence, so the reader knows what the letter is about.", {})], {"sa": 10}),
                    P([("Use the middle paragraph for the details: dates, amounts, or the background the reader needs in order to answer you.", {})], {"sa": 10}),
                    P([("Close with what you would like to happen next, and how to reach you.", {})], {"sa": 18}),
                    P([("Sincerely,", {})], {"sa": 34}), P([(author or "Your Name", {})]))
    elif key == "resume":
        line = lambda a, b: P([(a, {"b": True}), ("   " + b, {"color": "#5b6775"})], {"sa": 2})
        dot = lambda t: P([(t, {})], {"list": "bullet", "sa": 2})
        s.page = {**s.page, "margins": [58, 50, 58, 50]}
        s.blocks = (h(author or "Your Name", "title", align="center"), P([("City, State  \u2022  555-0100  \u2022  email@example.com", {"color": "#5b6775"})], {"align": "center", "sa": 6}),
                    h("Summary", "h2"), P([("One or two sentences on what you do well and the kind of work you want next.", {})]),
                    h("Experience", "h2"), line("Job Title, Company", "2023 \u2013 Present"), dot("What you were responsible for, and the result, with a number if you have one"),
                    dot("Something you improved, built or led"), line("Job Title, Company", "2020 \u2013 2023"), dot("The achievement you would mention first in an interview"),
                    h("Education", "h2"), line("Degree or Program, School", "2020"), h("Skills", "h2"), P([("Skill  \u2022  Skill  \u2022  Skill  \u2022  Skill", {})]))
    return _new(s)


# ---------------------------------------------------------------- spreadsheets

HEAD = {"b": True, "bg": "#d7e6e2"}


def spreadsheet(key, sample=False):
    from .sheet import Cell, SheetSession, make_cell
    s = SheetSession()
    if key == "blank":
        return _new(s)
    sh = s.sheet

    def table(r0, c0, rows, styles=None, head=True):
        cells = {}
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                x = make_cell(str(v)) if v != "" else Cell()
                st = dict((styles or {}).get(c, {})) if r or not head else dict(HEAD)
                cells[(r0 + r, c0 + c)] = Cell(x.raw, st or None, x.f)
        s.set_cells(sh, cells)

    def title(text, r=0):
        s.set_cells(sh, {(r, 0): Cell(text, {"b": True, "size": 16})})
        sh.rowh[r] = 28.0
    money = {"fmt": "currency"}
    if key == "budget":
        s.rename(sh, "Budget")
        title("Monthly Budget")
        items = [("Income", 3200, 3200), ("Rent", 1200, 1200), ("Groceries", 420, 386), ("Utilities", 160, 171), ("Transport", 140, 128), ("Savings", 400, 400), ("Fun", 180, 205)]
        table(2, 0, [("Item", "Planned", "Actual", "Difference")] + [(a, b, c, f"=B{i}-C{i}") for i, (a, b, c) in enumerate(items, 4)], {1: money, 2: money, 3: money})
        table(11, 0, [("Left over", "=B4-SUM(B5:B10)", "=C4-SUM(C5:C10)")], {0: {"b": True}, 1: {**money, "b": True}, 2: {**money, "b": True}}, False)
        sh.colw.update({0: 110.0, 1: 84.0, 2: 84.0, 3: 84.0})
        sh.charts.append({"id": "c1", "type": "column", "title": "Planned and actual", "range": "A3:C10", "header": True, "labels": True, "x": 390.0, "y": 34.0, "w": 340.0, "h": 220.0})
    elif key == "invoice":
        s.rename(sh, "Invoice")
        title("INVOICE")
        table(1, 0, [("Your business name",), ("Address, City, State ZIP",)], None, False)
        table(1, 3, [("Invoice no.", "1001"), ("Date", datetime.date.today().isoformat())], {0: {"b": True}, 1: {"fmt": "general"}}, False)
        s.set_cells(sh, {(2, 4): Cell(sh.cells[(2, 4)].raw, {"fmt": "date-long", "align": "left"})})
        table(4, 0, [("Bill to",), ("Customer name",)], None)
        table(7, 0, [("Description", "Hours or units", "Price", "Amount")] + [(d, q, p, f"=B{i}*C{i}") for i, (d, q, p) in enumerate(
            (("Design work", 6, 45), ("Installation", 3, 60), ("Materials", 1, 85), ("", "", ""), ("", "", "")), 9)], {2: money, 3: money})
        table(14, 2, [("Subtotal", "=SUM(D9:D13)"), ("Tax rate", 0.07), ("Total", "=D15*(1+D16)")], {0: {"b": True}, 1: money}, False)
        s.set_cells(sh, {(15, 3): Cell(sh.cells[(15, 3)].raw, {"fmt": "percent"}), (16, 3): Cell(None, {**money, "b": True, "bg": "#d7e6e2"}, sh.cells[(16, 3)].f)})
        sh.colw.update({0: 170.0, 1: 92.0, 2: 84.0, 3: 90.0, 4: 130.0})
    elif key == "schedule":
        s.rename(sh, "Week")
        title("Weekly Schedule")
        days = ["Time", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        fill = {(1, 1): "Class", (1, 3): "Class", (3, 2): "Study group", (5, 1): "Work", (5, 4): "Work", (7, 5): "Gym", (2, 6): "Errands", (4, 7): "Family"} if sample else {}
        rows = [days] + [[t] + [fill.get((r, c), "") for c in range(1, 8)] for r, t in enumerate(("8 AM", "9 AM", "10 AM", "11 AM", "12 PM", "1 PM", "2 PM", "3 PM", "4 PM", "5 PM", "6 PM", "7 PM"))]
        table(2, 0, rows, {0: {"b": True}})
        sh.colw.update({c: 92.0 for c in range(1, 8)})
    elif key == "grades":
        s.rename(sh, "Grades")
        title("Grade Book")
        names = ("Avery, J.", "Brooks, T.", "Chen, L.", "Diaz, M.", "Ellis, R.") if sample else ("Student 1", "Student 2", "Student 3", "Student 4", "Student 5")
        marks = ((92, 88, 95), (78, 84, 80), (99, 96, 97), (85, 90, 82), (70, 75, 88))
        table(2, 0, [("Student", "Essay 1", "Essay 2", "Final", "Average", "Grade")] + [
            (n, *m, f"=AVERAGE(B{i}:D{i})", f'=IF(E{i}>=90,"A",IF(E{i}>=80,"B",IF(E{i}>=70,"C","D")))') for i, (n, m) in enumerate(zip(names, marks), 4)],
              {4: {"fmt": "number"}, 5: {"b": True, "align": "center"}})
        table(9, 0, [("Class average", "=AVERAGE(B4:B8)", "=AVERAGE(C4:C8)", "=AVERAGE(D4:D8)", "=AVERAGE(E4:E8)")], {i: {"b": True, "fmt": "number"} for i in range(5)}, False)
        sh.colw.update({0: 120.0})
    elif key == "tasks":
        s.rename(sh, "Tasks")
        title("Task List")
        d = datetime.date.today()
        day = lambda n: (d + datetime.timedelta(days=n)).isoformat()
        table(2, 0, [("Task", "Due", "Priority", "Done")] + [(t, day(n), p, x) for t, n, p, x in (("First task", 2, "High", 1), ("Second task", 5, "Normal", 0.5), ("Third task", 9, "Normal", 0),
                                                                                             ("Fourth task", 14, "Low", 0))], {1: {"fmt": "date-us", "align": "left"}, 3: {"fmt": "percent"}})
        table(8, 2, [("Overall", "=AVERAGE(D4:D7)")], {0: {"b": True}, 1: {"b": True, "fmt": "percent"}}, False)
        sh.colw.update({0: 200.0, 1: 90.0})
    return _new(s)


# ---------------------------------------------------------------- presentations

DECKS = {"report": ("Silver", "Quarterly Report", "Your name  \u2022  Date"), "pitch": ("Graphite", "Your Big Idea", "One line that says why it matters"),
         "lesson": ("Forest", "Today\u2019s Lesson", "What you will know by the end"), "story": ("Midnight", "Once Upon a Time", "A story in five slides"),
         "photo": ("Paper", "Photo Title", "Where and when")}


def presentation(key, sample=False):
    from .slides import SlideSession, layout_objects, new_slide, text_object
    s = SlideSession()
    if key == "blank":
        return _new(s)
    s.theme, head, sub = DECKS[key]

    def fill(sl, *texts):
        obs = list(sl["objects"])
        for i, lines in enumerate(texts):
            a = obs[i]["paras"][0].attrs
            obs[i] = {**obs[i], "paras": tuple(P([(x, {})], a) for x in lines)}
        return {**sl, "objects": tuple(obs)}
    W, H = s.w, s.h
    bar = lambda x, y, w, h, c="accent": {**text_object(x, y, w, h, kind="rect", fill=c), "paras": (P(),)}
    first = fill(new_slide("title", W, H), [head], [sub])
    deco = {"report": [bar(0, H - 26, W, 26)], "pitch": [bar(W * .1, H * .53, 120, 6)], "lesson": [bar(0, 0, 34, H)],
            "story": [{**bar(W * .78, H * .12, 110, 110), "type": "ellipse"}], "photo": [bar(W * .1, H * .12, W * .8, 14)]}[key]
    first["objects"] = tuple(deco) + first["objects"]
    points = {"report": ("Highlights", "What went well", "What changed", "What comes next"), "pitch": ("The problem", "Who has it", "What it costs them", "Why now"),
              "lesson": ("Key points", "The main idea", "An example", "A question to try"), "story": ("The beginning", "Who", "Where", "What went wrong"),
              "photo": ("About these photos", "The place", "The light", "The moment")}[key]
    two = fill(new_slide("content", W, H), [points[0]], list(points[1:]))
    three = {**new_slide("two" if key != "photo" else "picture", W, H)}
    three = fill(three, ["Side by side" if key != "photo" else "Add a picture here"])
    last = {**new_slide("section", W, H), "objects": tuple(layout_objects("section", W, H))}
    last = fill(last, ["Thank you"], ["Questions?"])
    s.slides = (first, two, three, last)
    return _new(s)


def make(kind, key, author=""):
    if kind == "pdf":
        from .pdfdoc import PdfSession
        return PdfSession.blank()
    return document(key, author) if kind == "document" else spreadsheet(key) if kind == "spreadsheet" else presentation(key)


# ---------------------------------------------------------------- pictures

_done = {}


def picture(kind, key, w, h, scale=1):
    """The first page of a template, filling a w x h window from its top edge."""
    k = (kind, key, w, h, scale)
    if k in _done:
        return _done[k]
    s = None if kind == "pdf" else document(key, "", True) if kind == "document" else spreadsheet(key, True) if kind == "spreadsheet" else presentation(key)
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, round(w * scale), round(h * scale))
    cr = cairo.Context(out)
    cr.scale(scale, scale)
    cr.set_source_rgb(1, 1, 1)
    cr.paint()
    cr.save()
    if kind == "pdf":
        _paper(cr, key, w, h)
    elif kind == "spreadsheet":
        _sheet(cr, s, w, h)
    elif kind == "presentation":
        z = max(w / s.w, h / s.h)
        cr.translate((w - s.w * z) / 2, 0)
        cr.scale(z, z)
        s.draw_slide(cr, s.slides[0], prompts=True)
    else:
        lay = s.layout
        z = w / lay.pw
        cr.scale(z, z)
        lay.draw_page(cr, 0)
    cr.restore()
    cr.rectangle(.5, .5, w - 1, h - 1)
    cr.set_source_rgba(.35, .42, .46, .75)
    cr.set_line_width(1)
    cr.stroke()
    out.set_device_scale(scale, scale)
    _done[k] = out
    return out


def _sheet(cr, s, w, h):
    """The grid as it looks on screen, without the row and column headings."""
    from .charts import draw_chart
    from .sheetdraw import draw_cells
    sh = s.sheet
    z = w / (640 if sh.charts else 500)
    cr.scale(z, z)
    draw_cells(cr, s, sh, 0, 0, sh.row_at(h / z) + 1, sh.col_at(w / z) + 1, 0, 0, True, .9)
    for ch in sh.charts:
        draw_chart(cr, ch["x"], ch["y"], ch["w"], ch["h"], ch, s.chart_data(sh, ch))


def _paper(cr, key, w, h):
    """The PDF tasks: a page under a scanner's light, pages going into one stack, an empty page."""
    def page(x, y, ww, hh, lines=True):
        cr.set_source_rgba(.1, .15, .2, .18)
        cr.rectangle(x + 1.5, y + 2, ww, hh)
        cr.fill()
        cr.rectangle(x, y, ww, hh)
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_source_rgb(.55, .62, .66)
        cr.set_line_width(1)
        cr.stroke()
        if lines:
            cr.set_source_rgb(.55, .6, .64)
            for k in range(int((hh - 10) / 6)):
                cr.rectangle(x + ww * .14, y + 8 + k * 6, ww * (.72 if (k + 1) % 4 else .4), 1.8)
            cr.fill()
    if key == "blank":
        return
    g = cairo.LinearGradient(0, 0, 0, h)
    g.add_color_stop_rgb(0, .9, .93, .94)
    g.add_color_stop_rgb(1, .78, .83, .85)
    cr.set_source(g)
    cr.paint()
    if key == "combine":
        for k in range(3):
            page(w * .2 + k * w * .16, h * .14 + k * h * .09, w * .32, h * .6)
        return
    page(w * .31, h * .1, w * .38, h * .8)
    g = cairo.LinearGradient(0, h * .36, 0, h * .6)
    g.add_color_stop_rgba(0, .3, .85, .72, 0)
    g.add_color_stop_rgba(1, .3, .85, .72, .55)
    cr.set_source(g)
    cr.rectangle(w * .2, h * .36, w * .6, h * .24)
    cr.fill()
    cr.set_source_rgb(.12, .55, .46)
    cr.rectangle(w * .16, h * .6, w * .68, 2)
    cr.fill()
