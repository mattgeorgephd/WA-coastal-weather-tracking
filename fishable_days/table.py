"""Build the per-date table rows from a season's capture records.

``build_table(records)`` groups the captures by date, assembles each ``day``
the way ``derive.derive_day`` expects it, derives the column values and adds
what a reviewer needs to check them::

    {"date": "2025-12-10",
     "values": {"D": 15, "E": "SW", ... "T": "YES"},      pipeline columns only
     "N_comment": "Recreational:30 / ...",                 text for the cell note
     "provenance": {"D": {"source": "forecast", "files": [...],
                          "captured": ["09:00:25"], "observed": ["205 AM PST ..."]}, ...},
     "sources": {"forecast": [{"file": ..., "time": ..., "observed": ..., "used": True, ...}], ...},
     "flags": ["missing capture: buoy", ...]}

Which capture is used
---------------------
The captures are scheduled for about 9 am Pacific (and 11 am for the second
bar report). Captures inside that window are used, in time order. A capture
made at another hour is used only when the scheduled one is missing, and the
day is then flagged.

Flags (each starts with its kind, see docs/TECHNICIAN_CHECK.md)
    missing capture      an expected page was not captured that day
    parse problem        something on a page could not be read, or was inferred
    page still loading   the river page was captured before its data appeared
    unexpected hour      a capture from outside the usual window was used, or
                         the file name and the PDF disagree about the time
    old observation      the page showed an observation older than usual
    fallback             bar values came from the 11 am report or the all-bars page
    bar closed           the bar report shows a closure
"""

import collections
import csv
import os
import re
from datetime import date, datetime, timedelta

from . import derive
from .captures import PACIFIC, page_time

__all__ = ["COLUMNS", "EXPECTED_SOURCES", "SOURCE_LABEL", "season_of", "season_bounds", "in_season",
           "build_days", "build_table", "write_csv", "CSV_FIELDS", "values_agree", "show_value"]

# the columns the pipeline fills, in sheet order (H, L and M are never written)
COLUMNS = ("D", "E", "F", "G", "I", "J", "K", "N", "O", "P", "Q", "R", "S", "T")

EXPECTED_SOURCES = ("forecast", "bar", "buoy", "di", "river")
SOURCE_ORDER = ("forecast", "bar", "allbars", "buoy", "di", "river")
SOURCE_LABEL = {"forecast": "forecast", "bar": "bar report", "allbars": "all-bars page",
                "buoy": "buoy", "di": "DI station", "river": "river"}
SOURCE_OF_COLUMN = {"D": "forecast", "E": "forecast", "F": "forecast", "G": "forecast",
                    "I": "bar", "J": "bar", "K": "bar", "N": "bar",
                    "O": "buoy", "P": "buoy", "Q": "buoy", "R": "di", "S": "di", "T": "river"}

# usual capture window per source, in hours of the day, Pacific time
WINDOW = {"forecast": (8.5, 10.5), "bar": (8.5, 12.5), "allbars": (8.5, 10.5),
          "buoy": (8.5, 10.5), "di": (8.5, 10.5), "river": (8.5, 10.5)}
EXPECTED_BAR_REPORTS = 2          # 9 am and 11 am
NAME_VS_PDF_MINUTES = 20          # file-name time and PDF creation time may differ by this much
MAX_AGE_HOURS = {"forecast": 14, "buoy": 3, "di": 3, "river": 6}   # bar: must be from the same day


# ----------------------------------------------------------------------- seasons

def season_of(d):
    """'2025-12-10' -> '2025-26' (a season runs July to June)."""
    y, m = int(d[:4]), int(d[5:7])
    start = y if m >= 7 else y - 1
    return "%d-%02d" % (start, (start + 1) % 100)


def season_bounds(season):
    """'2025-26' -> (date(2025, 7, 1), date(2026, 6, 30))."""
    m = re.fullmatch(r"\s*(\d{4})\s*[-/]\s*(\d{2}|\d{4})\s*", season or "")
    if not m:
        raise ValueError("season must look like 2025-26, got %r" % (season,))
    start = int(m.group(1))
    end = int(m.group(2))
    if end % 100 != (start + 1) % 100:
        raise ValueError("season %r does not span two consecutive years" % (season,))
    return date(start, 7, 1), date(start + 1, 6, 30)


def in_season(d, season):
    if not d or not season:
        return bool(d)
    lo, hi = season_bounds(season)
    return lo.isoformat() <= d <= hi.isoformat()


# -------------------------------------------------------------------------- days

def build_days(records):
    """Group capture records into ``{date: {source: [items in capture order]}}``.

    Each item is the parsed dict plus the capture's file name and times, which
    is the shape ``derive.derive_day`` takes for one date.
    """
    days = collections.defaultdict(lambda: collections.defaultdict(list))
    for c in sorted(records, key=lambda c: (c.get("date") or "", c.get("time") or "", c.get("name") or "")):
        if c.get("parsed") is not None and c.get("date"):
            item = dict(c["parsed"], capture_time=c.get("time"), capture_name=c.get("name"),
                        capture_at=c.get("captured_at"), capture_created=c.get("pdf_created") or c.get("created_local"),
                        capture_problems=list(c.get("problems") or []))
            days[c["date"]][c["source"]].append(item)
    return days


def _hours(hms):
    try:
        h, m, s = (int(x) for x in hms.split(":"))
    except (AttributeError, ValueError):
        return None
    return h + m / 60.0 + s / 3600.0


def _in_window(source, item):
    t = _hours(item.get("capture_time"))
    if t is None:
        return True  # no time known: nothing to object to
    lo, hi = WINDOW[source]
    return lo <= t < hi


def _select(day):
    """The captures to use for a day: those in the usual window, else all of them."""
    used, off_hours = {}, {}
    for source, items in day.items():
        if source not in WINDOW:
            continue
        inside = [it for it in items if _in_window(source, it)]
        used[source] = inside or list(items)
        off_hours[source] = not inside and bool(items)
    return used, off_hours


# ------------------------------------------------------------------ small helpers

def _captured_instant(item):
    try:
        return datetime.fromisoformat(item["capture_at"])
    except (KeyError, TypeError, ValueError):
        return None


def _hhmm(item):
    return (item.get("capture_time") or "")[:5] or "time unknown"


def _bar_scope(rule_name):
    """Which of the day's bar reports a bar-column rule reads: 'record', 'first', 'last' or 'all'."""
    if "report_of_record" in rule_name:
        return "record"
    if "last_report" in rule_name:
        return "last"
    if "max" in rule_name or rule_name == "restricted_if_any":
        return "all"
    return "first"


# --------------------------------------------------------------------------- rows

def _empty_row(d):
    return {"date": d, "values": {c: None for c in COLUMNS}, "N_comment": None,
            "provenance": {}, "sources": {}, "flags": []}


def build_row(d, day_all, rules=None):
    """One table row for date ``d`` from that date's captures (``build_days`` shape)."""
    row = _empty_row(d)
    flags = row["flags"]
    day, off_hours = _select(day_all)
    rule_names = dict(derive.DEFAULT_RULES, **(rules or {}))

    derived = derive.derive_day(day, rules)
    row["values"] = {c: derived.get(c) for c in COLUMNS}
    row["N_comment"] = derived.get("N_comment")

    # which captures stand behind each column
    bar_reports = derive._bar_reports(day)
    bar_from_allbars = bool(bar_reports) and not [b for b in (day.get("bar") or []) if b.get("conditions")]
    record, record_source = derive._bar_record(day)
    record_mode = any(_bar_scope(rule_names[c]) == "record" for c in COLUMNS if SOURCE_OF_COLUMN[c] == "bar")
    feeding = {}
    for col in COLUMNS:
        source = SOURCE_OF_COLUMN[col]
        if source == "bar":
            scope = _bar_scope(rule_names[col])
            if scope == "record":
                items = [record] if record is not None else []
                source = record_source or "bar"
            else:
                items = bar_reports[:1] if scope == "first" else bar_reports[-1:] if scope == "last" else bar_reports
                source = "allbars" if bar_from_allbars else "bar"
        else:
            items = (day.get(source) or [])[:1]
        feeding[col] = (source, items)
        row["provenance"][col] = {
            "source": source, "files": [it.get("capture_name") for it in items],
            "captured": [it.get("capture_time") for it in items],
            "observed": [page_time(source, it)[0] for it in items]}

    used_ids = {id(it) for _src, items in feeding.values() for it in items}
    for source in SOURCE_ORDER:
        entries = []
        for it in day_all.get(source) or []:
            text, _when = page_time(source, it)
            entries.append({"file": it.get("capture_name"), "time": it.get("capture_time"),
                            "captured_at": it.get("capture_at"), "pdf_created": it.get("capture_created"),
                            "observed": text, "used": id(it) in used_ids,
                            "problems": list(it.get("capture_problems") or it.get("problems") or [])})
        if entries:
            row["sources"][source] = entries

    # ---- flags
    for source in EXPECTED_SOURCES:
        if not day_all.get(source):
            flags.append("missing capture: no %s capture" % SOURCE_LABEL[source])
    bars = day.get("bar") or []
    count_flag = "missing capture: %d of %d bar report captures found (%s)" % (
        len(bars), EXPECTED_BAR_REPORTS, ", ".join(_hhmm(b) for b in bars))
    too_few = bool(bars) and len(bars) < EXPECTED_BAR_REPORTS and not off_hours.get("bar")
    explain = set()  # bar captures that were passed over, so the reader sees why
    if not record_mode:
        if too_few:
            flags.append(count_flag)
        if bar_from_allbars:
            flags.append("fallback: bar values read from the all-bars page, the bar report page had no observation")
    else:
        # The 9 am report is the report of record and the 11 am capture is its
        # backup, so a missing backup matters only when it was needed.
        earlier = [b for b in bars if record is None or (b.get("capture_time") or "") < (record.get("capture_time") or "")]
        explain = {id(b) for b in (bars if record is None else earlier)}
        if record is not None and record_source == "allbars":
            flags.append("fallback: bar values read from the all-bars page, the bar report page had no observation")
        elif record is not None and earlier:
            flags.append("fallback: the %s bar report was not posted on time, bar values read from the %s report" % (
                _hhmm(earlier[0]), _hhmm(record)))
        if record is None:
            stale = [b for b in bars + list(day.get("allbars") or []) if b.get("conditions")]
            if stale:
                flags.append("old observation: no bar report from this day in the captures, "
                             "columns I, J, K and N are left empty")
            if too_few:
                flags.append(count_flag)

    checked = []  # the captures whose content matters for this row, in a stable order
    for source in SOURCE_ORDER:
        for it in day.get(source) or []:
            if id(it) in used_ids or (source == "bar" and (not record_mode or id(it) in explain)):
                checked.append((source, it))
    for source, it in checked:
        label = "%s %s" % (SOURCE_LABEL[source], _hhmm(it))
        if source == "river" and it.get("page_kind") == "nwps_loading":
            flags.append("page still loading: %s capture has no data on it, column T is left empty" % label)
        elif source in ("bar", "allbars") and not it.get("conditions"):
            flags.append("parse problem: %s: the page had no observation on it" % label)
        else:
            for p in it.get("capture_problems") or it.get("problems") or []:
                flags.append("parse problem: %s: %s" % (label, p))
        if off_hours.get(source):
            flags.append("unexpected hour: %s was captured at %s, outside the usual window, and was used because "
                         "no capture from the usual time was found" % (SOURCE_LABEL[source], _hhmm(it)))
        captured = _captured_instant(it)
        created = None
        try:
            created = datetime.fromisoformat(it["capture_created"]) if it.get("capture_created") else None
            if created is not None and created.tzinfo is None:
                created = created.replace(tzinfo=PACIFIC)
        except ValueError:
            created = None
        if captured and created and abs((created - captured).total_seconds()) > NAME_VS_PDF_MINUTES * 60:
            flags.append("unexpected hour: %s file name says %s but the PDF was made at %s" % (
                SOURCE_LABEL[source], captured.strftime("%H:%M"), created.astimezone(PACIFIC).strftime("%H:%M on %Y-%m-%d")))
        text, when = page_time(source, it)
        reference = captured or created
        if when and reference:
            if source in ("bar", "allbars"):
                if when.date() != reference.astimezone(PACIFIC).date():
                    flags.append("old observation: %s shows an observation from %s" % (label, text))
            elif reference - when > timedelta(hours=MAX_AGE_HOURS[source]):
                flags.append("old observation: %s shows %s" % (label, text))
    if row["values"].get("N") == "CLOSED":
        flags.append("bar closed: the bar report shows a closure, check column N by hand")
    row["flags"] = list(dict.fromkeys(flags))  # drop repeats, keep order
    return row


def build_table(records, season=None, rules=None, fill_gaps=True):
    """Table rows for every date that has captures, oldest first.

    ``season`` ('2025-26') keeps only that season's dates. With ``fill_gaps``
    a date between the first and last capture that has no capture at all still
    gets a row (empty values, flagged), so a gap is visible.
    """
    days = build_days(records)
    dates = sorted(d for d in days if in_season(d, season))
    rows = [build_row(d, days[d], rules) for d in dates]
    if fill_gaps and dates:
        have = set(dates)
        cur, last = date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])
        while cur < last:
            cur += timedelta(days=1)
            if cur.isoformat() not in have:
                gap = _empty_row(cur.isoformat())
                gap["flags"].append("missing capture: no captures at all for this date")
                rows.append(gap)
        rows.sort(key=lambda r: r["date"])
    return rows


# ---------------------------------------------------------------------------- CSV

_PROV_SOURCES = ("forecast", "bar", "buoy", "di", "river")
CSV_FIELDS = (["date"] + list(COLUMNS[:8]) + ["N_note"] + list(COLUMNS[8:])
              + [f for s in _PROV_SOURCES for f in ("%s_file" % s, "%s_captured" % s, "%s_observed" % s)]
              + ["bar_page", "flags"])


def source_summary(row, source):
    """(files, capture times, observation times) of the captures used for one source."""
    key = source
    if source == "bar" and not [e for e in row["sources"].get("bar", []) if e["used"]]:
        key = "allbars" if [e for e in row["sources"].get("allbars", []) if e["used"]] else "bar"
    used = [e for e in row["sources"].get(key, []) if e["used"]]
    return ([e["file"] or "" for e in used], [e["time"] or "" for e in used],
            [e["observed"] or "" for e in used], key)


def write_csv(path, rows):
    """Write ``table_auto.csv``: the automatic values and where they came from."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        for row in rows:
            out = {"date": row["date"], "N_note": row.get("N_comment") or "", "flags": "; ".join(row["flags"])}
            for col in COLUMNS:
                out[col] = show_value(row["values"].get(col), blank="")
            for source in _PROV_SOURCES:
                files, times, observed, key = source_summary(row, source)
                out["%s_file" % source] = " | ".join(files)
                out["%s_captured" % source] = " | ".join(times)
                out["%s_observed" % source] = " | ".join(observed)
                if source == "bar":
                    out["bar_page"] = ("all-bars page" if key == "allbars" else "bar report page") if files else ""
            w.writerow(out)
    os.replace(tmp, path)


# ---------------------------------------------------------------- comparing values

def values_agree(hand, got):
    """True when a hand-entered value and an automatic value say the same thing."""
    if hand in (None, "") and got in (None, ""):
        return True
    if hand in (None, "") or got in (None, ""):
        return False
    if isinstance(hand, (int, float)) and isinstance(got, (int, float)):
        return abs(float(hand) - float(got)) < 0.051
    return str(hand).strip().upper() == str(got).strip().upper()


def show_value(v, blank="-"):
    if v is None or v == "":
        return blank
    if isinstance(v, float):
        return ("%.1f" % v).rstrip("0").rstrip(".")
    return str(v)
