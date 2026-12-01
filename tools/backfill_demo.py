#!/usr/bin/env python3
"""Backfill check: fill a cleared copy of a hand-filled table and compare with the hand values.

What it does
------------
1. Copies the hand-filled workbook and, in the copy only, empties the weather
   cells the pipeline owns (columns D, E, F, G, I, J, K, N, O, P, Q, R, S, T
   of the date rows, with the fills, notes and I:J merges that go with them).
2. Runs the local update over the capture PDFs, the same code as
   ``python -m fishable_days update --source local``, and saves the result as
   ``<workbook name>.AUTO.xlsx``.
3. Compares every hand-entered weather value with the automatic one for the
   days a person filled in (the days with an entry in column C).

Outputs, all in ``--out-dir``::

    <name>.AUTO.xlsx          the copy, filled by the pipeline
    comparison_<season>.csv   date, column, hand value, auto value, match
    backfill_report.md        agreement per column, days filled beyond the hand-filled ones
    generated/                data/<season>/ and output/<season>/ as the update command writes them

The hand-filled workbook is only read. The outputs hold hand-entered values,
so ``--out-dir`` must be outside the repository.

Usage:
    python3 tools/backfill_demo.py --workbook /path/Fishable_Days_La_Push.2025.2026.xlsx \
        --pdf-dir "/path/2025-26 - archive" --pdf-dir "/path/QIN - weather" \
        --season 2025-26 --out-dir /path/outside/the/repo
"""

import argparse
import csv
import os
import re
import sys
import tempfile
from copy import copy

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from fishable_days import captures, ingest, table, workbook, xlsxfix  # noqa: E402

COLS = list(workbook.OWNED)
COL_INDEX = {c: ord(c) - 64 for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}


def read_table(path, sheet, season):
    """``({date: {column: value}}, {date: row})`` of the date rows: column C and the weather columns."""
    from openpyxl import load_workbook
    ws = load_workbook(path, rich_text=True)[sheet]
    where, _warnings = workbook.date_rows(ws, season)
    out = {}
    for d, r in where.items():
        out[d] = {c: workbook._plain(ws.cell(r, COL_INDEX[c]).value) for c in ["C"] + COLS}
    return out, where


def make_cleared_copy(src, dst, sheet, season):
    """Save a copy of ``src`` whose pipeline-owned cells are empty; everything else is kept."""
    from openpyxl import load_workbook
    from openpyxl.styles import Border
    original = xlsxfix.read_parts(src)
    wb = load_workbook(src, rich_text=True)
    ws = wb[sheet]
    where, _warnings = workbook.date_rows(ws, season)
    workbook.restore_look(wb, ws, original)
    rows = sorted(where.values())
    # a date row nobody has filled yet shows how an empty row looks
    blank = [r for r in rows if not workbook._pair_merged(ws, r) and ws.cell(r, 14).comment is None
             and all(ws.cell(r, COL_INDEX[c]).value is None for c in COLS)]
    for r in rows:
        template = min(blank, key=lambda b: abs(b - r)) if blank else None
        if workbook._pair_merged(ws, r):
            workbook._unmerge_pair(ws, r)
            if template:  # a merged pair has no line between I and J; give it back
                i, j = ws.cell(r, 9), ws.cell(r, 10)
                i.border = Border(left=i.border.left, right=copy(ws.cell(template, 9).border.right),
                                  top=i.border.top, bottom=i.border.bottom)
                j.border = Border(left=copy(ws.cell(template, 10).border.left), right=j.border.right,
                                  top=j.border.top, bottom=j.border.bottom)
        for c in COLS:
            ws.cell(r, COL_INDEX[c]).value = None
        n = ws.cell(r, 14)
        n.comment = None
        if template:
            n.fill = copy(ws.cell(template, 14).fill)
    workbook.save_repaired(wb, original, dst, sheet)
    return len(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--workbook", required=True, help="the hand-filled workbook (only read)")
    ap.add_argument("--pdf-dir", action="append", required=True, help="folder with capture PDFs; may be repeated")
    ap.add_argument("--season", required=True, help="for example 2025-26")
    ap.add_argument("--out-dir", required=True, help="where the outputs go; must be outside the repository")
    ap.add_argument("--sheet", default="LaPush")
    args = ap.parse_args(argv)
    out_dir = os.path.abspath(args.out_dir)
    if os.path.commonpath([out_dir, REPO]) == REPO:
        ap.error("--out-dir must be outside the repository: the outputs hold hand-entered values")
    os.makedirs(out_dir, exist_ok=True)

    hand, where = read_table(args.workbook, args.sheet, args.season)
    name = re.sub(r"^[0-9a-f]{8}-", "", os.path.basename(args.workbook))  # drop an upload prefix
    auto_path = os.path.join(out_dir, os.path.splitext(name)[0] + ".AUTO.xlsx")
    root = os.path.join(out_dir, "generated")
    with tempfile.TemporaryDirectory() as tmp:
        cleared = os.path.join(tmp, "cleared.xlsx")
        cleared_rows = make_cleared_copy(args.workbook, cleared, args.sheet, args.season)
        # the local update, step by step as the command line does it
        records = [r for r in captures.load_captures(args.pdf_dir)
                   if r["source"] is not None and table.in_season(r["date"], args.season)]
        store = ingest.season_dir(os.path.join(root, "data"), args.season, "captures")
        for rec in records:
            captures.save_record(store, rec)
        rebuilt = ingest.rebuild(args.season, os.path.join(root, "data"), os.path.join(root, "output"))
        rows = table.build_table(captures.load_records(store), args.season)
        report = workbook.update_workbook(cleared, auto_path, rows, season=args.season, sheet=args.sheet)

    auto, _where = read_table(auto_path, args.sheet, args.season)
    filled_by_hand = sorted(d for d, v in hand.items() if v["C"] is not None)
    with_captures = sorted(r["date"] for r in rows if r["date"] in where and any(v is not None for v in r["values"].values()))
    later = [d for d in with_captures if not filled_by_hand or d > filled_by_hand[-1]]
    per_col = {c: 0 for c in COLS}
    csv_path = os.path.join(out_dir, "comparison_%s.csv" % args.season.replace("-", "_"))
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["date", "column", "hand value", "auto value", "match"])
        for d in filled_by_hand:
            for c in COLS:
                ok = table.values_agree(hand[d][c], auto[d][c])
                per_col[c] += ok
                w.writerow([d, c, table.show_value(hand[d][c], ""), table.show_value(auto[d][c], ""), "TRUE" if ok else "FALSE"])
    cells = len(filled_by_hand) * len(COLS)
    matched = sum(per_col.values())
    flagged = len([r for r in rows if r["flags"] and r["date"] in where])
    written = len([x for x in report["written"] if " " not in x])
    lines = [
        "# Backfill check: season %s" % args.season,
        "",
        "Workbook: a copy of the hand table with the weather cells of its %d date rows emptied, then filled by the local update." % cleared_rows,
        "Captures read: %d PDFs, %d dates with values (%s to %s)." % (rebuilt["captures"], len(with_captures), with_captures[0], with_captures[-1]),
        "Hand-filled days compared: %d (%s to %s)." % (len(filled_by_hand), filled_by_hand[0], filled_by_hand[-1]),
        "Cells compared: %d. Matching: %d (%.1f%%)." % (cells, matched, 100.0 * matched / cells),
        "",
        "| Column | " + " | ".join(COLS) + " |",
        "|---|" + "---|" * len(COLS),
        "| Days matching, of %d | " % len(filled_by_hand) + " | ".join(str(per_col[c]) for c in COLS) + " |",
        "",
        "Days after %s filled by the pipeline: %d (%s to %s). Dates with a flag: %d." % (
            filled_by_hand[-1], len(later), later[0] if later else "-", later[-1] if later else "-", flagged),
        "Cells written: %d. Hand values kept: %d. Criteria text box: %s. Formula results stored: %d." % (
            written, sum(len(v) for v in report["kept"].values()), report["drawing"].split(" ")[0], report["formulas_cached"]),
        "The cells that differ are the rows with match = FALSE in %s." % os.path.basename(csv_path),
        "Nothing in this folder belongs in the repository: these files hold hand-entered values.",
    ]
    with open(os.path.join(out_dir, "backfill_report.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print("\nWritten to %s:" % out_dir)
    for fn in sorted(os.listdir(out_dir)):
        print("  " + fn)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
