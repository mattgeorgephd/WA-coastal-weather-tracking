"""Command line: ``python -m fishable_days <command>``.

    ingest-inbox   take in every capture pointer waiting in inbox/, then rebuild
    ingest         take in one capture PDF from a link (--url) or a file (--file)
    rebuild        rebuild a season's CSV files and AUTO workbook from its stored records
    update         read a folder of capture PDFs (backfill), and optionally fill
                   the weather columns of an existing LaPush-format workbook

Paths are relative to the current directory unless ``--root`` says otherwise::

    inbox/                                   pointers waiting to be taken in
    data/<season>/captures/*.json            one record per capture
    data/<season>/captures.csv               the same, one readable line each
    data/<season>/table_auto.csv             automatic values and where they came from
    output/<season>/Fishable_Days_La_Push.<years>.AUTO.xlsx

Exit status: 0 done, 2 cannot run as asked (bad arguments, pdftotext missing,
workbook not usable), 3 one or more captures could not be taken in.
"""

import argparse
import os
import sys

from . import captures, ingest, table, workbook


def _paths(args):
    root = args.root or "."
    return (os.path.join(root, "inbox") if getattr(args, "inbox", None) is None else args.inbox,
            args.data_dir or os.path.join(root, "data"),
            args.output_dir or os.path.join(root, "output"))


def _say_rebuilt(r):
    print("rebuilt  %s: %d captures, %d dates, %d flagged -> %s" % (
        r["season"], r["captures"], r["dates"], r["flagged"], r["workbook"]))


def cmd_ingest_inbox(args):
    inbox, data_dir, output_dir = _paths(args)
    result = ingest.ingest_inbox(inbox, data_dir, output_dir, season=args.season)
    if not result["ingested"] and not result["failed"]:
        print("Nothing waiting in %s." % inbox)
    else:
        print("%d capture(s) taken in, %d failed." % (len(result["ingested"]), len(result["failed"])))
    if result["failed"]:
        print("Failed pointers were moved to %s with the reason added." % os.path.join(inbox, ingest.FAILED_DIR))
        return 3
    return 0


def cmd_ingest(args):
    _inbox, data_dir, output_dir = _paths(args)
    try:
        name = ingest.check_name(args.name)
        if args.file:
            with open(args.file, "rb") as fh:
                data = fh.read(ingest.MAX_BYTES + 1)
        else:
            print("Downloading %s from %s" % (name, ingest.check_url(args.url)))
            data = ingest.download(args.url)
        if args.keep_pdf:
            os.makedirs(os.path.dirname(os.path.abspath(args.keep_pdf)), exist_ok=True)
            with open(args.keep_pdf, "wb") as fh:
                fh.write(data)
        rec, season = ingest.ingest_pdf(name, data, data_dir, args.season)
    except ingest.IngestError as exc:
        print("Not taken in: %s" % exc, file=sys.stderr)
        return 3
    print("ingested %s (%s, %s %s)" % (rec["name"], rec["source"], rec["date"], rec["time"]))
    for problem in rec["problems"]:
        print("  problem: %s" % problem)
    _say_rebuilt(ingest.rebuild(season, data_dir, output_dir))
    return 0


def cmd_rebuild(args):
    _inbox, data_dir, output_dir = _paths(args)
    _say_rebuilt(ingest.rebuild(args.season, data_dir, output_dir))
    return 0


def cmd_update(args):
    _inbox, data_dir, output_dir = _paths(args)
    if args.workbook and not args.out:
        print("Give --out OUT.xlsx for the updated workbook (it may be the same path as --workbook).", file=sys.stderr)
        return 2
    if args.out and not args.workbook:
        print("--out needs --workbook.", file=sys.stderr)
        return 2
    records = captures.load_captures(args.pdf_dir)
    store = ingest.season_dir(data_dir, args.season, "captures")
    kept = unknown = other = 0
    for rec in records:
        if rec["source"] is None:
            unknown += 1
        elif not table.in_season(rec["date"], args.season):
            other += 1
        else:
            captures.save_record(store, rec)
            kept += 1
    print("Read %d PDF(s): %d stored for season %s, %d from other seasons, %d not capture files."
          % (len(records), kept, args.season, other, unknown))
    _say_rebuilt(ingest.rebuild(args.season, data_dir, output_dir))
    if not args.workbook:
        return 0
    rows = table.build_table(captures.load_records(store), args.season)
    report = workbook.update_workbook(args.workbook, args.out, rows, season=args.season, sheet=args.sheet)
    print("Workbook %s -> %s" % (args.workbook, report["out"]))
    print("  date rows found: %d, with captures: %d" % (report["dates_in_sheet"], report["dates_with_values"]))
    print("  cells written: %d" % len([w for w in report["written"] if " " not in w]))
    print("  dates where a hand value differs from the automatic value and was kept: %d" % len(report["kept"]))
    print("  drawing (criteria text box): %s" % report["drawing"])
    print("  formula results stored: %d" % report["formulas_cached"])
    if report["formulas_not_cached"]:
        print("  formulas left without a stored result: %s" % ", ".join(report["formulas_not_cached"][:10]))
    if report["not_in_sheet"]:
        print("  dates with captures but no row in the sheet: %d (%s to %s)"
              % (len(report["not_in_sheet"]), report["not_in_sheet"][0], report["not_in_sheet"][-1]))
    for w in report["warnings"]:
        print("  warning: %s" % w)
    if not report["changed"]:
        print("  nothing in the workbook changed")
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="python -m fishable_days",
                                 description="Read the daily capture PDFs and fill the fishable-days table.",
                                 epilog="See README.md for the whole flow.")
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--root", default=None, help="folder that holds inbox/, data/ and output/ (default: current directory)")
        p.add_argument("--data-dir", default=None, help="where data/<season>/ lives (default: <root>/data)")
        p.add_argument("--output-dir", default=None, help="where output/<season>/ lives (default: <root>/output)")

    p = sub.add_parser("ingest-inbox", help="take in every pointer waiting in inbox/")
    common(p)
    p.add_argument("--inbox", default=None, help="folder with the pointer files (default: <root>/inbox)")
    p.add_argument("--season", default=None, help="only accept captures of this season, for example 2026-27")
    p.set_defaults(func=cmd_ingest_inbox)

    p = sub.add_parser("ingest", help="take in one capture PDF")
    common(p)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--url", help="https link to the PDF (allowed hosts only)")
    src.add_argument("--file", help="a PDF on this machine")
    p.add_argument("--name", required=True, help="the capture's file name, for example 2026-12-01_090014_NOAA_Forecast.pdf")
    p.add_argument("--season", default=None, help="season the capture must belong to (default: from the capture date)")
    p.add_argument("--keep-pdf", default=None, help="also save the downloaded PDF to this path")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("rebuild", help="rebuild a season's CSV files and AUTO workbook")
    common(p)
    p.add_argument("--season", required=True)
    p.set_defaults(func=cmd_rebuild)

    p = sub.add_parser("update", help="read a folder of capture PDFs; optionally fill an existing workbook")
    common(p)
    p.add_argument("--source", choices=["local"], default="local", help="where the PDFs are (only 'local' for now)")
    p.add_argument("--pdf-dir", action="append", required=True, help="folder with capture PDFs; may be given more than once")
    p.add_argument("--season", required=True, help="for example 2025-26")
    p.add_argument("--workbook", default=None, help="an existing LaPush-format workbook to fill")
    p.add_argument("--out", default=None, help="where to save the filled workbook")
    p.add_argument("--sheet", default="LaPush", help="name of the table's sheet (default LaPush)")
    p.set_defaults(func=cmd_update)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    if getattr(args, "season", None):
        try:
            table.season_bounds(args.season)
        except ValueError as exc:
            print("Cannot run: %s" % exc, file=sys.stderr)
            return 2
    try:
        return args.func(args)
    except (captures.PdfToolMissing, workbook.WorkbookError, FileNotFoundError) as exc:
        print("Cannot run: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
