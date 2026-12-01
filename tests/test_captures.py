"""Capture records: built from text, stored as JSON, read from real PDFs when pdftotext is there."""

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest
from conftest import DAY_FILES, DAY_VALUES, fixture_text, record, records, tiny_pdf

from fishable_days import captures, derive, table


def test_record_holds_what_the_page_says_and_when():
    rec = record("20251210_090025 AM_NOAA_Forecast.pdf", data=b"%PDF-1.4 pretend")
    assert rec["source"] == "forecast" and rec["stem"] == "NOAA_Forecast"
    assert rec["captured_at"] == "2025-12-10T09:00:25-08:00"
    assert rec["observed"] == "issued 205 AM PST Wed Dec 10 2025"
    assert rec["observed_at"] == "2025-12-10T02:05:00-08:00"
    assert rec["size"] == 16 and len(rec["sha256"]) == 64
    assert rec["problems"] == []


@pytest.mark.parametrize("name, text, iso", [
    ("20251210_090016 AM_Quillayute_River_Bar_Report.pdf", "2025-12-10 07:46", "2025-12-10T07:46:07-08:00"),
    ("20251210_090012 AM_Cape_Elizabeth_Buoy.pdf", "2025-12-10 08:30 PST", "2025-12-10T08:30:00-08:00"),
    ("20251210_090006 AM_DI_Station.pdf", "2025-12-10 08:00 PST", "2025-12-10T08:00:00-08:00"),
    ("20251210_090031 AM_Bogachiel_River.pdf", "2025-12-10 08:30 PST", "2025-12-10T08:30:00-08:00"),
])
def test_page_time_per_page_type(name, text, iso):
    rec = record(name)
    assert (rec["observed"], rec["observed_at"]) == (text, iso)


def test_page_time_is_none_when_the_page_has_none():
    assert captures.page_time("river", {"observed_time": None}) == (None, None)
    assert captures.page_time("forecast", {}) == (None, None)
    assert captures.page_time("cwf", {"anything": 1}) == (None, None)


def test_empty_text_is_reported():
    rec = captures.make_record("2026-12-01_090014_NOAA_Forecast.pdf", "", "")
    assert "no text could be read from the PDF" in rec["problems"]
    assert rec["parsed"]["periods"] == []


def test_coastal_waters_forecast_is_recorded_but_not_parsed():
    rec = captures.make_record("2026-12-01_090014_NOAA_coastal_waters_forecast.pdf", "some text", "some text")
    assert rec["source"] == "cwf" and rec["parsed"] is None and rec["problems"] == []


def test_store_round_trip_gives_the_same_table(tmp_path):
    store = tmp_path / "captures"
    originals = records(DAY_FILES)
    for rec in originals:
        path = captures.save_record(str(store), rec)
        assert path.endswith(".json")
    assert sorted(p.name for p in store.iterdir()) == sorted(n[:-4] + ".json" for n in DAY_FILES)
    loaded = captures.load_records(str(store))
    assert [r["name"] for r in loaded] == [r["name"] for r in sorted(originals, key=captures.sort_key)]
    row = table.build_table(loaded)[0]
    assert row["values"] == DAY_VALUES
    assert row == table.build_table(originals)[0]
    # every candidate rule gives the same answer from the stored records as from the fresh ones
    fresh, stored = table.build_days(originals)["2025-12-10"], table.build_days(loaded)["2025-12-10"]
    for col, rules in derive.RULES.items():
        for name, rule in rules.items():
            assert rule(stored) == rule(fresh), (col, name)


def test_stored_record_is_plain_json_without_the_pdf(tmp_path):
    rec = record("20251210_090016 AM_Quillayute_River_Bar_Report.pdf", data=b"%PDF-1.4 pretend")
    path = captures.save_record(str(tmp_path), rec)
    stored = json.loads(Path(path).read_text(encoding="utf-8"))
    assert set(stored) == {"format", "name", "stem", "source", "date", "time", "captured_at", "pdf_created",
                           "observed", "observed_at", "sha256", "size", "problems", "parsed"}
    assert stored["parsed"]["status"] == "Restricted"
    assert "pretend" not in Path(path).read_text(encoding="utf-8")


def test_saving_the_same_record_twice_gives_the_same_bytes(tmp_path):
    rec = record("20251210_090012 AM_Cape_Elizabeth_Buoy.pdf")
    first = Path(captures.save_record(str(tmp_path), rec)).read_bytes()
    second = Path(captures.save_record(str(tmp_path), record("20251210_090012 AM_Cape_Elizabeth_Buoy.pdf"))).read_bytes()
    assert first == second and first.endswith(b"}\n")


def test_record_path_cannot_leave_the_folder(tmp_path):
    with pytest.raises(ValueError):
        captures.record_path(str(tmp_path), "../outside.pdf")


def test_captures_csv_has_one_readable_line_per_capture(tmp_path):
    import csv
    path = tmp_path / "captures.csv"
    captures.write_csv(str(path), records(DAY_FILES))
    rows = list(csv.DictReader(path.read_text(encoding="utf-8").splitlines()))
    assert [r["time"] for r in rows] == sorted(r["time"] for r in rows)
    forecast = [r for r in rows if r["source"] == "forecast"][0]
    assert forecast["fc_wind"] == "SW 10-15 > SW 15-20" and forecast["fc_seas"] == "9-11"
    bar = [r for r in rows if r["source"] == "bar"][0]
    assert bar["bar_status"] == "Restricted" and bar["bar_wind_hi_kt"] == "5"
    assert "parsed_json" not in rows[0]


def test_pdfinfo_dates_are_read_as_instants():
    f = captures._parse_pdfinfo_date
    expected = datetime(2025, 12, 10, 17, 0, 36, tzinfo=timezone.utc)
    assert f("CreationDate:    D:20251210170036+00'00'") == expected
    assert f("CreationDate:    D:20251210090036-08'00'") == expected
    assert f("CreationDate:    D:20251210170036Z") == expected
    assert f("Title: x\nProducer: y") is None


def test_missing_pdftotext_gives_a_clear_message(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(captures.PdfToolMissing) as err:
        captures.require_pdftotext()
    assert "poppler-utils" in str(err.value) and "pdftotext" in str(err.value)
    with pytest.raises(captures.PdfToolMissing):
        captures.load_captures([str(tmp_path)])
    with pytest.raises(captures.PdfToolMissing):
        captures.pdf_text(str(tmp_path / "x.pdf"))


def test_missing_folder_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        captures.find_pdfs([str(tmp_path / "nowhere")])


needs_poppler = pytest.mark.skipif(shutil.which("pdftotext") is None, reason="pdftotext (poppler-utils) is not installed")


@needs_poppler
def test_real_pdf_is_read_with_pdftotext(tmp_path):
    folder = tmp_path / "2025-26 - archive"
    folder.mkdir()
    lines = fixture_text("20251210_090025 AM_NOAA_Forecast.pdf", "plain").splitlines()
    lines = [x for x in lines if x.strip()]
    (folder / "2025121_090002 AM_NOAA_Forecast.pdf").write_bytes(tiny_pdf(lines, created="D:20251201170019+00'00'"))
    (folder / "notes.txt").write_text("not a pdf")
    recs = captures.load_captures([str(folder)])
    assert len(recs) == 1
    rec = recs[0]
    assert rec["folder"] == "2025-26 - archive"
    # the ambiguous name (Jan 21 or Dec 1) is settled by the PDF's creation date
    assert rec["name_ambiguous"] and rec["date"] == "2025-12-01"
    assert rec["pdf_created"] == "2025-12-01T09:00:19-08:00"
    assert rec["parsed"]["last_update"] == "205 AM PST Wed Dec 10 2025"
    assert rec["parsed"]["periods"][0]["wind"][0]["hi"] == 15
    assert rec["size"] > 500 and len(rec["sha256"]) == 64
