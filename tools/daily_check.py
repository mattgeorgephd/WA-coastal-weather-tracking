#!/usr/bin/env python3
"""Did the day's captures arrive, and is the day's table row complete?

    python3 tools/daily_check.py                    # today and yesterday, Pacific time
    python3 tools/daily_check.py --date 2026-12-02  # that day and the day before
    python3 tools/daily_check.py --pdf-dir DIR      # also fetch the day's PDFs and their text

The check reads the branch ``captures`` through git (it runs ``git fetch``
first unless ``--no-fetch`` is given), so it works from any clone of the
repository, on any branch. It changes nothing.

For each day it looks at
  * the captures that are due: the seven pages of 9 am and the bar report of
    11 am. A capture counts as due 15 minutes after its hour;
  * the problems noted in each capture's record;
  * the day's row in ``table_auto.csv``: empty cells and flags;
  * the same row in the AUTO workbook, which must hold the same values;
and, for the branch as a whole, at what is waiting in ``inbox/`` and what was
moved to ``inbox/failed/``.

It ends with ``RESULT: OK`` or with ``RESULT: LOOK`` and a numbered list.
``LOOK`` means a person should look, not that something is broken: a flag that
is right (a bar restriction read from unusual wording, say) is listed too.
Column S is always empty, because the Destruction Island station reports no
wind direction, and is not listed.

The check is meant to run once a morning, after the 9 am captures. For the
day before it therefore lists only what is new since 10:00 that morning
(``--seen-by``): the 11 am bar report, and flags the row has gained since
then. What is still open, a missing capture or an empty cell, is listed again.

The check cannot see the Zapier side (whether a workflow is switched on) or
the copy of the workbook in Dropbox. For the copy it prints the workbook's
size and Dropbox content hash, to compare with the file's details in Dropbox.

Exit status: 0 nothing to look at, 1 something to look at, 2 could not run.
"""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fishable_days import table  # noqa: E402
from fishable_days.captures import PACIFIC  # noqa: E402

# what is captured every day: (file label, first hour, last hour, due at), hours of the day, Pacific time
SLOTS = (
    ("NOAA_Forecast", 8.5, 10.5, 9.25),
    ("Quillayute_River_Bar_Report", 8.5, 10.5, 9.25),
    ("Coastal_Bar_Reports", 8.5, 10.5, 9.25),
    ("Cape_Elizabeth_Buoy", 8.5, 10.5, 9.25),
    ("DI_Station", 8.5, 10.5, 9.25),
    ("Bogachiel_River", 8.5, 10.5, 9.25),
    ("NOAA_coastal_waters_forecast", 8.5, 10.5, 9.25),
    ("Quillayute_River_Bar_Report", 10.5, 12.5, 11.25),
)
ALWAYS_EMPTY = ("S",)                 # DESW1 reports no wind direction
LIGHT_WINDS = ("LIGHT/VARIABLE", "CALM")   # written in I with I:J merged, so J is empty
WAITING_GRACE_MINUTES = 15            # a pointer newer than this is still being taken in
INBOX_KEEP = ("inbox/.gitkeep", "inbox/README.md")
FLAG_KINDS = ("missing capture", "parse problem", "page still loading", "unexpected hour", "old observation",
              "fallback", "bar closed")
_FLAG_SPLIT = re.compile(r"; (?=(?:%s): )" % "|".join(FLAG_KINDS))   # the CSV joins a row's flags with "; "
CAPTURE_SUBJECT = re.compile(r"capture: ((\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})(\d{2})_(.+))$")


class CheckError(Exception):
    """The check could not be run."""


# ---------------------------------------------------------------------- the rules

def _hours(hms):
    h, m, s = (int(x) for x in hms.split(":"))
    return h + m / 60.0 + s / 3600.0


def _clock(hours):
    return "%d:%02d" % (int(hours), round((hours - int(hours)) * 60))


def slots_due(day, now):
    """The captures of ``day`` (a date) that should be there at ``now`` (a Pacific datetime)."""
    if day < now.date():
        return list(SLOTS)
    if day > now.date():
        return []
    at = now.hour + now.minute / 60.0
    return [slot for slot in SLOTS if slot[3] <= at]


def find_capture(slot, day, records):
    """The first record that fills ``slot`` on ``day``, or None."""
    label, lo, hi, _due = slot
    hits = [r for r in records
            if r.get("stem") == label and r.get("date") == day.isoformat() and lo <= _hours(r["time"]) < hi]
    return min(hits, key=lambda r: r["time"]) if hits else None


def empty_cells(row):
    """Columns of a table row that hold nothing and normally hold something."""
    out = []
    for column in table.COLUMNS:
        if (row.get(column) or "").strip() or column in ALWAYS_EMPTY:
            continue
        if column == "J" and (row.get("I") or "").strip().upper() in LIGHT_WINDS:
            continue
        out.append(column)
    return out


def row_flags(row):
    """The flags of a table row, one per entry."""
    text = (row.get("flags") or "").strip()
    return [f.strip() for f in _FLAG_SPLIT.split(text) if f.strip()] if text else []


def check_day(day, now, records, row, pointers, book_row=None, earlier=None):
    """Look at one day.

    ``records`` are the capture records of the season, ``row`` the day's line of
    ``table_auto.csv`` (or None), ``pointers`` ``{capture name: time it reached
    GitHub}`` and ``book_row`` the day's values in the AUTO workbook
    (``{column: value}``), None when the workbook was not read, or False when
    the workbook has no row for the day.

    ``earlier`` is given for a day before the day of the check:
    ``{"cutoff": a time on that day, "row": the day's row as it was then}``.
    What was already there at the cutoff is left out, because the check of
    that morning listed it: problems noted in captures that had reached GitHub
    by then, and flags the row already had. A capture that is missing and a
    cell that is empty are listed again, because they are still open.

    Returns ``{"day", "due", "captures", "row", "empty", "flags", "changed",
    "look"}``; ``look`` lists what a person should look at and ``changed``
    what is different in the row since the cutoff (None for the day of the
    check).
    """
    due = slots_due(day, now)
    look, found = [], []
    for slot in due:
        rec = find_capture(slot, day, records)
        label = slot[0]
        window = "%s and %s" % (_clock(slot[1]), _clock(slot[2]))
        if rec is None:
            arrived = sorted(name for name in pointers
                             if name.startswith(day.isoformat()) and name.endswith("_" + label)
                             and slot[1] <= _hours("%s:%s:%s" % (name[11:13], name[13:15], name[15:17])) < slot[2])
            if arrived:
                look.append("%s: %s reached GitHub at %s but there is no record of it; the run that takes "
                            "captures in did not finish, or the capture was moved to inbox/failed/"
                            % (day, arrived[0], pointers[arrived[0]].strftime("%H:%M:%S")))
            else:
                look.append("%s: no %s capture between %s; nothing reached GitHub" % (day, label, window))
            continue
        name = rec["name"][:-4]
        found.append({"name": name, "time": rec["time"], "arrived": pointers.get(name), "sha256": rec.get("sha256")})
        seen = bool(earlier and pointers.get(name) and pointers[name] <= earlier["cutoff"])
        for problem in () if seen else rec.get("problems") or ():
            look.append("%s: %s: %s" % (day, rec["name"], problem))
    result = {"day": day, "due": len(due), "captures": found, "row": row, "empty": [], "flags": [],
              "changed": None, "look": look}
    if not due:
        return result
    if row is None:
        look.append("%s: the table has no row for this day" % day)
        return result
    result["empty"], result["flags"] = empty_cells(row), row_flags(row)
    old_flags = []
    if earlier:
        old = earlier.get("row")
        old_flags = row_flags(old) if old else []
        result["changed"] = ["the row is new"] if old is None else [
            "%s %s -> %s" % (c, old.get(c) or "-", row.get(c) or "-")
            for c in table.COLUMNS + ("N_note",) if (old.get(c) or "") != (row.get(c) or "")]
    if result["empty"]:
        look.append("%s: %s in the table row: %s" % (day, "still empty" if earlier else "empty",
                                                     ", ".join(result["empty"])))
    noted = " ".join(look)
    for flag in result["flags"]:
        if flag in old_flags or flag.split(": ", 2)[-1] in noted:   # seen before, or listed as a record's problem
            continue
        look.append("%s: flag: %s" % (day, flag))
    if book_row is False:
        look.append("%s: the AUTO workbook has no row for this day" % day)
    elif book_row is not None:
        differ = [c for c in table.COLUMNS if not table.values_agree(_cell(book_row.get(c)), _cell(row.get(c)))]
        if differ:
            look.append("%s: the AUTO workbook differs from the table in %s" % (day, ", ".join(differ)))
    return result


def _cell(v):
    """A value from the CSV or the workbook in comparable form: a number when it is one, text otherwise."""
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    text = str(v).strip()
    try:
        return float(text)
    except ValueError:
        return text


def check_inbox(files, pushed, now, errors=None):
    """Lines to look at for the files under ``inbox/``.

    ``files`` are the paths, ``pushed`` ``{path: time it was pushed}`` and
    ``errors`` ``{path: the reason stored with a failed pointer}``.
    """
    look, waiting = [], []
    for path in sorted(files):
        if path in INBOX_KEEP or not path.endswith(".json"):
            continue
        name = path.rsplit("/", 1)[-1][:-5]
        if path.startswith("inbox/failed/"):
            reason = (errors or {}).get(path) or "no reason stored"
            look.append("could not be taken in: %s (%s)" % (name, reason))
        elif not name.startswith("_"):
            when = pushed.get(path)
            age = (now - when).total_seconds() / 60.0 if when else None
            if age is not None and age < WAITING_GRACE_MINUTES:
                waiting.append(name)
            else:
                look.append("still waiting in inbox/: %s%s" % (
                    name, ", pushed %s" % when.strftime("%Y-%m-%d %H:%M") if when else ""))
    return look, waiting


# ------------------------------------------------------------- reading the branch

class Branch:
    """Read-only view of one git ref."""

    def __init__(self, repo, ref):
        self.repo, self.ref = repo, ref

    def git(self, *args, text=True):
        try:
            done = subprocess.run(("git", "-C", self.repo) + args, capture_output=True, check=True)
        except FileNotFoundError:
            raise CheckError("git was not found on PATH")
        except subprocess.CalledProcessError as exc:
            raise CheckError("git %s failed: %s" % (args[0], exc.stderr.decode("utf-8", "replace").strip()))
        return done.stdout.decode("utf-8") if text else done.stdout

    def fetch(self, remote, branch):
        self.git("fetch", "--quiet", remote, "+refs/heads/%s:refs/remotes/%s/%s" % (branch, remote, branch))

    def head(self):
        return self.git("rev-parse", "--short", self.ref).strip()

    def files(self, prefix):
        return [p for p in self.git("ls-tree", "-r", "--name-only", self.ref, "--", prefix).splitlines() if p]

    def read(self, path, text=True):
        return self.git("show", "%s:%s" % (self.ref, path), text=text)

    def last_change(self, path):
        stamp = self.git("log", "-1", "--format=%cI", self.ref, "--", path).strip()
        return datetime.fromisoformat(stamp).astimezone(PACIFIC) if stamp else None

    def at(self, when):
        """The branch as it was at ``when``: a view of the last commit made by then, or None."""
        sha = self.git("rev-list", "-1", "--before=%s" % when.isoformat(), self.ref).strip()
        return Branch(self.repo, sha) if sha else None

    def table_rows(self, season):
        """``{date: row}`` of the season's ``table_auto.csv``, empty when the file is not there."""
        path = "data/%s/table_auto.csv" % season
        if path not in self.files("data/%s/" % season):
            return {}
        return {r["date"]: r for r in csv.DictReader(io.StringIO(self.read(path)))}

    def pointers(self, since):
        """``{capture name: (time it reached GitHub, commit)}`` for the capture commits since ``since``."""
        out = {}
        log = self.git("log", "--since=%s" % since.isoformat(), "--format=%H%x09%cI%x09%s", self.ref)
        for line in log.splitlines():
            sha, stamp, subject = line.split("\t", 2)
            m = CAPTURE_SUBJECT.match(subject)
            if m:
                out.setdefault(m.group(1), (datetime.fromisoformat(stamp).astimezone(PACIFIC), sha))
        return out

    def pointer_file(self, commit, name):
        return json.loads(self.git("show", "%s:inbox/%s.json" % (commit, name)))


def dropbox_content_hash(data):
    """The hash Dropbox shows for a file: SHA-256 over the SHA-256 of each 4 MB block."""
    block = 4 * 1024 * 1024
    return hashlib.sha256(b"".join(hashlib.sha256(data[i:i + block]).digest()
                                   for i in range(0, len(data), block))).hexdigest()


def workbook_rows(data, season, days):
    """``{day: {column: value}}`` from the AUTO workbook's bytes; a day without a row maps to False."""
    from openpyxl import load_workbook
    from fishable_days import layout, workbook
    ws = load_workbook(io.BytesIO(data))[layout.SHEET]
    rows, _warnings = workbook.date_rows(ws, season)
    out = {}
    for day in days:
        r = rows.get(day.isoformat())
        out[day] = {c: ws["%s%d" % (c, r)].value for c in table.COLUMNS} if r else False
    return out


def fetch_pdfs(branch, captures, pointers, folder, say, used=()):
    """Download the PDFs of ``captures`` into ``folder`` and write their text beside them.

    ``used`` are the names of the files the table row was read from.
    """
    try:
        from fishable_days import ingest
    except ImportError as exc:
        say("  the PDFs were not fetched: %s" % exc)
        return
    os.makedirs(folder, exist_ok=True)
    have_pdftotext = shutil.which("pdftotext") is not None
    for cap in captures:
        name = cap["name"]
        if name not in pointers:
            say("  %s: no pointer in the branch's history, the PDF was not fetched" % name)
            continue
        pdf = os.path.join(folder, name + ".pdf")
        try:
            data = ingest.download(branch.pointer_file(pointers[name][1], name)["pdf_url"])
        except (ingest.IngestError, CheckError, KeyError, ValueError) as exc:
            say("  %s: the PDF could not be fetched: %s" % (name, exc))
            continue
        with open(pdf, "wb") as fh:
            fh.write(data)
        same = "the file that was read" if hashlib.sha256(data).hexdigest() == cap.get("sha256") else \
            "NOT the file that was read (the SHA-256 differs)"
        same += ", used for the row" if name + ".pdf" in used else ", not used for the row"
        if have_pdftotext:
            subprocess.run(["pdftotext", "-layout", pdf, pdf[:-4] + ".txt"], check=False)
            say("  %s.txt  (%s)" % (pdf[:-4], same))
        else:
            say("  %s  (%s; pdftotext is not installed, no text was written)" % (pdf, same))


# ----------------------------------------------------------------------- the run

def run(args, say=print):
    now = datetime.fromisoformat(args.now) if args.now else datetime.now(PACIFIC)
    now = now.replace(tzinfo=PACIFIC) if now.tzinfo is None else now.astimezone(PACIFIC)
    day = date.fromisoformat(args.date) if args.date else now.date()
    days = [day - timedelta(days=i) for i in range(max(1, args.days))]
    seen_by = datetime.strptime(args.seen_by, "%H:%M").time()
    branch = Branch(args.repo, args.ref)
    if not args.no_fetch:
        branch.fetch(args.remote, args.branch)
    say("Daily check for %s, run %s, %s at %s" % (day, now.strftime("%Y-%m-%d %H:%M %Z"), args.ref, branch.head()))
    look = []

    # inbox
    inbox = branch.files("inbox/")
    pushed = {p: branch.last_change(p) for p in inbox if p not in INBOX_KEEP}
    errors = {}
    for p in inbox:
        if p.startswith("inbox/failed/") and p.endswith(".json"):
            try:
                errors[p] = json.loads(branch.read(p)).get("error")
            except (ValueError, CheckError):
                errors[p] = None
    inbox_look, waiting = check_inbox(inbox, pushed, now, errors)
    look += inbox_look
    say("inbox: %s" % ("; ".join(inbox_look) if inbox_look else "nothing waiting, nothing failed"))
    if waiting:
        say("inbox: just pushed and being taken in: %s" % ", ".join(waiting))

    pointers = branch.pointers(datetime.combine(days[-1], datetime.min.time(), PACIFIC)) if days else {}
    arrived = {name: when for name, (when, _sha) in pointers.items()}
    results = []
    for season in sorted({table.season_of(d.isoformat()) for d in days}):
        season_days = [d for d in days if table.season_of(d.isoformat()) == season]
        folder = "data/%s" % season
        stored = branch.files(folder + "/captures/")
        first = min((os.path.basename(p)[:10] for p in stored), default=None)
        names = [p for p in stored if any(os.path.basename(p).startswith(d.isoformat()) for d in season_days)]
        records = [json.loads(branch.read(p)) for p in names]
        rows = branch.table_rows(season)
        book_path = "output/%s/%s" % (season, _book_name(season))
        book, book_rows = None, {}
        if book_path in branch.files("output/%s/" % season):
            book = branch.read(book_path, text=False)
            try:
                book_rows = workbook_rows(book, season, season_days)
            except ImportError:
                say("workbook: openpyxl is not installed, the workbook's values were not compared")
            except Exception as exc:  # a workbook that cannot be opened is itself a finding
                look.append("the AUTO workbook could not be read: %s" % exc)
        elif any(slots_due(d, now) for d in season_days if not first or d.isoformat() >= first):
            look.append("there is no AUTO workbook at %s" % book_path)
        for d in season_days:
            if first and d.isoformat() < first:
                results.append({"day": d, "skipped": "before the first capture of the season (%s)" % first,
                                "captures": [], "look": []})
                continue
            earlier = None
            if d != day:
                cutoff = datetime.combine(d, seen_by, PACIFIC)
                then = branch.at(cutoff)
                earlier = {"cutoff": cutoff, "row": then.table_rows(season).get(d.isoformat()) if then else None}
            results.append(check_day(d, now, records, rows.get(d.isoformat()), arrived, book_rows.get(d), earlier))
        if book is not None:
            changed = branch.last_change(book_path)
            say("workbook: %s, %d bytes, last changed %s, Dropbox content hash %s" % (
                book_path, len(book), changed.strftime("%Y-%m-%d %H:%M:%S %Z") if changed else "?",
                dropbox_content_hash(book)))

    results.sort(key=lambda res: res["day"], reverse=True)
    for res in results:
        say("")
        say("%s" % res["day"])
        if res.get("skipped"):
            say("  not checked: %s" % res["skipped"])
            continue
        if not res["due"]:
            say("  no capture is due yet")
            continue
        say("  captures: %d of %d due are there" % (len(res["captures"]), res["due"]))
        for cap in res["captures"]:
            say("    %s  %-30s reached GitHub %s" % (
                cap["time"], cap["name"][18:], cap["arrived"].strftime("%H:%M:%S") if cap["arrived"] else "?"))
        if res["row"] is not None:
            say("  table row: " + "  ".join("%s=%s" % (c, res["row"].get(c) or "-") for c in table.COLUMNS))
            if res["row"].get("N_note"):
                say("  restriction: %s" % res["row"]["N_note"])
            say("  bar values from: %s, captured %s, observed %s" % (
                res["row"].get("bar_page") or "-", res["row"].get("bar_captured") or "-",
                res["row"].get("bar_observed") or "-"))
            say("  flags: %s" % ("; ".join(res["flags"]) if res["flags"] else "none"))
            if res["changed"] is not None:
                say("  since %s that morning: %s" % (args.seen_by, "; ".join(res["changed"]) or "no change in the row"))
        look += res["look"]

    if args.pdf_dir and results:
        say("")
        say("PDFs of %s:" % day)
        row = results[0].get("row") or {}
        used = [f.strip() for key, value in row.items() if key.endswith("_file") for f in (value or "").split(" | ")]
        fetch_pdfs(branch, results[0]["captures"], pointers, args.pdf_dir, say, used)

    say("")
    if look:
        say("RESULT: LOOK, %d item%s" % (len(look), "" if len(look) == 1 else "s"))
        for i, line in enumerate(look, 1):
            say("  %d. %s" % (i, line))
        return 1
    say("RESULT: OK")
    return 0


def _book_name(season):
    start = table.season_bounds(season)[0].year
    return "Fishable_Days_La_Push.%d.%d.AUTO.xlsx" % (start, start + 1)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--date", help="the day to check, YYYY-MM-DD (default: today, Pacific time)")
    ap.add_argument("--days", type=int, default=2, help="how many days to check, counting back (default 2)")
    ap.add_argument("--pdf-dir", help="download the PDFs of the day into this folder, with their text")
    ap.add_argument("--repo", default=ROOT, help="the clone to read (default: this one)")
    ap.add_argument("--remote", default="origin")
    ap.add_argument("--branch", default="captures")
    ap.add_argument("--ref", help="git ref to read (default: <remote>/<branch>)")
    ap.add_argument("--no-fetch", action="store_true", help="read the branch as it is in the clone")
    ap.add_argument("--seen-by", default="10:00", metavar="HH:MM",
                    help="for the days before the day of the check, leave out what was already there at this "
                         "time of that day, because that morning's check listed it (default 10:00)")
    ap.add_argument("--now", help="pretend it is this Pacific time, YYYY-MM-DDTHH:MM (for tests and for looking back)")
    args = ap.parse_args(argv)
    args.ref = args.ref or "%s/%s" % (args.remote, args.branch)
    try:
        return run(args)
    except CheckError as exc:
        print("The check could not run: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
