"""The ``Review`` sheet: one row per date for the person checking the table.

For every date it lists what the pipeline read (the automatic values), where
each value came from (file name, capture time, the page's own observation or
issue time), the flags raised for that day, and three aids that apply the
weather clause of the fishable-day criteria to one source at a time.

The aids are aids, not determinations: FISHABLE (column C of the table) is
decided by a person.

Two variants are written with the same code:

* in the official workbook (``workbook.py``) the sheet also has the columns
  "Checked by", "Checked on" and "Notes". They belong to the person checking;
  their contents are read before the sheet is rebuilt and written back;
* in the AUTO workbook built from code (``layout.py``) the sheet is
  regenerated on every run, so it has no such columns.
"""

from copy import copy
from datetime import date, datetime

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import derive
from .table import COLUMNS, source_summary

__all__ = ["SHEET", "TITLE_TEXT", "HUMAN_COLUMNS", "aids", "read_human_columns", "write_review", "snapshot"]

SHEET = "Review"
TITLE_TEXT = "Review of the automatic values"
HUMAN_COLUMNS = ("Checked by", "Checked on", "Notes")
LIGHT_WINDS = ("LIGHT/VARIABLE", "CALM")
AID_LABELS = (
    ("AID ONLY, not a determination.\nCriteria met? Forecast: seas F and wind D, river T", "F", "D"),
    ("AID ONLY, not a determination.\nCriteria met? Bar report: seas K and wind I, river T", "K", "I"),
    ("AID ONLY, not a determination.\nCriteria met? Buoy: seas Q and wind O, river T", "Q", "O"),
)
VALUE_HEADERS = {
    "D": "Auto D\nforecast wind (kt)", "E": "Auto E\nforecast dir", "F": "Auto F\nforecast seas (ft)",
    "G": "Auto G\nwave detail (ft)", "I": "Auto I\nbar wind (kt)", "J": "Auto J\nbar dir",
    "K": "Auto K\nbar seas (ft)", "N": "Auto N\nbar restrictions", "O": "Auto O\nbuoy wind (kt)",
    "P": "Auto P\nbuoy dir", "Q": "Auto Q\nbuoy swell (ft)", "R": "Auto R\nDI wind (kt)",
    "S": "Auto S\nDI dir", "T": "Auto T\nriver at flood",
}
SOURCE_HEADERS = (("forecast", "Forecast", "issued"), ("bar", "Bar report", "observed"),
                  ("buoy", "Buoy", "observed"), ("di", "DI station", "observed"), ("river", "River", "observed"))

FONT = Font(name="Arial", size=10)
BOLD = Font(name="Arial", size=10, bold=True)
TITLE = Font(name="Arial", size=12, bold=True)
ITALIC = Font(name="Arial", size=10, italic=True)
HEAD_FILL = PatternFill("solid", fgColor="FFD9D9D9")
AID_FILL = PatternFill("solid", fgColor="FFDDEBF7")
HUMAN_FILL = PatternFill("solid", fgColor="FFE2EFDA")
FLAG_FILL = PatternFill("solid", fgColor="FFFFF2CC")
KEPT_FILL = PatternFill("solid", fgColor="FFFCE4D6")
THIN = Side(style="thin", color="FF808080")
WRAP_TOP = Alignment(wrap_text=True, vertical="top")
CENTER_TOP = Alignment(horizontal="center", vertical="top", wrap_text=True)


# ------------------------------------------------------------------------- aids

def _number(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _wind(v):
    if isinstance(v, str):
        return v.strip().upper() if v.strip().upper() in LIGHT_WINDS else None
    return _number(v)


def _flood(v):
    return v.strip().upper() if isinstance(v, str) and v.strip().upper() in ("YES", "NO") else None


def aids(values):
    """The three aids for one date: ``[True | False | None, ...]``.

    ``values`` maps column letters to the values to use. Each aid applies
    ``derive.fishable_by_criteria`` to one source: (seas F, wind D), (seas K,
    wind I), (seas Q, wind O), always with river T. None means an input is
    missing or is not a number.
    """
    out = []
    for _label, seas_col, wind_col in AID_LABELS:
        out.append(derive.fishable_by_criteria(_number(values.get(seas_col)), _wind(values.get(wind_col)),
                                               _flood(values.get("T"))))
    return out


def _aid_text(v):
    return "" if v is None else "met" if v else "not met"


# ------------------------------------------------- the checker's own columns

def _iso(v):
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, str):
        try:
            return date.fromisoformat(v.strip()[:10]).isoformat()
        except ValueError:
            return None
    return None


def _header_row(ws):
    for r in range(1, min(ws.max_row, 40) + 1):
        if isinstance(ws.cell(r, 1).value, str) and ws.cell(r, 1).value.strip().lower() == "date":
            return r
    return None


def read_human_columns(ws):
    """What the checker typed: ``{date: {column name: (value, number format, font, fill, alignment)}}``."""
    kept = {}
    head = _header_row(ws) if ws is not None else None
    if head is None:
        return kept
    where = {}
    for c in range(1, ws.max_column + 1):
        v = ws.cell(head, c).value
        if isinstance(v, str) and v.strip() in HUMAN_COLUMNS:
            where[v.strip()] = c
    for r in range(head + 1, ws.max_row + 1):
        d = _iso(ws.cell(r, 1).value)
        if not d:
            continue
        for name, c in where.items():
            cell = ws.cell(r, c)
            if cell.value not in (None, ""):
                kept.setdefault(d, {})[name] = (cell.value, cell.number_format, copy(cell.font),
                                                copy(cell.fill), copy(cell.alignment))
    return kept


# ------------------------------------------------------------------- the sheet

def _columns(with_human, with_kept):
    cols = [("Date", 11), ("Day", 5), ("Table row", 6), ("Flags: what to look at", 62)]
    if with_kept:
        cols.append(("Hand values kept\n(differ from the automatic value)", 34))
    if with_human:
        cols += [(HUMAN_COLUMNS[0], 13), (HUMAN_COLUMNS[1], 13), (HUMAN_COLUMNS[2], 34)]
    for col in COLUMNS:
        cols.append((VALUE_HEADERS[col], 17 if col == "N" else 9))
        if col == "N":
            cols.append(("Auto N note\n(restriction text)", 36))
    cols += [(label, 23) for label, _s, _w in AID_LABELS]
    for _key, label, kind in SOURCE_HEADERS:
        cols += [("%s file" % label, 46), ("%s captured" % label, 11), ("%s page time (%s)" % (label, kind), 27)]
    return cols


def _lines(text, width):
    if text in (None, ""):
        return 1
    return sum(max(1, -(-len(part) // max(1, int(width * 1.1)))) for part in str(text).split("\n"))


def write_review(ws, entries, notes, with_human=True, with_kept=True, human=None):
    """Fill a fresh worksheet with the review table.

    ``entries`` is a list, one per date in table order::

        {"date": "2025-12-10", "sheet_row": 24, "row": <table row or None>,
         "aid_values": {"D": ..}, "kept": ["D: sheet 40, automatic 30", ...]}

    ``notes`` are the lines shown above the table. ``human`` is what
    ``read_human_columns`` returned for the previous version of the sheet.
    """
    human = human or {}
    ws.sheet_view.showGridLines = True
    ws.cell(1, 1, TITLE_TEXT).font = TITLE
    r = 2
    for line in notes:
        ws.cell(r, 1, line).font = FONT
        r += 1
    head = r + 1
    cols = _columns(with_human, with_kept)
    index = {}
    for c, (label, width) in enumerate(cols, 1):
        cell = ws.cell(head, c, label)
        cell.font = BOLD
        cell.alignment = CENTER_TOP
        cell.border = Border(bottom=THIN)
        cell.fill = AID_FILL if label.startswith("AID") else HUMAN_FILL if label in HUMAN_COLUMNS else HEAD_FILL
        ws.column_dimensions[get_column_letter(c)].width = width
        index[label] = c
    ws.row_dimensions[head].height = 66

    r = head
    for entry in entries:
        r += 1
        row = entry.get("row")
        d = date.fromisoformat(entry["date"])
        cells = {"Date": d, "Day": d.strftime("%a"), "Table row": entry.get("sheet_row"),
                 "Flags: what to look at": "\n".join(row["flags"]) if row else ""}
        if with_kept:
            cells[cols[4][0]] = "\n".join(entry.get("kept") or [])
        if row:
            for col in COLUMNS:
                cells[VALUE_HEADERS[col]] = row["values"].get(col)
            cells["Auto N note\n(restriction text)"] = row.get("N_comment")
            for key, label, kind in SOURCE_HEADERS:
                files, times, observed, used_key = source_summary(row, key)
                if key == "bar" and used_key == "allbars" and files:
                    files = [f + " (all-bars page)" for f in files]
                cells["%s file" % label] = "\n".join(files)
                cells["%s captured" % label] = "\n".join(times)
                cells["%s page time (%s)" % (label, kind)] = "\n".join(observed)
        for (label, _s, _w), value in zip(AID_LABELS, aids(entry.get("aid_values") or {})):
            cells[label] = _aid_text(value)

        tallest = 1
        for label, width in cols:
            c = index[label]
            value = cells.get(label)
            cell = ws.cell(r, c, value if value != "" else None)
            cell.font = FONT
            cell.alignment = WRAP_TOP if width >= 20 else CENTER_TOP
            tallest = max(tallest, _lines(value, width))
            if label == "Date":
                cell.number_format = "yyyy-mm-dd"
            elif label.startswith("Flags") and value:
                cell.fill = FLAG_FILL
            elif label.startswith("Hand values kept") and value:
                cell.fill = KEPT_FILL
            elif label.startswith("AID"):
                cell.font = ITALIC
        for name, saved in (human.get(entry["date"]) or {}).items():
            if name in index and with_human:
                cell = ws.cell(r, index[name])
                cell.value, cell.number_format, cell.font, cell.fill, cell.alignment = saved
                tallest = max(tallest, _lines(saved[0], dict(cols)[name]))
        ws.row_dimensions[r].height = max(15, min(13 * tallest + 2, 200))

    ws.freeze_panes = ws.cell(head + 1, 4)
    ws.page_setup.orientation = "landscape"
    ws.print_title_rows = "%d:%d" % (head, head)
    if r > head:
        ws.auto_filter.ref = "A%d:%s%d" % (head, get_column_letter(len(cols)), r)
    return head


def snapshot(ws):
    """Every value on a sheet, for telling whether a rebuild changed anything."""
    if ws is None:
        return None
    rows = []
    for row in ws.iter_rows():
        values = [_iso(c.value) if isinstance(c.value, (date, datetime)) else c.value for c in row]
        while values and values[-1] in (None, ""):
            values.pop()
        rows.append(values)
    while rows and not rows[-1]:
        rows.pop()
    return rows
