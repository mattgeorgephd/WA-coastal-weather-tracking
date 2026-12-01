"""Update an existing LaPush-format workbook in place.

This is the optional path for the official table (the AUTO workbook built by
``layout.py`` needs none of it). ``update_workbook(src, out, rows)`` fills the
weather columns of the sheet ``LaPush`` from the table rows of
``table.build_table`` and leaves everything else as the people who own the
table made it.

Rules
-----
* Dates are matched to rows by reading the month label in column A, the day
  number in column B (a plain number or a formula such as ``=B77+1``) and the
  season in the title. Row numbers are never assumed.
* The pipeline owns the cells in columns D, E, F, G, I, J, K, N, O, P, Q, R,
  S and T of the date rows, and nothing else on that sheet. C, H, L, M, U, V,
  W, X and the totals are never written.
* Human edits win. The last value the pipeline wrote to each cell is kept in
  a hidden sheet ``_auto``. A cell is written only when it is empty or still
  holds that last automatic value. A cell a person has changed is left alone
  and listed on the ``Review`` sheet.
* The technician's conventions are followed: column N is "NO RESTRICTIONS" on
  green or "RESTRICTED" on yellow with a cell note holding the restriction
  text; "LIGHT/VARIABLE" goes in I with I:J merged. Fonts, borders,
  alignment and number formats of the cells are not touched.
* The ``Review`` sheet is rebuilt on every run; what a person typed under
  "Checked by", "Checked on" and "Notes" is carried over.
* After openpyxl has saved the file, the sheet's drawing part (the criteria
  text box) is put back and a result is stored next to every formula, see
  ``xlsxfix.py``.
"""

import os
import re
from copy import copy
from datetime import date, datetime, timezone

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Font

from . import layout, review, xlsxfix
from .captures import PACIFIC
from .formulas import Evaluator, ExcelError, Unsupported
from .table import COLUMNS, season_bounds

__all__ = ["WorkbookError", "OWNED", "AUTO_SHEET", "read_season", "date_rows", "restore_look", "save_repaired", "update_workbook"]

OWNED = COLUMNS
AUTO_SHEET = "_auto"
AUTO_NOTE = ("Written by fishable_days. Do not edit. This sheet holds the last value the pipeline wrote to each "
             "cell of the table, which is how hand edits are recognised and kept.")
AUTO_HEADER = ["date"] + list(OWNED) + ["N_note", "IJ_merged", "written_utc"]
STAMP_PREFIX = "Workbook last changed by the pipeline: "
FONT = Font(name="Arial", size=10)
BOLD = Font(name="Arial", size=10, bold=True)
_MONTH_NAMES = ("january february march april may june july august september october november december").split()
_COL = {letter: i for i, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ", 1)}


class WorkbookError(Exception):
    """The workbook cannot be updated as it is (wrong sheet, wrong season, no date rows)."""


# ------------------------------------------------------------------ small helpers

def _plain(v):
    """A cell value as plain data: rich text becomes a string, blank text becomes None."""
    if v is None or isinstance(v, (bool, int, float, datetime, date)):
        return v
    if not isinstance(v, str):
        v = "".join(str(part) for part in v) if hasattr(v, "__iter__") else str(v)
    return v if v.strip() else None


def _same(a, b):
    """Exactly the same content (numbers compared as numbers, text as typed)."""
    a, b = _plain(a), _plain(b)
    if a is None or b is None:
        return a is None and b is None
    na = isinstance(a, (int, float)) and not isinstance(a, bool)
    nb = isinstance(b, (int, float)) and not isinstance(b, bool)
    if na and nb:
        return abs(float(a) - float(b)) < 1e-9
    if na or nb:
        return False
    return str(a).strip() == str(b).strip()


def _show(v):
    v = _plain(v)
    if v is None:
        return "nothing"
    if isinstance(v, float):
        return ("%.2f" % v).rstrip("0").rstrip(".")
    return str(v)


def _month_number(label):
    """'Dec.' -> 12, 'Sept' -> 9, 'March' -> 3; None for anything that is not a month."""
    word = label.strip().lower().rstrip(".")
    if len(word) < 3 or not word.isalpha():
        return None
    for i, name in enumerate(_MONTH_NAMES, 1):
        if name.startswith(word) or (word == "sept" and i == 9):
            return i
    return None


# ------------------------------------------------------------- season and dates

def read_season(ws):
    """Season in the sheet's title ('FISHABLE DAYS - LA PUSH 2025-26' -> '2025-26'), or None."""
    for r in range(1, 6):
        for c in range(1, 5):
            v = _plain(ws.cell(r, c).value)
            if isinstance(v, str) and "FISHABLE" in v.upper():
                m = re.search(r"(\d{4})\s*[-/–]\s*(\d{4}|\d{2})\b", v)
                if m:
                    start = int(m.group(1))
                    if int(m.group(2)) % 100 == (start + 1) % 100:
                        return "%d-%02d" % (start, (start + 1) % 100)
    return None


def date_rows(ws, season):
    """``({date: row}, warnings)`` for the day rows of the sheet."""
    start = season_bounds(season)[0].year
    grid = {(c.row, c.column): c.value for row in ws.iter_rows(min_col=1, max_col=2) for c in row if c.value is not None}
    ev = Evaluator(lambda _sheet, r, c: _plain(grid.get((r, c))))
    rows, warnings = {}, []
    for r in range(1, ws.max_row + 1):
        label = _plain(grid.get((r, 1)))
        if not isinstance(label, str):
            continue
        month = _month_number(label)
        if month is None:
            continue
        try:
            day = ev.cell(None, r, 2)
        except (Unsupported, RecursionError):
            warnings.append("row %d: the day number in column B could not be worked out" % r)
            continue
        if isinstance(day, ExcelError) or isinstance(day, bool) or not isinstance(day, (int, float)) or day != int(day):
            continue
        try:
            d = date(start if month >= 7 else start + 1, month, int(day))
        except ValueError:
            warnings.append("row %d: %s %s is not a date in season %s" % (r, label, int(day), season))
            continue
        if d.isoformat() in rows:
            warnings.append("row %d repeats %s (first seen in row %d); the first row is used" % (r, d, rows[d.isoformat()]))
            continue
        rows[d.isoformat()] = r
    return rows, warnings


# ------------------------------------------------------------------ _auto sheet

def _read_auto(wb):
    state = {}
    if AUTO_SHEET not in wb.sheetnames:
        return state
    ws = wb[AUTO_SHEET]
    head = None
    for r in range(1, min(ws.max_row, 10) + 1):
        if ws.cell(r, 1).value == "date":
            head = r
    if head is None:
        return state
    names = [ws.cell(head, c).value for c in range(1, ws.max_column + 1)]
    for r in range(head + 1, ws.max_row + 1):
        d = ws.cell(r, 1).value
        if not isinstance(d, str):
            continue
        state[d] = {name: ws.cell(r, c).value for c, name in enumerate(names, 1) if name and c > 1}
    return state


def _filled(state):
    """The state without its empty entries, for comparing two runs."""
    out = {}
    for d, entry in state.items():
        kept = {k: v for k, v in entry.items() if v not in (None, "", False)}
        if kept:
            out[d] = kept
    return out


def _write_auto(wb, state):
    if AUTO_SHEET in wb.sheetnames:
        wb.remove(wb[AUTO_SHEET])
    ws = wb.create_sheet(AUTO_SHEET)
    ws.sheet_state = "hidden"
    ws.cell(1, 1, AUTO_NOTE).font = FONT
    for c, name in enumerate(AUTO_HEADER, 1):
        ws.cell(2, c, name).font = BOLD
    r = 2
    for d in sorted(state):
        entry = state[d]
        if not any(entry.get(k) not in (None, "", False) for k in AUTO_HEADER[1:-1]):
            continue
        r += 1
        ws.cell(r, 1, d).font = FONT
        for c, name in enumerate(AUTO_HEADER[1:], 2):
            v = entry.get(name)
            if v not in (None, ""):
                ws.cell(r, c, v).font = FONT
    ws.column_dimensions["A"].width = 12
    return ws


# ------------------------------------------------------- the technician's merges

def _pair_merged(ws, r):
    ref = "I%d:J%d" % (r, r)
    return any(rng.coord == ref for rng in ws.merged_cells.ranges)


def _merge_pair(ws, r):
    """Merge I:J on one row without changing either cell's style."""
    si, sj = copy(ws.cell(r, 9)._style), copy(ws.cell(r, 10)._style)
    ws.cell(r, 10).value = None
    ws.merge_cells(start_row=r, start_column=9, end_row=r, end_column=10)
    ws.cell(r, 9)._style = si
    ws._cells[(r, 10)]._style = sj


def _unmerge_pair(ws, r):
    """Undo ``_merge_pair``; J comes back as an ordinary cell with the style it had."""
    sj = copy(ws._cells[(r, 10)]._style)
    ws.unmerge_cells(start_row=r, start_column=9, end_row=r, end_column=10)
    ws.cell(r, 10)._style = sj


def _restore_merged_styles(wb, ws, original, warnings):
    """Give cells inside merged ranges the styles they have in the file (openpyxl rebuilds them on load)."""
    try:
        for (row, col), sid in xlsxfix.merged_cell_styles(original, ws.title).items():
            cell = ws._cells.get((row, col))
            if cell is not None and 0 <= sid < len(wb._cell_styles):
                cell._style = copy(wb._cell_styles[sid])
    except (AttributeError, IndexError, TypeError, KeyError) as exc:  # openpyxl internals changed
        warnings.append("styles of merged cells could not be restored (%s)" % type(exc).__name__)


def restore_look(wb, ws, original, warnings=None):
    """Undo two things openpyxl changes on load: styles inside merged ranges and the size of note boxes."""
    _restore_merged_styles(wb, ws, original, warnings if warnings is not None else [])
    for (row, col), (width, height) in xlsxfix.note_sizes(original, ws.title).items():
        cell = ws._cells.get((row, col))
        if cell is not None and getattr(cell, "comment", None) is not None:
            cell.comment.width, cell.comment.height = width, height


# ----------------------------------------------------------------------- update

class _Row:
    """The work on one date row: decide per cell whether to write, keep or report."""

    def __init__(self, ws, r, auto, n_note, last):
        self.ws, self.r, self.auto, self.n_note, self.last = ws, r, auto, n_note, dict(last or {})
        self.written, self.kept = [], []

    def cell(self, col):
        return self.ws.cell(self.r, _COL[col])

    def current(self, col):
        c = self.cell(col)
        return None if isinstance(c, MergedCell) else _plain(c.value)

    def owned(self, col):
        """True when the pipeline may write the cell: it is empty or still holds the last automatic value."""
        cur = self.current(col)
        return cur is None or (self.last.get(col) is not None and _same(cur, self.last.get(col)))

    def put(self, col, value):
        c = self.cell(col)
        if not _same(c.value, value):
            c.value = value
            self.written.append("%s%d" % (col, self.r))
        self.last[col] = value

    def plain_column(self, col):
        cur, new = self.current(col), self.auto.get(col)
        if isinstance(self.cell(col), MergedCell):
            if new is not None:
                self.kept.append("%s: the cell is inside a merged range, automatic value %s not written" % (col, _show(new)))
            return
        if self.owned(col):
            if new is not None:
                self.put(col, new)
            elif cur is not None:
                self.kept.append("%s: this run has no automatic value, the cell keeps %s from an earlier run" % (col, _show(cur)))
        elif new is not None and not _same(cur, new):
            self.kept.append("%s: table has %s, automatic value is %s" % (col, _show(cur), _show(new)))

    def wind_pair(self):
        """Columns I and J: 'LIGHT/VARIABLE' goes in I with I:J merged."""
        ws, r = self.ws, self.r
        new_i, new_j = self.auto.get("I"), self.auto.get("J")
        merged = _pair_merged(ws, r)
        if isinstance(new_i, str) and new_j is None and self.owned("I"):
            j_cell = ws.cell(r, 10)
            if merged:
                self.put("I", new_i)
            elif self.owned("J") and getattr(j_cell, "comment", None) is None:
                _merge_pair(ws, r)
                self.last["IJ_merged"] = True
                self.last["J"] = None
                self.written.append("I%d:J%d merged" % (r, r))
                self.put("I", new_i)
            else:
                self.put("I", new_i)
                self.kept.append("J: table has %s, so I and J were not merged" % _show(self.current("J")))
            return
        if merged and self.last.get("IJ_merged") and self.owned("I") and not isinstance(new_i, str) and new_i is not None:
            _unmerge_pair(ws, r)  # the pipeline merged it earlier; the wind is a number now
            self.last["IJ_merged"] = None
            self.written.append("I%d:J%d unmerged" % (r, r))
        self.plain_column("I")
        self.plain_column("J")

    def restrictions(self):
        """Column N: value, fill and the note with the restriction text."""
        cell = self.cell("N")
        before = list(self.written)
        self.plain_column("N")
        value = self.current("N")
        ours = self.last.get("N") is not None and _same(value, self.last.get("N"))
        if not ours:
            return
        if self.written != before:
            fill = layout.restriction_fill(value)
            if fill is not None:
                cell.fill = fill
        wanted = layout.note_text(self.n_note) if str(value).upper() in ("RESTRICTED", "CLOSED") else None
        have = cell.comment.text if cell.comment else None
        if have == wanted:
            self.last["N_note"] = wanted
        elif have is None or have == self.last.get("N_note"):
            cell.comment = layout.make_note(wanted) if wanted else None
            self.last["N_note"] = wanted
            self.written.append("N%d note" % self.r)
        else:
            self.kept.append("N: the cell note was written by hand and is kept")

    def run(self):
        for col in OWNED:
            if col == "I":
                self.wind_pair()
            elif col == "J":
                continue
            elif col == "N":
                self.restrictions()
            else:
                self.plain_column(col)
        return self


def save_repaired(wb, original, out, sheet, auto_notes=None):
    """Save ``wb`` to ``out`` and repair what openpyxl leaves out.

    ``original`` holds the parts of the file ``wb`` was loaded from. The
    sheet's drawing part is put back, a result is stored next to every formula
    and the notes get their formatting back. The file is written beside
    ``out`` first and moved into place only when complete.
    """
    out_dir = os.path.dirname(os.path.abspath(out))
    os.makedirs(out_dir, exist_ok=True)
    tmp = os.path.join(out_dir, ".%s.tmp" % os.path.basename(out))
    results, skipped = xlsxfix.compute_cached_values(wb)
    wb.save(tmp)
    try:
        parts = xlsxfix.read_parts(tmp)
        drawing = xlsxfix.restore_drawing(parts, original, sheet)
        cached = sum(xlsxfix.set_cached_values(parts, title, values) for title, values in results.items())
        restored, arial = xlsxfix.format_notes(parts, sheet, original=original, arial=auto_notes or {})
        xlsxfix.write_parts(tmp, parts)
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return {"drawing": drawing, "formulas_cached": cached, "formulas_not_cached": skipped,
            "notes_restored": restored, "notes_in_arial": arial}


def _old_stamp(ws):
    if ws is None:
        return None
    for r in range(1, 15):
        v = ws.cell(r, 1).value
        if isinstance(v, str) and v.startswith(STAMP_PREFIX):
            return v
    return None


def update_workbook(src, out, rows, season=None, sheet=layout.SHEET, now=None):
    """Fill the weather columns of the workbook at ``src`` and save the result to ``out``.

    ``rows`` are the table rows of ``table.build_table``. ``season`` ('2025-26')
    must agree with the season in the sheet's title when both are known.
    ``out`` may be the same path as ``src``. Returns a report dict; its
    ``changed`` entry says whether anything in the workbook is different.
    """
    now = now or datetime.now(timezone.utc)
    if os.path.splitext(src)[1].lower() != ".xlsx":
        raise WorkbookError("only .xlsx workbooks can be updated (a workbook with macros would lose them)")
    original = xlsxfix.read_parts(src)
    wb = load_workbook(src, rich_text=True)
    if sheet not in wb.sheetnames:
        raise WorkbookError("the workbook has no sheet named %s" % sheet)
    ws = wb[sheet]
    # the two sheets this tool rewrites must be its own
    for name, first_cell in ((review.SHEET, review.TITLE_TEXT), (AUTO_SHEET, AUTO_NOTE)):
        if name in wb.sheetnames and _plain(wb[name]["A1"].value) != first_cell:
            raise WorkbookError("the workbook already has a sheet named %s that this tool did not make; "
                                "rename that sheet and run again" % name)
    titled = read_season(ws)
    if season and titled and season_bounds(season) != season_bounds(titled):
        raise WorkbookError("the sheet's title says season %s but season %s was asked for; nothing was changed"
                            % (titled, season))
    season = titled or season
    if not season:
        raise WorkbookError("the season could not be read from the sheet's title; give it with --season")
    warnings = []
    where, date_warnings = date_rows(ws, season)
    warnings += date_warnings
    if not where:
        raise WorkbookError("no date rows were found on sheet %s (month label in column A, day number in column B)" % sheet)

    restore_look(wb, ws, original, warnings)

    state = _read_auto(wb)
    state_before = {d: dict(v) for d, v in state.items()}
    by_date = {row["date"]: row for row in rows}
    written, kept = [], {}
    for d in sorted(where, key=where.get):
        row = by_date.get(d)
        if row is None:
            continue
        work = _Row(ws, where[d], row["values"], row.get("N_comment"), state.get(d)).run()
        if work.written:
            work.last["written_utc"] = now.strftime("%Y-%m-%dT%H:%MZ")
        state[d] = work.last
        written += work.written
        if work.kept:
            kept[d] = work.kept
    not_in_sheet = sorted(d for d in by_date if d not in where)

    # ---- Review
    old_review = wb[review.SHEET] if review.SHEET in wb.sheetnames else None
    human = review.read_human_columns(old_review)
    before = review.snapshot(old_review)
    stamp = _old_stamp(old_review)
    entries = []
    for d in sorted(where, key=where.get):
        r = where[d]
        values = {col: (None if isinstance(ws.cell(r, _COL[col]), MergedCell) else _plain(ws.cell(r, _COL[col]).value))
                  for col in ("D", "F", "K", "I", "Q", "O", "T")}
        entries.append({"date": d, "sheet_row": r, "row": by_date.get(d), "aid_values": values, "kept": kept.get(d)})
    notes = [
        "One row per date of the %s sheet. The pipeline rewrites this sheet on every run, except the columns "
        "%s, which belong to the person checking and are kept." % (sheet, ", ".join(review.HUMAN_COLUMNS)),
        "The pipeline fills a cell of the table only when it is empty or still holds the value the pipeline wrote. "
        "A value typed by a person is never replaced; it is listed under 'Hand values kept'.",
        "The three AID columns apply the weather clause (seas 12 ft or less, wind 25 kt or less, river below flood "
        "stage) to the values now in the table, one source at a time. They are aids, not determinations.",
        "FISHABLE (column C of the table) is decided by a person. Flags are explained in docs/TECHNICIAN_CHECK.md.",
    ]
    if not_in_sheet:
        notes.append("%d date(s) with captures have no row on the %s sheet (%s to %s)."
                     % (len(not_in_sheet), sheet, not_in_sheet[0], not_in_sheet[-1]))

    def build(stamp_line):
        if review.SHEET in wb.sheetnames:
            position = wb.sheetnames.index(review.SHEET)
            wb.remove(wb[review.SHEET])
            new = wb.create_sheet(review.SHEET, position)
        else:
            new = wb.create_sheet(review.SHEET)
        review.write_review(new, entries, notes + [stamp_line], with_human=True, with_kept=True, human=human)
        return new

    new_stamp = STAMP_PREFIX + now.astimezone(PACIFIC).strftime("%Y-%m-%d %H:%M %Z")
    new_review = build(stamp or new_stamp)
    auto_changed = _filled(state) != _filled(state_before)
    changed = bool(written) or auto_changed or before != review.snapshot(new_review)
    if changed and stamp is not None:
        new_review = build(new_stamp)
    _write_auto(wb, state)
    for other in wb.worksheets:
        other.sheet_view.tabSelected = other.title == sheet
    wb.active = wb.sheetnames.index(sheet)

    auto_notes = {"N%d" % where[d]: e["N_note"] for d, e in state.items() if d in where and e.get("N_note")}
    saved = save_repaired(wb, original, out, sheet, auto_notes)
    return {"season": season, "sheet": sheet, "dates_in_sheet": len(where), "dates_with_values": len([d for d in where if d in by_date]),
            "written": written, "kept": kept, "not_in_sheet": not_in_sheet, "warnings": warnings,
            "changed": changed, "out": out, **saved}
