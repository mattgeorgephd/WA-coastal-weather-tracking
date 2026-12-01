"""Take in new captures and rebuild what is derived from them.

A capture arrives as a small pointer file in ``inbox/``, written by the
workflow that made the screenshot::

    inbox/2026-12-01_090014_NOAA_Forecast.json
    {"name": "2026-12-01_090014_NOAA_Forecast.pdf", "pdf_url": "https://storage.googleapis.com/...", ...}

``ingest_inbox`` handles every pointer that is waiting: it checks the name and
the link, downloads the PDF, parses it, stores the capture record as
``data/<season>/captures/<name>.json`` and deletes the pointer. A pointer that
fails is moved to ``inbox/failed/`` with an ``error`` field and does not stop
the others. When all pointers are done, the season's ``captures.csv``,
``table_auto.csv`` and AUTO workbook are rebuilt once from the stored records.

The PDF itself is never stored. Only links on the hosts in ``ALLOWED_HOSTS``
and ``ALLOWED_HOST_SUFFIXES`` are followed, over https, up to ``MAX_BYTES``,
and the download must be a PDF.
"""

import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from . import captures, layout, parsers, table

__all__ = ["IngestError", "ALLOWED_HOSTS", "ALLOWED_HOST_SUFFIXES", "MAX_BYTES", "check_url", "check_name",
           "check_pdf", "download", "ingest_pdf", "rebuild", "ingest_inbox"]

ALLOWED_HOSTS = ("storage.googleapis.com",)
ALLOWED_HOST_SUFFIXES = (".dl.dropboxusercontent.com",)
MAX_BYTES = 10 * 1024 * 1024
FAILED_DIR = "failed"
USER_AGENT = "capture-ingest/1"


class IngestError(Exception):
    """One capture could not be taken in; the message says why."""


# ------------------------------------------------------------------- validation

def check_url(url):
    """Return the host of ``url`` if the link may be followed, else raise ``IngestError``."""
    if not isinstance(url, str) or not url.strip():
        raise IngestError("no link to the PDF")
    try:
        parts = urllib.parse.urlsplit(url.strip())
        port = parts.port
    except ValueError:
        raise IngestError("the link to the PDF is not a valid URL") from None
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme.lower() != "https":
        raise IngestError("the link to the PDF must be https")
    if parts.username or parts.password or port not in (None, 443):
        raise IngestError("the link to the PDF must not carry a user name or a port")
    if host in ALLOWED_HOSTS or any(host.endswith(s) and len(host) > len(s) for s in ALLOWED_HOST_SUFFIXES):
        return host
    raise IngestError("host %r is not on the list of allowed download hosts" % host[:80])


def check_name(name):
    """Return ``name`` if it is the file name of one of the daily captures."""
    try:
        name = captures.safe_capture_name(name if isinstance(name, str) else "")
    except ValueError as exc:
        raise IngestError(str(exc)) from None
    info = parsers.parse_capture_filename(name)
    if info["style"] is None or (info["stem"] or "") not in captures.SOURCE_OF_STEM:
        raise IngestError("file name %r does not match the pattern of the daily captures" % name)
    return name


def check_pdf(data):
    if len(data) > MAX_BYTES:
        raise IngestError("the file is larger than %d MB" % (MAX_BYTES // (1024 * 1024)))
    if not data.startswith(b"%PDF"):
        raise IngestError("the downloaded file is not a PDF")
    return data


# --------------------------------------------------------------------- download

class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another allowed https host."""

    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, timeout):
    opener = urllib.request.build_opener(_CheckedRedirects)
    return opener.open(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout)


def download(url, timeout=60, attempts=3, opener=_open, sleep=time.sleep):
    """Download one PDF and return its bytes.

    The link is checked first and after any redirect. Reading stops as soon as
    the size limit is passed. A network error or a 5xx answer is tried again
    (``attempts`` times in all). Error messages name the host, never the link.
    """
    host = check_url(url)
    last = "download failed"
    for attempt in range(1, attempts + 1):
        try:
            with opener(url, timeout) as resp:
                final = getattr(resp, "geturl", lambda: url)() or url
                check_url(final)
                length = resp.headers.get("Content-Length") if getattr(resp, "headers", None) is not None else None
                if length and length.isdigit() and int(length) > MAX_BYTES:
                    raise IngestError("the file on %s is larger than %d MB" % (host, MAX_BYTES // (1024 * 1024)))
                chunks, size = [], 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise IngestError("the file on %s is larger than %d MB" % (host, MAX_BYTES // (1024 * 1024)))
                    chunks.append(chunk)
            return check_pdf(b"".join(chunks))
        except IngestError:
            raise
        except urllib.error.HTTPError as exc:
            last = "download from %s failed: HTTP %s" % (host, exc.code)
            if exc.code < 500 and exc.code != 429:
                break
        except (urllib.error.URLError, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", exc)
            last = "download from %s failed: %s" % (host, type(reason).__name__ if not isinstance(reason, str) else reason)
        if attempt < attempts:
            sleep(2 * attempt)
    raise IngestError(last)


# ------------------------------------------------------------- one capture, in

def season_dir(root, season, *more):
    return os.path.join(root, season, *more)


def ingest_pdf(name, data, data_dir, season=None):
    """Parse one capture PDF (``data`` holds its bytes) and store its record.

    Returns ``(record, season)``. The season comes from the capture date (July
    to June) unless given; a given season the date does not fall in is an
    error. Storing the same PDF again rewrites the same file.
    """
    name = check_name(name)
    check_pdf(data)
    captures.require_pdftotext()
    fd, tmp = tempfile.mkstemp(suffix=".pdf", prefix="capture-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        rec = captures.load_pdf(tmp, name=name)
    finally:
        os.remove(tmp)
    if not rec.get("date"):
        raise IngestError("the capture date could not be read from the file name or from the PDF")
    found = table.season_of(rec["date"])
    if season and table.season_bounds(season) != table.season_bounds(found):
        raise IngestError("capture date %s is not in season %s" % (rec["date"], season))
    captures.save_record(season_dir(data_dir, found, "captures"), rec)
    return rec, found


def rebuild(season, data_dir, output_dir):
    """Rebuild a season's CSV files and AUTO workbook from its stored capture records."""
    table.season_bounds(season)  # raises on a malformed season
    records = captures.load_records(season_dir(data_dir, season, "captures"))
    rows = table.build_table(records, season)
    captures.write_csv(season_dir(data_dir, season, "captures.csv"), records)
    table.write_csv(season_dir(data_dir, season, "table_auto.csv"), rows)
    book = os.path.join(output_dir, season, layout.auto_workbook_name(season))
    layout.write_auto_workbook(book, season, rows)
    return {"season": season, "captures": len(records), "dates": len(rows), "workbook": book,
            "flagged": len([r for r in rows if r["flags"]])}


# ------------------------------------------------------------------- the inbox

def _pointers(inbox):
    if not os.path.isdir(inbox):
        return []
    return sorted(fn for fn in os.listdir(inbox)
                  if fn.endswith(".json") and not fn.startswith("_") and os.path.isfile(os.path.join(inbox, fn)))


def _fail(inbox, fn, text, obj, message):
    """Move a pointer to ``inbox/failed/`` with the reason added."""
    failed = os.path.join(inbox, FAILED_DIR)
    os.makedirs(failed, exist_ok=True)
    if isinstance(obj, dict):
        out = dict(obj, error=message)
    else:
        out = {"error": message, "original_text": (text or "")[:2000]}
    with open(os.path.join(failed, fn), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    os.remove(os.path.join(inbox, fn))


def ingest_inbox(inbox, data_dir, output_dir, season=None, fetch=None, log=print):
    """Take in every pointer waiting in ``inbox``, then rebuild each season touched once.

    ``fetch(url) -> bytes`` does the download (``download`` unless given). Returns
    ``{"ingested": [names], "failed": [(pointer, reason)], "rebuilt": [...]}``.
    Files in ``inbox/failed/`` and files whose name starts with ``_`` are left
    alone.
    """
    fetch = fetch or download
    done, failed, seasons = [], [], []
    waiting = _pointers(inbox)
    if waiting:
        captures.require_pdftotext()
    for fn in waiting:
        path = os.path.join(inbox, fn)
        text, obj = None, None
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            try:
                obj = json.loads(text)
            except ValueError:
                raise IngestError("the pointer file is not valid JSON") from None
            if not isinstance(obj, dict):
                raise IngestError("the pointer file does not hold a JSON object")
            name = check_name(obj.get("name"))
            check_url(obj.get("pdf_url"))
            rec, found = ingest_pdf(name, fetch(obj["pdf_url"]), data_dir, season)
        except captures.PdfToolMissing:
            raise
        except IngestError as exc:
            _fail(inbox, fn, text, obj, str(exc))
            failed.append((fn, str(exc)))
            log("failed   %s: %s" % (fn, exc))
            continue
        except Exception as exc:  # one bad pointer must not block the rest
            message = "unexpected %s while reading this capture" % type(exc).__name__
            _fail(inbox, fn, text, obj, message)
            failed.append((fn, message))
            log("failed   %s: %s" % (fn, message))
            continue
        os.remove(path)
        done.append(rec["name"])
        if found not in seasons:
            seasons.append(found)
        note = "; ".join(rec["problems"])
        log("ingested %s (%s, %s %s)%s" % (rec["name"], rec["source"], rec["date"], rec["time"],
                                          ", problems: " + note if note else ""))
    rebuilt = [rebuild(s, data_dir, output_dir) for s in seasons]
    for r in rebuilt:
        log("rebuilt  %s: %d captures, %d dates, %d flagged -> %s" % (
            r["season"], r["captures"], r["dates"], r["flagged"], r["workbook"]))
    return {"ingested": done, "failed": failed, "rebuilt": rebuilt}
