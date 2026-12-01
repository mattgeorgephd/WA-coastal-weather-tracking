"""Taking in captures: pointer files in inbox/, the download rules, the stored records."""

import io
import json
import urllib.error

import pytest
from conftest import fake_pdf
from openpyxl import load_workbook

from fishable_days import ingest
from fishable_days.__main__ import main

GOOD_HOST = "https://storage.googleapis.com/some-bucket/"
# pointer name -> the fixture whose text stands in for the PDF
MORNING = {
    "2026-12-01_090011_DI_Station": "20251210_090006 AM_DI_Station.pdf",
    "2026-12-01_090012_Cape_Elizabeth_Buoy": "20251210_090012 AM_Cape_Elizabeth_Buoy.pdf",
    "2026-12-01_090013_Quillayute_River_Bar_Report": "20251210_090016 AM_Quillayute_River_Bar_Report.pdf",
    "2026-12-01_090014_NOAA_Forecast": "20251210_090025 AM_NOAA_Forecast.pdf",
    "2026-12-01_090015_Coastal_Bar_Reports": "20251210_090026 AM_Coastal_Bar_Reports.pdf",
    "2026-12-01_090016_Bogachiel_River": "20251210_090031 AM_Bogachiel_River.pdf",
    "2026-12-01_110013_Quillayute_River_Bar_Report": "20251210_110012 AM_Quillayute_River_Bar_Report.pdf",
}


def drop(inbox, stem, url=None, **extra):
    """Write a pointer file the way the capture workflow does."""
    inbox.mkdir(parents=True, exist_ok=True)
    stamp, label = "_".join(stem.split("_")[:2]), "_".join(stem.split("_")[2:])
    body = {"name": stem + ".pdf", "pdf_url": url or GOOD_HOST + stem + ".pdf", "label": label, "stamp": stamp,
            "dropbox_path": "/Fishable_days/%s.pdf" % stem}
    body.update(extra)
    (inbox / (stem + ".json")).write_text(json.dumps(body), encoding="utf-8")


class Fetch:
    """Stands in for the download: serves fake PDFs by pointer name and counts the calls."""

    def __init__(self, content):
        self.content, self.calls = content, []

    def __call__(self, url):
        self.calls.append(url)
        key = url.rsplit("/", 1)[-1][:-4]
        value = self.content[key]
        if isinstance(value, Exception):
            raise value
        return value


def morning_fetch():
    return Fetch({stem: fake_pdf(fixture) for stem, fixture in MORNING.items()})


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_several_pointers_at_once(tmp_path, fake_pdftotext, monkeypatch):
    inbox, data, output = tmp_path / "inbox", tmp_path / "data", tmp_path / "output"
    for stem in MORNING:
        drop(inbox, stem)
    rebuilds = []
    real = ingest.rebuild
    monkeypatch.setattr(ingest, "rebuild", lambda *a: rebuilds.append(a[0]) or real(*a))
    fetch = morning_fetch()
    result = ingest.ingest_inbox(str(inbox), str(data), str(output), fetch=fetch, log=lambda *_: None)

    assert sorted(result["ingested"]) == sorted(s + ".pdf" for s in MORNING) and result["failed"] == []
    assert len(fetch.calls) == 7
    assert list(inbox.iterdir()) == []                          # every pointer was used up
    assert rebuilds == ["2026-27"]                              # one rebuild for the whole batch
    stored = sorted(p.name for p in (data / "2026-27" / "captures").iterdir())
    assert stored == sorted(s + ".json" for s in MORNING)
    rec = json.loads((data / "2026-27" / "captures" / "2026-12-01_090014_NOAA_Forecast.json").read_text())
    assert (rec["source"], rec["date"], rec["time"]) == ("forecast", "2026-12-01", "09:00:14")
    assert rec["captured_at"] == "2026-12-01T09:00:14-08:00"
    assert rec["observed"] == "issued 205 AM PST Wed Dec 10 2025"       # the page's own time is kept as read
    assert rec["size"] == len(fake_pdf(MORNING["2026-12-01_090014_NOAA_Forecast"])) and len(rec["sha256"]) == 64
    assert rec["parsed"]["periods"][0]["wind"][0]["hi"] == 15
    assert "pdf_url" not in rec and "storage.googleapis.com" not in json.dumps(rec)   # the link is not kept
    table_csv = (data / "2026-27" / "table_auto.csv").read_text().splitlines()
    # the pages are those of 10 Dec 2025 filed as captures of 1 Dec 2026, so the bar report on them is
    # not from the capture day and the bar report columns (I, J, K, N and the note) stay empty
    assert len(table_csv) == 2 and table_csv[1].startswith("2026-12-01,15,SW,11,11,,,,,,21.4,SW,7.9,22,,YES,")
    assert (data / "2026-27" / "captures.csv").read_text().count("\n") == 8
    book = output / "2026-27" / "Fishable_Days_La_Push.2026.2027.AUTO.xlsx"
    ws = load_workbook(str(book))["LaPush"]
    assert ws["A1"].value == "FISHABLE DAYS - LA PUSH 2026-27 (AUTO)"
    assert (ws["D15"].value, ws["N15"].value, ws["T15"].value) == (15, None, "YES")
    assert not list(tmp_path.rglob("*.pdf"))                    # no PDF is stored anywhere


def test_failing_pointer_is_moved_aside_and_does_not_block_the_rest(tmp_path, fake_pdftotext):
    inbox, data, output = tmp_path / "inbox", tmp_path / "data", tmp_path / "output"
    drop(inbox, "2026-12-01_090014_NOAA_Forecast")
    drop(inbox, "2026-12-01_090016_Bogachiel_River")
    drop(inbox, "2026-12-01_090012_Cape_Elizabeth_Buoy")                                   # download fails
    drop(inbox, "2026-12-01_090011_DI_Station")                                            # not a PDF
    drop(inbox, "2026-12-01_090013_Quillayute_River_Bar_Report", url="https://example.com/x.pdf")   # host not allowed
    drop(inbox, "2026-12-01_090015_Coastal_Bar_Reports", name="../../etc/passwd.pdf")      # bad name
    drop(inbox, "2026-12-02_090014_NOAA_Forecast")                                         # too large
    (inbox / "2026-12-01_110013_Quillayute_River_Bar_Report.json").write_text("{not json", encoding="utf-8")
    (inbox / "2026-12-03_090014_NOAA_Forecast.json").write_text('["a list"]', encoding="utf-8")
    fetch = morning_fetch()
    fetch.content["2026-12-01_090012_Cape_Elizabeth_Buoy"] = ingest.IngestError("download from storage.googleapis.com failed: HTTP 404")
    fetch.content["2026-12-01_090011_DI_Station"] = b"<html>Not found</html>"
    fetch.content["2026-12-02_090014_NOAA_Forecast"] = b"%PDF-1.4" + b"0" * (ingest.MAX_BYTES + 1)
    result = ingest.ingest_inbox(str(inbox), str(data), str(output), fetch=fetch, log=lambda *_: None)

    assert sorted(result["ingested"]) == ["2026-12-01_090014_NOAA_Forecast.pdf", "2026-12-01_090016_Bogachiel_River.pdf"]
    reasons = dict(result["failed"])
    assert reasons == {
        "2026-12-01_090012_Cape_Elizabeth_Buoy.json": "download from storage.googleapis.com failed: HTTP 404",
        "2026-12-01_090011_DI_Station.json": "the downloaded file is not a PDF",
        "2026-12-01_090013_Quillayute_River_Bar_Report.json": "host 'example.com' is not on the list of allowed download hosts",
        "2026-12-01_090015_Coastal_Bar_Reports.json": "not a plain PDF file name: '../../etc/passwd.pdf'",
        "2026-12-02_090014_NOAA_Forecast.json": "the file is larger than 10 MB",
        "2026-12-01_110013_Quillayute_River_Bar_Report.json": "the pointer file is not valid JSON",
        "2026-12-03_090014_NOAA_Forecast.json": "the pointer file does not hold a JSON object",
    }
    # nothing is left in the inbox itself; each failure sits in inbox/failed with its reason
    assert sorted(p.name for p in inbox.iterdir()) == ["failed"]
    assert sorted(p.name for p in (inbox / "failed").iterdir()) == sorted(reasons)
    moved = json.loads((inbox / "failed" / "2026-12-01_090012_Cape_Elizabeth_Buoy.json").read_text())
    assert moved["error"] == "download from storage.googleapis.com failed: HTTP 404"
    assert moved["name"] == "2026-12-01_090012_Cape_Elizabeth_Buoy.pdf" and moved["stamp"] == "2026-12-01_090012"
    broken = json.loads((inbox / "failed" / "2026-12-01_110013_Quillayute_River_Bar_Report.json").read_text())
    assert broken == {"error": "the pointer file is not valid JSON", "original_text": "{not json"}
    # the link of the pointer with the bad host was never followed
    assert not [u for u in fetch.calls if "example.com" in u]
    # the two good captures made it into the table
    rows = (data / "2026-27" / "table_auto.csv").read_text().splitlines()
    assert rows[1].startswith("2026-12-01,15,SW,11,11,") and rows[1].split(",")[15] == "YES"
    assert not (data / "2026-27" / "captures" / "2026-12-01_090012_Cape_Elizabeth_Buoy.json").exists()
    # a second run leaves the failed pointers alone and has nothing to do
    again = ingest.ingest_inbox(str(inbox), str(data), str(output), fetch=fetch, log=lambda *_: None)
    assert again == {"ingested": [], "failed": [], "rebuilt": []}
    assert len(list((inbox / "failed").iterdir())) == 7


def test_ingesting_the_same_capture_again_changes_nothing(tmp_path, fake_pdftotext):
    inbox, data, output = tmp_path / "inbox", tmp_path / "data", tmp_path / "output"
    for stem in MORNING:
        drop(inbox, stem)
    ingest.ingest_inbox(str(inbox), str(data), str(output), fetch=morning_fetch(), log=lambda *_: None)
    before = tree(tmp_path)
    assert len(before) == 7 + 2 + 1                # seven records, two CSV files, one workbook
    for stem in ("2026-12-01_090014_NOAA_Forecast", "2026-12-01_090013_Quillayute_River_Bar_Report"):
        drop(inbox, stem)
    result = ingest.ingest_inbox(str(inbox), str(data), str(output), fetch=morning_fetch(), log=lambda *_: None)
    assert len(result["ingested"]) == 2
    assert tree(tmp_path) == before                # byte for byte, the workbook included


def test_underscore_files_and_the_failed_folder_are_ignored(tmp_path, fake_pdftotext):
    inbox = tmp_path / "inbox"
    (inbox / "failed").mkdir(parents=True)
    (inbox / "_handoff_test.json").write_text('{"name": "2026-12-01_090014_NOAA_Forecast.pdf", "pdf_url": "%sx.pdf"}' % GOOD_HOST)
    (inbox / "failed" / "2026-11-30_090014_NOAA_Forecast.json").write_text('{"name": "x", "error": "earlier"}')
    (inbox / "README.txt").write_text("not a pointer")
    before = tree(tmp_path)
    fetch = morning_fetch()
    result = ingest.ingest_inbox(str(inbox), str(tmp_path / "data"), str(tmp_path / "output"), fetch=fetch, log=lambda *_: None)
    assert result == {"ingested": [], "failed": [], "rebuilt": []}
    assert fetch.calls == [] and tree(tmp_path) == before
    assert not (tmp_path / "data").exists() and not (tmp_path / "output").exists()


def test_missing_inbox_is_simply_empty(tmp_path):
    assert ingest.ingest_inbox(str(tmp_path / "inbox"), str(tmp_path / "d"), str(tmp_path / "o")) == {
        "ingested": [], "failed": [], "rebuilt": []}


def test_season_comes_from_the_capture_date(tmp_path, fake_pdftotext):
    inbox, data, output = tmp_path / "inbox", tmp_path / "data", tmp_path / "output"
    drop(inbox, "2026-06-30_090014_NOAA_Forecast")       # last day of the 2025-26 season
    drop(inbox, "2026-07-01_090014_NOAA_Forecast")       # first day of 2026-27
    fetch = Fetch({s: fake_pdf("20251210_090025 AM_NOAA_Forecast.pdf")
                   for s in ("2026-06-30_090014_NOAA_Forecast", "2026-07-01_090014_NOAA_Forecast")})
    result = ingest.ingest_inbox(str(inbox), str(data), str(output), fetch=fetch, log=lambda *_: None)
    assert [r["season"] for r in result["rebuilt"]] == ["2025-26", "2026-27"]
    assert (data / "2025-26" / "captures" / "2026-06-30_090014_NOAA_Forecast.json").exists()
    assert (data / "2026-27" / "captures" / "2026-07-01_090014_NOAA_Forecast.json").exists()
    assert (output / "2025-26" / "Fishable_Days_La_Push.2025.2026.AUTO.xlsx").exists()
    assert (output / "2026-27" / "Fishable_Days_La_Push.2026.2027.AUTO.xlsx").exists()


def test_a_given_season_refuses_captures_from_another(tmp_path, fake_pdftotext):
    inbox = tmp_path / "inbox"
    drop(inbox, "2026-12-01_090014_NOAA_Forecast")
    fetch = morning_fetch()
    result = ingest.ingest_inbox(str(inbox), str(tmp_path / "data"), str(tmp_path / "output"), season="2025-26",
                                 fetch=fetch, log=lambda *_: None)
    assert result["failed"] == [("2026-12-01_090014_NOAA_Forecast.json", "capture date 2026-12-01 is not in season 2025-26")]
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize("url", [
    "https://storage.googleapis.com/bucket/pdf123.pdf",
    "https://STORAGE.googleapis.com:443/bucket/pdf123.pdf?X-Goog-Signature=abc",
    "https://uc1234abcd.dl.dropboxusercontent.com/cd/0/get/abc/file",
])
def test_links_that_may_be_followed(url):
    assert ingest.check_url(url)


@pytest.mark.parametrize("url", [
    "http://storage.googleapis.com/bucket/pdf123.pdf",           # not https
    "https://storage.googleapis.com.example.com/x.pdf",          # look-alike host
    "https://example.com/storage.googleapis.com/x.pdf",
    "https://evilstorage.googleapis.com/x.pdf",
    "https://dl.dropboxusercontent.com/s/abc/x.pdf",             # only its subdomains are listed
    "https://xdl.dropboxusercontent.com/x.pdf",
    "https://www.dropbox.com/s/abc/x.pdf",
    "https://user:secret@storage.googleapis.com/x.pdf",
    "https://storage.googleapis.com:8443/x.pdf",
    "https://storage.googleapis.com:notaport/x.pdf",
    "https://127.0.0.1/x.pdf", "https://[::1]/x.pdf", "file:///etc/passwd", "ftp://storage.googleapis.com/x.pdf",
    "storage.googleapis.com/x.pdf", "", None, 42,
])
def test_links_that_are_refused(url):
    with pytest.raises(ingest.IngestError):
        ingest.check_url(url)


def test_names_must_be_daily_capture_names():
    assert ingest.check_name("2026-12-01_090014_NOAA_Forecast.pdf") == "2026-12-01_090014_NOAA_Forecast.pdf"
    assert ingest.check_name("20251210_090016 AM_Quillayute_River_Bar_Report.pdf")
    for bad in ("2026-12-01_090014_Something_Else.pdf", "report.pdf", "../x.pdf", "2026-12-01_090014_NOAA_Forecast.exe", None, 7):
        with pytest.raises(ingest.IngestError):
            ingest.check_name(bad)


class Response(io.BytesIO):
    def __init__(self, data, headers=None, url=None):
        super().__init__(data)
        self.headers, self._url = headers or {}, url

    def geturl(self):
        return self._url


def test_download_reads_a_pdf_through_the_given_opener():
    url = GOOD_HOST + "a.pdf?token=SECRET"
    data = ingest.download(url, opener=lambda u, timeout: Response(b"%PDF-1.4 body", url=u), sleep=lambda s: None)
    assert data == b"%PDF-1.4 body"


def test_download_stops_at_the_size_limit():
    big = b"%PDF" + b"0" * (ingest.MAX_BYTES + 10)
    with pytest.raises(ingest.IngestError) as err:
        ingest.download(GOOD_HOST + "a.pdf", opener=lambda u, t: Response(big), sleep=lambda s: None)
    assert "larger than 10 MB" in str(err.value)
    declared = Response(b"%PDF", headers={"Content-Length": str(ingest.MAX_BYTES + 1)})
    with pytest.raises(ingest.IngestError):
        ingest.download(GOOD_HOST + "a.pdf", opener=lambda u, t: declared, sleep=lambda s: None)


def test_download_refuses_what_is_not_a_pdf():
    with pytest.raises(ingest.IngestError) as err:
        ingest.download(GOOD_HOST + "a.pdf", opener=lambda u, t: Response(b"<html>Sign in</html>"), sleep=lambda s: None)
    assert str(err.value) == "the downloaded file is not a PDF"


def test_download_refuses_a_disallowed_host_before_connecting():
    def opener(url, timeout):
        raise AssertionError("must not connect")
    with pytest.raises(ingest.IngestError):
        ingest.download("https://example.com/a.pdf", opener=opener)


def test_download_refuses_a_redirect_to_another_host():
    handler = ingest._CheckedRedirects()
    with pytest.raises(ingest.IngestError):
        handler.redirect_request(None, None, 302, "Found", {}, "https://example.com/elsewhere.pdf")
    with pytest.raises(ingest.IngestError):
        handler.redirect_request(None, None, 302, "Found", {}, "http://storage.googleapis.com/plain.pdf")
    # and a response that ended up somewhere else is refused as well
    with pytest.raises(ingest.IngestError):
        ingest.download(GOOD_HOST + "a.pdf", opener=lambda u, t: Response(b"%PDF", url="https://example.com/a.pdf"),
                        sleep=lambda s: None)


def test_download_errors_name_the_host_not_the_link():
    url = GOOD_HOST + "a.pdf?X-Goog-Signature=SECRET"

    def not_found(u, timeout):
        raise urllib.error.HTTPError(u, 404, "Not Found", {}, None)
    calls = []
    with pytest.raises(ingest.IngestError) as err:
        ingest.download(url, opener=lambda u, t: calls.append(u) or not_found(u, t), sleep=lambda s: None)
    assert str(err.value) == "download from storage.googleapis.com failed: HTTP 404"
    assert "SECRET" not in str(err.value) and len(calls) == 1           # a 404 is not tried again


def test_download_tries_again_after_a_server_error():
    answers = [urllib.error.HTTPError("u", 503, "busy", {}, None), urllib.error.URLError("timed out"), b"%PDF-1.7 ok"]
    waits = []

    def opener(u, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Response(answer)
    assert ingest.download(GOOD_HOST + "a.pdf", opener=opener, sleep=waits.append) == b"%PDF-1.7 ok"
    assert waits == [2, 4]
    answers[:] = [urllib.error.HTTPError("u", 503, "busy", {}, None)] * 3
    with pytest.raises(ingest.IngestError) as err:
        ingest.download(GOOD_HOST + "a.pdf", opener=opener, sleep=waits.append)
    assert str(err.value) == "download from storage.googleapis.com failed: HTTP 503"


# ------------------------------------------------------------------- command line

def test_command_ingest_inbox(tmp_path, fake_pdftotext, monkeypatch, capsys):
    for stem in MORNING:
        drop(tmp_path / "inbox", stem)
    monkeypatch.setattr(ingest, "download", morning_fetch())
    assert main(["ingest-inbox", "--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "7 capture(s) taken in, 0 failed." in out and "rebuilt  2026-27: 7 captures, 1 dates" in out
    assert "storage.googleapis.com" not in out                         # links are not printed
    assert (tmp_path / "data" / "2026-27" / "table_auto.csv").exists()
    assert (tmp_path / "output" / "2026-27" / "Fishable_Days_La_Push.2026.2027.AUTO.xlsx").exists()
    assert main(["ingest-inbox", "--root", str(tmp_path)]) == 0
    assert "Nothing waiting in" in capsys.readouterr().out


def test_command_ingest_inbox_reports_failures_with_status_3(tmp_path, fake_pdftotext, capsys):
    drop(tmp_path / "inbox", "2026-12-01_090014_NOAA_Forecast", url="https://example.com/x.pdf")
    assert main(["ingest-inbox", "--root", str(tmp_path)]) == 3
    assert "0 capture(s) taken in, 1 failed." in capsys.readouterr().out
    assert (tmp_path / "inbox" / "failed" / "2026-12-01_090014_NOAA_Forecast.json").exists()


def test_paths_are_relative_to_the_current_directory(tmp_path, fake_pdftotext, monkeypatch):
    drop(tmp_path / "inbox", "2026-12-01_090014_NOAA_Forecast", url="https://example.com/x.pdf")
    monkeypatch.chdir(tmp_path)
    assert main(["ingest-inbox"]) == 3
    assert (tmp_path / "inbox" / "failed").is_dir()


def test_command_ingest_one_file_and_rebuild(tmp_path, fake_pdftotext, capsys):
    pdf = tmp_path / "download.pdf"
    pdf.write_bytes(fake_pdf("20251210_090025 AM_NOAA_Forecast.pdf"))
    args = ["--name", "2026-12-01_090014_NOAA_Forecast.pdf", "--root", str(tmp_path / "store")]
    assert main(["ingest", "--file", str(pdf)] + args) == 0
    record = tmp_path / "store" / "data" / "2026-27" / "captures" / "2026-12-01_090014_NOAA_Forecast.json"
    first = record.read_bytes()
    assert main(["ingest", "--file", str(pdf)] + args) == 0             # the same code path, the same result
    assert record.read_bytes() == first
    assert main(["rebuild", "--season", "2026-27", "--root", str(tmp_path / "store")]) == 0
    assert "rebuilt  2026-27: 1 captures, 1 dates" in capsys.readouterr().out
    # a link on another host is refused before anything is downloaded
    assert main(["ingest", "--url", "https://example.com/x.pdf"] + args) == 3
    assert main(["ingest", "--file", str(pdf), "--name", "notes.pdf", "--root", str(tmp_path / "store")]) == 3
    assert main(["rebuild", "--season", "banana", "--root", str(tmp_path / "store")]) == 2


def test_command_update_reads_a_folder_and_fills_a_workbook(tmp_path, fake_pdftotext, capsys):
    from conftest import DAY_FILES, make_table_workbook
    pdfs = tmp_path / "2025-26 - archive"
    pdfs.mkdir()
    for name in DAY_FILES:
        (pdfs / name).write_bytes(fake_pdf(name))
    (pdfs / "20261130_090538 PM_NOAA_Forecast.pdf").write_bytes(fake_pdf("20261130_090538 PM_NOAA_Forecast.pdf"))
    book, out = tmp_path / "table.xlsx", tmp_path / "filled.xlsx"
    where = make_table_workbook(str(book))
    root = tmp_path / "root"
    code = main(["update", "--source", "local", "--pdf-dir", str(pdfs), "--workbook", str(book), "--out", str(out),
                 "--season", "2025-26", "--root", str(root)])
    text = capsys.readouterr().out
    assert code == 0
    assert "Read 8 PDF(s): 7 stored for season 2025-26, 1 from other seasons, 0 not capture files." in text
    assert "cells written: 13" in text and "drawing (criteria text box): kept" in text
    assert len(list((root / "data" / "2025-26" / "captures").iterdir())) == 7
    assert (root / "data" / "2025-26" / "captures.csv").exists() and (root / "data" / "2025-26" / "table_auto.csv").exists()
    assert (root / "output" / "2025-26" / "Fishable_Days_La_Push.2025.2026.AUTO.xlsx").exists()
    assert load_workbook(str(out))["LaPush"]["D%d" % where["2025-12-10"]].value == 15
    assert load_workbook(str(book))["LaPush"]["D%d" % where["2025-12-10"]].value is None   # the input is untouched
    # without --out nothing is guessed
    assert main(["update", "--pdf-dir", str(pdfs), "--workbook", str(book), "--season", "2025-26", "--root", str(root)]) == 2
    assert main(["update", "--pdf-dir", str(tmp_path / "nowhere"), "--season", "2025-26", "--root", str(root)]) == 2
