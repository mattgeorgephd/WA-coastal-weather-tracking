"""Build the AUTO workbook from code.

``build_workbook(season, rows)`` makes a fresh workbook with two sheets:

* ``LaPush`` has the weather columns in the same rows and columns as the
  official fishable-days table: title in A1, column headers in rows 10 to 13,
  one row per day from row 15 (Dec 1) through Mar 3, H = F + G and
  M = K + L as formulas. Columns C (FISHABLE), U and V (crab landings) are
  filled by a person in the official table and stay empty here.
* ``Review`` lists, per date, the source files, capture times, page times,
  flags and the three aids (see ``review.py``).

The conventions of the official table are followed for the cells the pipeline
fills: column N is "NO RESTRICTIONS" on green or "RESTRICTED" on yellow with a
cell note holding the restriction text, and "LIGHT/VARIABLE" is written in I
with I:J merged.

``write_auto_workbook`` saves the workbook with a stored result for every
formula. Nothing in the file depends on the time of the run, so the same
captures always give the same bytes.
"""

import os
from datetime import date, datetime, timedelta, timezone

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.properties import PageSetupProperties

from . import review, xlsxfix
from .table import COLUMNS, season_bounds

__all__ = ["SHEET", "FIRST_DAY_ROW", "FILL_NO_RESTRICTIONS", "FILL_RESTRICTED", "FILL_CLOSED",
           "NOTE_AUTHOR", "restriction_fill", "note_text", "note_box", "season_days", "auto_workbook_name",
           "build_workbook", "write_auto_workbook"]

SHEET = "LaPush"
FIRST_DAY_ROW = 15
HEADER_ROWS = (10, 13)

# column N, as the technician fills it
FILL_NO_RESTRICTIONS = "FF92D050"
FILL_RESTRICTED = "FFFFFF00"
FILL_CLOSED = "FFFF0000"
NOTE_AUTHOR = "fishable_days"
NOTE_HEADING = "Automatic, from the bar report:"

MONTH_LABEL = {11: "Nov.", 12: "Dec.", 1: "Jan.", 2: "Feb.", 3: "Mar.", 4: "Apr.", 5: "May", 6: "Jun.",
               7: "Jul.", 8: "Aug.", 9: "Sep.", 10: "Oct."}
PERSON_LABEL = "filled by a person in the official table"

FONT = Font(name="Arial", size=10)
BOLD = Font(name="Arial", size=10, bold=True)
TITLE = Font(name="Arial", size=14, bold=True)
SMALL = Font(name="Arial", size=8, italic=True)
CENTER = Alignment(horizontal="center", vertical="center")
CENTER_WRAP = Alignment(horizontal="center", vertical="center", wrap_text=True)
THIN = Side(style="thin", color="FF000000")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="FFD9D9D9")
DATE_FILL = PatternFill("solid", fgColor="FFEDEDED")
PERSON_FILL = PatternFill("solid", fgColor="FFF2F2F2")

# (cell, text) of the header block, rows 10 to 13, placed as in the official table
HEADERS = (
    ("D10", "NOAA FORECAST"), ("I10", "USCG QUILLAYUTE BAR REPORT"), ("O10", "CAPE ELIZABETH BUOY"),
    ("R10", "DI STATION"), ("T10", "BOGACHIEL"), ("U10", "CRAB"),
    ("A11", "DATE"), ("D11", "WINDS"), ("F11", "SEAS"), ("I11", "WINDS"), ("K11", "SEAS"), ("N11", "USCG"),
    ("O11", "WINDS"), ("Q11", "SEAS"), ("R11", "WINDS"), ("T11", "RIVER"), ("U11", "LANDINGS"),
    ("A12", "MONTH"), ("B12", "DAY"), ("C12", "FISHABLE"), ("D12", "MAX"), ("E12", "DIR"), ("F12", "MAX"),
    ("G12", "MAX WIND"), ("H12", "COMB"), ("I12", "MAX"), ("J12", "DIR"), ("K12", "MAX"), ("L12", "MAX WIND"),
    ("M12", "COMB"), ("N12", "BAR CROSSING"), ("O12", "MAX"), ("P12", "DIR"), ("Q12", "MAX"), ("R12", "MAX"),
    ("S12", "DIR"), ("T12", "@ FLOOD"), ("U12", "(by a person)"),
    ("C13", "(by a person)"), ("D13", "SPEED (kt)"), ("F13", "SWELL (ft)"), ("G13", "WAVE (ft)"),
    ("H13", "SEAS (ft)"), ("I13", "SPEED (kt)"), ("K13", "SWELL (ft)"), ("L13", "WAVE (ft)"),
    ("M13", "SEAS (ft)"), ("N13", "RESTRICTIONS"), ("O13", "SPEED (kt)"), ("Q13", "SWELL (ft)"),
    ("R13", "SPEED (kt)"), ("T13", "LEVEL"), ("U13", "(number)"), ("V13", "(pounds)"),
)
# K11:M11 and the three U:V merges are in the official table; the others only keep the group titles on one line
HEADER_MERGES = ("K11:M11", "U10:V10", "U11:V11", "U12:V12",
                 "D10:H10", "I10:N10", "O10:Q10", "R10:S10", "D11:E11", "F11:H11", "I11:J11", "O11:P11", "R11:S11")
WIDTHS = {"A": 10.5, "B": 8, "C": 13, "D": 11.5, "E": 8, "F": 10.5, "G": 12, "H": 10.5, "I": 10.7, "J": 6.5,
          "K": 11.5, "L": 11.5, "M": 11.5, "N": 21, "O": 11, "P": 6.7, "Q": 11, "R": 11.5, "S": 6.5,
          "T": 12.5, "U": 9.5, "V": 9.5}
LAST_COLUMN = 22  # V


# ------------------------------------------------- conventions shared with workbook.py

def restriction_fill(value):
    """Fill of a column N cell for its value, or None for a value the convention does not cover."""
    text = (value or "").strip().upper() if isinstance(value, str) else ""
    color = {"NO RESTRICTIONS": FILL_NO_RESTRICTIONS, "RESTRICTED": FILL_RESTRICTED, "CLOSED": FILL_CLOSED}.get(text)
    return PatternFill("solid", fgColor=color) if color else None


def note_text(restrictions):
    """Text of the cell note on column N, or None when there is nothing to say."""
    return "%s\n%s" % (NOTE_HEADING, restrictions) if restrictions else None


def note_box(text):
    """(width, height) in pixels of a note box that shows ``text`` without clipping."""
    lines = sum(max(1, -(-len(part) // 34)) for part in text.split("\n"))
    return 200, max(60, 16 * lines + 14)


def make_note(text):
    width, height = note_box(text)
    return Comment(text, NOTE_AUTHOR, height=height, width=width)


# ------------------------------------------------------------------------ dates

def season_days(season, rows=()):
    """The days of the table: Dec 1 through Mar 3, or through the last capture if that is later."""
    start = season_bounds(season)[0].year
    first, last = date(start, 12, 1), date(start + 1, 3, 3)
    for row in rows:
        d = date.fromisoformat(row["date"])
        if last < d <= season_bounds(season)[1]:
            last = d
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def auto_workbook_name(season):
    """'2026-27' -> 'Fishable_Days_La_Push.2026.2027.AUTO.xlsx'."""
    start = season_bounds(season)[0].year
    return "Fishable_Days_La_Push.%d.%d.AUTO.xlsx" % (start, start + 1)


def _last_capture(rows):
    stamps = [e["captured_at"] for row in rows for entries in row["sources"].values() for e in entries
              if e.get("captured_at")]
    return max(stamps) if stamps else None


# --------------------------------------------------------------------- workbook

def _write_table_sheet(ws, season, rows, days):
    by_date = {row["date"]: row for row in rows}
    ws.title = SHEET
    ws["A1"] = "FISHABLE DAYS - LA PUSH %s (AUTO)" % season
    ws["A1"].font = TITLE
    last = _last_capture(rows)
    notes = [
        "Automatic copy of the weather columns, read from the daily capture PDFs. The PDFs stay the record to check against.",
        "Columns C (FISHABLE), U and V (crab landings) are %s. They stay empty here." % PERSON_LABEL,
        "Column H is F + G and column M is K + L, the same arithmetic as the official table.",
        "The Review sheet lists the source file, capture time, page time and flags for each day.",
        "Captures read through: %s." % (last[:16].replace("T", " ") + " Pacific time" if last else "none yet"),
    ]
    for i, line in enumerate(notes):
        ws.cell(3 + i, 1, line).font = FONT

    for coord, text in HEADERS:
        ws[coord] = text
    for r in range(HEADER_ROWS[0], HEADER_ROWS[1] + 1):
        for c in range(1, LAST_COLUMN + 1):
            cell = ws.cell(r, c)
            cell.font = SMALL if cell.value == "(by a person)" else BOLD
            cell.fill = HEAD_FILL
            cell.alignment = CENTER_WRAP
            cell.border = BOX
    for ref in HEADER_MERGES:
        ws.merge_cells(ref)

    for i, d in enumerate(days):
        r = FIRST_DAY_ROW + i
        row = by_date.get(d.isoformat())
        values = row["values"] if row else {}
        ws.cell(r, 1, MONTH_LABEL[d.month])
        ws.cell(r, 2, d.day)
        ws.cell(r, 8, "=F%d+G%d" % (r, r))
        ws.cell(r, 13, "=K%d+L%d" % (r, r))
        for col in COLUMNS:
            if values.get(col) is not None:
                ws["%s%d" % (col, r)] = values[col]
        for c in range(1, LAST_COLUMN + 1):
            cell = ws.cell(r, c)
            cell.font = FONT
            cell.alignment = CENTER
            cell.border = BOX
            if c <= 2:
                cell.fill = DATE_FILL
            elif c in (3, 21, 22):
                cell.fill = PERSON_FILL
        n = ws.cell(r, 14)
        fill = restriction_fill(n.value)
        if fill:
            n.fill = fill
        text = note_text(row.get("N_comment") if row else None)
        if text and n.value in ("RESTRICTED", "CLOSED"):
            n.comment = make_note(text)
        if isinstance(values.get("I"), str) and values.get("J") is None:
            ws.merge_cells(start_row=r, start_column=9, end_row=r, end_column=10)

    for letter, width in WIDTHS.items():
        ws.column_dimensions[letter].width = width
    ws.row_dimensions[1].height = 21
    ws.freeze_panes = "A14"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_title_rows = "1:13"


def build_workbook(season, rows):
    """A fresh AUTO workbook for ``season`` from the table rows of ``table.build_table``."""
    days = season_days(season, rows)
    wb = Workbook()
    _write_table_sheet(wb.active, season, rows, days)

    by_date = {row["date"]: row for row in rows}
    entries = []
    for i, d in enumerate(days):
        row = by_date.get(d.isoformat())
        entries.append({"date": d.isoformat(), "sheet_row": FIRST_DAY_ROW + i, "row": row,
                        "aid_values": row["values"] if row else {}})
    outside = sorted(set(by_date) - {d.isoformat() for d in days})
    notes = [
        "One row per date of the %s sheet. This file is rebuilt from the capture records on every run." % SHEET,
        "Checks are recorded in the official table, not here: anything typed into this file is lost at the next run.",
        "The three AID columns apply the weather clause (seas 12 ft or less, wind 25 kt or less, river below flood "
        "stage) to one source at a time. They are aids, not determinations.",
        "FISHABLE (column C of the table) is decided by a person. Flags are explained in docs/TECHNICIAN_CHECK.md.",
    ]
    if outside:
        notes.append("%d date(s) with captures fall outside the table (%s to %s); they are in table_auto.csv."
                     % (len(outside), outside[0], outside[-1]))
    ws = wb.create_sheet(review.SHEET)
    review.write_review(ws, entries, notes, with_human=False, with_kept=False)

    last = _last_capture(rows)
    stamp = datetime.fromisoformat(last).astimezone(timezone.utc).replace(tzinfo=None) if last else datetime(2000, 1, 1)
    wb.properties.creator = NOTE_AUTHOR
    wb.properties.title = "Fishable days, La Push, %s (AUTO)" % season
    wb.properties.created = stamp
    wb.properties.modified = stamp
    return wb


def write_auto_workbook(path, season, rows):
    """Build the AUTO workbook and save it, with a stored result for every formula."""
    wb = build_workbook(season, rows)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    wb.save(tmp)
    try:
        parts = xlsxfix.read_parts(tmp)
        results, skipped = xlsxfix.compute_cached_values(wb)
        for title, values in results.items():
            xlsxfix.set_cached_values(parts, title, values)
        notes = {c.coordinate: c.comment.text for row in wb[SHEET].iter_rows(min_col=14, max_col=14)
                 for c in row if c.comment}
        xlsxfix.format_notes(parts, SHEET, arial=notes)
        xlsxfix.set_modified(parts, wb.properties.created)
        xlsxfix.write_parts(tmp, parts)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return {"path": path, "formulas_not_cached": skipped}
