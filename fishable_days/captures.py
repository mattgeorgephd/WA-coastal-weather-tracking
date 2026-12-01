"""Capture records: one record per daily capture PDF.

A capture is one PDF screenshot of a public web page (forecast, bar report,
buoy, ...). This module turns PDF files into plain dict records::

    {"name": "20251210_090025 AM_NOAA_Forecast.pdf",   file name
     "folder": "2025-26 - archive",                    where it was found
     "stem": "NOAA_Forecast", "source": "forecast",   which page it is
     "captured_at": "2025-12-10T09:00:25-08:00",       America/Los_Angeles
     "date": "2025-12-10", "time": "09:00:25",
     "pdf_created": "2025-12-10T09:00:52-08:00",       from the PDF itself
     "parsed": {...},                                  parsers.py result
     "problems": ["..."]}                              what could not be read

The capture time comes from the file name. The PDF creation date is used as
the hint that settles ambiguous names (``2026121`` is Jan 21 and Dec 1) and as
the fallback when a name carries no time.

Text is extracted with ``pdftotext`` (poppler-utils) twice, default mode first
and ``-layout`` second, and the two parser results are merged; see
``parsers.merge_parsed`` for why both are needed.

``write_csv`` / ``read_csv`` keep the records in ``captures.csv``. Besides the
readable columns the file has a ``parsed_json`` column holding a trimmed copy
of the parsed dict, so the table can be rebuilt later without the PDFs.
"""

import csv
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import parsers

__all__ = [
    "PACIFIC", "SOURCE_OF_STEM", "PARSER", "PdfToolMissing", "require_pdftotext",
    "pdf_text", "pdf_created", "parse_capture_text", "make_record", "load_pdf",
    "find_pdfs", "load_captures", "slim_parsed", "summary_fields", "SUMMARY_FIELDS",
    "CSV_FIELDS", "write_csv", "read_csv",
]

PACIFIC = ZoneInfo("America/Los_Angeles")

# file-name stem -> source key used everywhere else ("cwf" has no parser: the
# coastal waters forecast text product is captured for reference only)
SOURCE_OF_STEM = {
    "NOAA_Forecast": "forecast", "Quillayute_River_Bar_Report": "bar", "Cape_Elizabeth_Buoy": "buoy",
    "DI_Station": "di", "Bogachiel_River": "river",
    "Coastal_Bar_Reports": "allbars", "NOAA_coastal_waters_forecast": "cwf", "NOAA_coastal_waters_forcast": "cwf",
}
PARSER = {"forecast": parsers.parse_marine_forecast, "bar": parsers.parse_bar_report,
          "allbars": parsers.parse_all_bars, "buoy": parsers.parse_ndbc_station,
          "di": parsers.parse_ndbc_station, "river": parsers.parse_river_gauge}

INSTALL_HINT = ("pdftotext was not found on PATH. It is part of poppler-utils: "
                "'sudo apt-get install poppler-utils' on Debian or Ubuntu, 'brew install poppler' on macOS.")


class PdfToolMissing(RuntimeError):
    """``pdftotext`` is not installed."""


def require_pdftotext():
    """Raise ``PdfToolMissing`` with install advice when ``pdftotext`` is not on PATH."""
    if shutil.which("pdftotext") is None:
        raise PdfToolMissing(INSTALL_HINT)


# ------------------------------------------------------------------ PDF -> text

def pdf_text(pdf, mode="plain", cache_file=None):
    """Text of a PDF: ``mode`` "plain" (pdftotext default) or "layout" (``-layout``).

    With ``cache_file`` the text is written there once and read back later.
    A PDF that pdftotext cannot read gives an empty string.
    """
    if cache_file and os.path.exists(cache_file):
        with open(cache_file, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    require_pdftotext()
    cmd = ["pdftotext"] + (["-layout"] if mode == "layout" else []) + [os.fspath(pdf), "-"]
    try:
        res = subprocess.run(cmd, check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError as exc:  # removed between the check and the call
        raise PdfToolMissing(INSTALL_HINT) from exc
    text = res.stdout.decode("utf-8", errors="replace")
    if cache_file:
        os.makedirs(os.path.dirname(cache_file) or ".", exist_ok=True)
        with open(cache_file, "w", encoding="utf-8") as fh:
            fh.write(text)
    return text


_RAW_DATE = re.compile(r"CreationDate:\s+D:(\d{4})(\d{2})(\d{2})(\d{2})?(\d{2})?(\d{2})?\s*(Z|[+-]\d{2}'?\d{2}'?)?")
_PLAIN_DATE = re.compile(r"CreationDate:\s+\w{3} (\w{3})\s+(\d{1,2}) (\d\d:\d\d:\d\d) (\d{4})")


def _parse_pdfinfo_date(raw_output, plain_output=""):
    """Creation instant (aware, UTC) from ``pdfinfo -rawdates`` output; None if absent."""
    m = _RAW_DATE.search(raw_output or "")
    if m:
        y, mo, d, hh, mi, ss, tz = m.groups()
        try:
            dt = datetime(int(y), int(mo), int(d), int(hh or 0), int(mi or 0), int(ss or 0))
        except ValueError:
            return None
        if tz and tz != "Z":
            digits = re.sub(r"\D", "", tz)
            minutes = int(digits[:2]) * 60 + int(digits[2:4] or 0)
            offset = timedelta(minutes=minutes if tz[0] == "+" else -minutes)
            return (dt - offset).replace(tzinfo=timezone.utc)
        return dt.replace(tzinfo=timezone.utc)
    m = _PLAIN_DATE.search(plain_output or "")
    if m:  # older pdfinfo without -rawdates: the date is printed in the machine's time zone
        try:
            dt = datetime.strptime("%s %s %s %s" % (m.group(1), m.group(2), m.group(4), m.group(3)), "%b %d %Y %H:%M:%S")
        except ValueError:
            return None
        return dt.astimezone().astimezone(timezone.utc)
    return None


def pdf_created(pdf):
    """Creation instant of a PDF (aware datetime, UTC), or None when unknown."""
    if shutil.which("pdfinfo") is None:
        return None
    try:
        raw = subprocess.run(["pdfinfo", "-rawdates", os.fspath(pdf)], capture_output=True, text=True,
                             check=False, errors="replace")
        plain = ""
        if raw.returncode != 0 or "CreationDate" not in raw.stdout:
            plain = subprocess.run(["pdfinfo", os.fspath(pdf)], capture_output=True, text=True,
                                   check=False, errors="replace").stdout
    except OSError:
        return None
    return _parse_pdfinfo_date(raw.stdout, plain)


# --------------------------------------------------------------- text -> record

def parse_capture_text(source, plain_text, layout_text):
    """Run the parser for ``source`` over both text modes and merge the results.

    Returns ``(merged, problems_of_plain_reading)``; ``(None, [])`` for a
    source that has no parser.
    """
    parser = PARSER.get(source)
    if parser is None:
        return None, []
    first = parser(plain_text or "")
    second = parser(layout_text or "")
    return parsers.merge_parsed(first, second), list(first.get("problems") or [])


def _as_local(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(PACIFIC)


def make_record(name, plain_text="", layout_text="", created=None, hint=None, folder="", extra=None):
    """Build the capture record for one file from its name and its two texts.

    ``created`` is the PDF creation instant (aware datetime) when known;
    ``hint`` is any other date that helps settle an ambiguous name, for
    example the upload time. No I/O happens here.
    """
    local = _as_local(created)
    if local is not None:
        hint_date = local.date()
    elif isinstance(hint, datetime):
        hint_date = _as_local(hint).date()
    else:
        hint_date = hint  # a date, or None
    info = parsers.parse_capture_filename(name, hint_date=hint_date)
    stem = info["stem"] or ""
    source = SOURCE_OF_STEM.get(stem)
    rec = {"name": name, "folder": folder, "stem": stem, "source": source,
           "name_style": info["style"], "name_ambiguous": info["ambiguous"],
           "name_date": info["date"], "name_time": info["time"],
           "created_local": local.strftime("%Y-%m-%dT%H:%M:%S") if local else None,
           "pdf_created": local.isoformat() if local else None,
           "date": info["date"] or (local.date().isoformat() if local else None),
           "time": info["time"] or (local.strftime("%H:%M:%S") if local else None),
           "captured_at": None, "parsed": None, "problems": [], "problems_primary_only": []}
    if rec["date"] and rec["time"]:
        try:
            rec["captured_at"] = datetime.fromisoformat(rec["date"] + "T" + rec["time"]).replace(tzinfo=PACIFIC).isoformat()
        except ValueError:
            pass
    if source is None:
        rec["problems"].append("file name not recognised as one of the daily captures")
    elif not rec["date"]:
        rec["problems"].append("capture date could not be read from the file name")
    if source in PARSER:
        if not (plain_text or "").strip() and not (layout_text or "").strip():
            rec["problems"].append("no text could be read from the PDF")
        parsed, first_only = parse_capture_text(source, plain_text, layout_text)
        rec["parsed"] = parsed
        rec["problems_primary_only"] = first_only
        rec["problems"].extend(p for p in (parsed.get("problems") or []) if p not in rec["problems"])
    if extra:
        rec.update(extra)
    return rec


# ---------------------------------------------------------------- PDFs -> records

def load_pdf(pdf, folder="", hint=None, cache_dir=None, cache_key=None, created=None, name=None):
    """Read one capture PDF into a record. Needs ``pdftotext`` on PATH.

    ``cache_dir``/``cache_key`` keep the extracted text between runs (used by
    the validation tool, which reads a thousand PDFs).
    """
    name = name or os.path.basename(os.fspath(pdf))
    if created is None:
        created = pdf_created(pdf)
    source = SOURCE_OF_STEM.get(parsers.parse_capture_filename(name)["stem"] or "")
    plain = layout = ""
    if source in PARSER:
        def cached(mode):
            if not cache_dir:
                return None
            return os.path.join(cache_dir, mode, os.path.splitext(cache_key or name)[0] + ".txt")
        plain = pdf_text(pdf, "plain", cached("plain"))
        layout = pdf_text(pdf, "layout", cached("layout"))
    rec = make_record(name, plain, layout, created=created, hint=hint, folder=folder)
    try:
        rec["size"] = os.path.getsize(pdf)
    except OSError:
        rec["size"] = None
    return rec


def find_pdfs(directories):
    """All ``.pdf`` files under the given directories: ``[(path, folder_label)]``, sorted."""
    if isinstance(directories, (str, os.PathLike)):
        directories = [directories]
    found = []
    for top in directories:
        top = os.fspath(top)
        if not os.path.isdir(top):
            raise FileNotFoundError("PDF folder not found: %s" % top)
        for root, _dirs, files in os.walk(top):
            for fn in sorted(files):
                if fn.lower().endswith(".pdf"):
                    rel = os.path.relpath(root, top)
                    label = os.path.basename(os.path.normpath(top)) if rel == "." else rel
                    found.append((os.path.join(root, fn), label.replace(os.sep, "/")))
    return sorted(found)


def load_captures(directories, cache_dir=None, progress=None):
    """Read every PDF under ``directories`` into capture records."""
    require_pdftotext()
    records = []
    for path, label in find_pdfs(directories):
        records.append(load_pdf(path, folder=label, cache_dir=cache_dir,
                                cache_key=os.path.join(label, os.path.basename(path))))
        if progress:
            progress(len(records), path)
    return records


# ------------------------------------------------------------------- CSV storage

def slim_parsed(parsed):
    """A copy of a parsed dict without its bulky parts.

    Kept: everything the derivation rules read. Dropped: the NDBC table rows
    (their maxima stay), forecast periods after the second, and the text of
    every forecast period except the first.
    """
    if parsed is None:
        return None
    out = {k: v for k, v in parsed.items() if k not in ("rows", "wave_rows")}
    if "rows" in parsed:
        out["rows_count"] = len(parsed.get("rows") or [])
        out["wave_rows_count"] = len(parsed.get("wave_rows") or [])
    if isinstance(parsed.get("periods"), list):
        periods = []
        for i, p in enumerate(parsed["periods"][:2]):
            p = dict(p)
            if i > 0:
                p.pop("text", None)
            periods.append(p)
        out["periods"] = periods
        out["periods_count"] = parsed.get("periods_count", len(parsed["periods"]))
    return out


SUMMARY_FIELDS = [
    "fc_last_update", "fc_headlines", "fc_first_label", "fc_wind", "fc_wind_max_kt", "fc_wind_max_dir",
    "fc_gust_kt", "fc_seas", "fc_seas_max_ft", "fc_wave_detail", "fc_p2_label", "fc_p2_wind_max_kt", "fc_p2_seas_max_ft",
    "bar_obs_datetime", "bar_status", "bar_restrictions", "bar_wind_lo_kt", "bar_wind_hi_kt", "bar_wind_dir",
    "bar_wind_category", "bar_wind_gust_kt", "bar_wind_reconstructed", "bar_mouth_hi_ft",
    "bar_channel_buoy_hi_ft", "bar_series_hi_ft", "bar_occasional_hi_ft", "bar_conditions",
    "st_station", "st_obs_gmt", "st_tz_shown", "st_wdir", "st_wspd_kt", "st_gst_kt", "st_wvht_ft",
    "st_swh_ft", "st_wwh_ft", "st_rows", "st_rows_max_wspd_kt", "st_rows_max_gst_kt",
    "st_wave_rows", "st_wave_rows_max_swh_ft", "st_wave_rows_max_wvht_ft",
    "rv_page_kind", "rv_observed_ft", "rv_observed_time", "rv_latest_value_ft", "rv_chart_flags_ft",
    "rv_forecast_issued", "rv_alerts",
]


def summary_fields(source, p):
    """The readable per-source columns of ``captures.csv`` for one parsed dict."""
    r = {}
    if not p:
        return r
    if source == "forecast":
        ps = p.get("periods") or []
        p1 = ps[0] if ps else {}
        p2 = ps[1] if len(ps) > 1 else {}
        r.update(fc_last_update=p.get("last_update"), fc_headlines="; ".join(p.get("headlines") or []),
                 fc_first_label=p1.get("label"),
                 fc_wind=" > ".join("%s %s-%s" % (e["dir"], e["lo"], e["hi"]) for e in p1.get("wind") or []),
                 fc_wind_max_kt=p1.get("wind_max_kt"), fc_wind_max_dir=p1.get("wind_max_dir"),
                 fc_gust_kt=p1.get("gust_kt"),
                 fc_seas=" > ".join("%s-%s" % (e["lo"], e["hi"]) for e in p1.get("seas") or []),
                 fc_seas_max_ft=p1.get("seas_max_ft"),
                 fc_wave_detail=" + ".join("%s %sft@%ss" % (e["dir"], e["ft"], e["period_s"]) for e in p1.get("wave_detail") or []),
                 fc_p2_label=p2.get("label"), fc_p2_wind_max_kt=p2.get("wind_max_kt"), fc_p2_seas_max_ft=p2.get("seas_max_ft"))
    elif source in ("bar", "allbars"):
        wd = p.get("wind") or {}
        r.update(bar_obs_datetime=p.get("obs_datetime"), bar_status=p.get("status"), bar_restrictions=p.get("restrictions"),
                 bar_wind_lo_kt=wd.get("lo_kt"), bar_wind_hi_kt=wd.get("hi_kt"), bar_wind_dir=wd.get("dir"),
                 bar_wind_category=wd.get("category"), bar_wind_gust_kt=wd.get("gust_kt"),
                 bar_wind_reconstructed=wd.get("reconstructed") or "", bar_mouth_hi_ft=p.get("mouth_hi_ft"),
                 bar_channel_buoy_hi_ft=p.get("channel_buoy_hi_ft"), bar_series_hi_ft=p.get("channel_buoy_series_hi_ft"),
                 bar_occasional_hi_ft=p.get("channel_buoy_occasional_hi_ft"), bar_conditions=p.get("conditions"))
    elif source in ("buoy", "di"):
        rows = p["rows_count"] if "rows_count" in p else len(p.get("rows") or [])
        wave_rows = p["wave_rows_count"] if "wave_rows_count" in p else len(p.get("wave_rows") or [])
        r.update(st_station=p.get("station"), st_obs_gmt=p.get("obs_gmt"), st_tz_shown=p.get("tz_shown"),
                 st_wdir=p.get("wdir"), st_wspd_kt=p.get("wspd_kt"), st_gst_kt=p.get("gst_kt"),
                 st_wvht_ft=p.get("wave_wvht_ft") if p.get("wave_wvht_ft") is not None else p.get("wvht_ft"),
                 st_swh_ft=p.get("swh_ft"), st_wwh_ft=p.get("wwh_ft"), st_rows=rows,
                 st_rows_max_wspd_kt=p.get("rows_max_wspd_kt"), st_rows_max_gst_kt=p.get("rows_max_gst_kt"),
                 st_wave_rows=wave_rows, st_wave_rows_max_swh_ft=p.get("wave_rows_max_swh_ft"),
                 st_wave_rows_max_wvht_ft=p.get("wave_rows_max_wvht_ft"))
    elif source == "river":
        r.update(rv_page_kind=p.get("page_kind"), rv_observed_ft=p.get("observed_ft"), rv_observed_time=p.get("observed_time"),
                 rv_latest_value_ft=p.get("latest_value_ft"),
                 rv_chart_flags_ft=" ".join(str(x) for x in p.get("chart_flags_ft") or []),
                 rv_forecast_issued=p.get("forecast_issued"), rv_alerts="; ".join(p.get("alerts") or []))
    return r


CSV_FIELDS = (["date", "time", "source", "name", "folder", "captured_at", "pdf_created", "size", "modified", "problems"]
              + SUMMARY_FIELDS + ["parsed_json"])


def sort_key(rec):
    return (rec.get("date") or "", rec.get("time") or "", rec.get("name") or "")


def write_csv(path, records):
    """Write capture records to ``captures.csv`` (sorted, so reruns give the same file)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n")
        w.writeheader()
        for rec in sorted(records, key=sort_key):
            slim = slim_parsed(rec.get("parsed"))
            row = {"date": rec.get("date"), "time": rec.get("time"), "source": rec.get("source") or "",
                   "name": rec.get("name"), "folder": rec.get("folder") or "",
                   "captured_at": rec.get("captured_at"), "pdf_created": rec.get("pdf_created"),
                   "size": rec.get("size"), "modified": rec.get("modified"),
                   "problems": "; ".join(rec.get("problems") or []),
                   "parsed_json": json.dumps(slim, sort_keys=True, separators=(",", ":")) if slim is not None else ""}
            row.update(summary_fields(rec.get("source"), slim))
            w.writerow({k: ("" if v is None else v) for k, v in row.items()})
    os.replace(tmp, path)


def read_csv(path):
    """Read ``captures.csv`` back into records (``parsed`` is the trimmed dict)."""
    records = []
    if not os.path.exists(path):
        return records
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            parsed = json.loads(row["parsed_json"]) if row.get("parsed_json") else None
            stem = parsers.parse_capture_filename(row["name"])["stem"] or ""
            size = row.get("size")
            records.append({
                "name": row["name"], "folder": row.get("folder") or "", "stem": stem,
                "source": row.get("source") or None, "date": row.get("date") or None, "time": row.get("time") or None,
                "captured_at": row.get("captured_at") or None, "pdf_created": row.get("pdf_created") or None,
                "created_local": (row.get("pdf_created") or "")[:19] or None,
                "size": int(size) if size and size.isdigit() else None, "modified": row.get("modified") or None,
                "problems": [p for p in (row.get("problems") or "").split("; ") if p], "parsed": parsed})
    return records
