"""File names: every naming style used since 2023, and the safety check on incoming names."""

from datetime import date, datetime, timezone

import pytest

from fishable_days import captures
from fishable_days.parsers import parse_capture_filename


def test_iso_name_used_from_december_2026():
    info = parse_capture_filename("2026-12-01_090014_NOAA_Forecast.pdf")
    assert (info["style"], info["stem"], info["date"], info["time"]) == ("iso", "NOAA_Forecast", "2026-12-01", "09:00:14")
    assert not info["ambiguous"]


def test_iso_name_with_an_impossible_date_is_not_a_capture():
    assert parse_capture_filename("2026-02-30_090014_NOAA_Forecast.pdf")["date"] is None


@pytest.mark.parametrize("name, expected_date, expected_time", [
    ("20251210_090016 AM_Quillayute_River_Bar_Report.pdf", "2025-12-10", "09:00:16"),
    ("20251210_110012 AM_Quillayute_River_Bar_Report.pdf", "2025-12-10", "11:00:12"),
    ("20261130_090538 PM_NOAA_Forecast.pdf", "2026-11-30", "21:05:38"),
    ("20231216090106 AM_Cape_Elizabeth_Buoy.pdf", "2023-12-16", "09:01:06"),
    ("20251213_120001 AM_DI_Station.pdf", "2025-12-13", "00:00:01"),
    ("20251213_120001 PM_DI_Station.pdf", "2025-12-13", "12:00:01"),
])
def test_unpadded_names_with_a_single_reading(name, expected_date, expected_time):
    info = parse_capture_filename(name)
    assert info["date"] == expected_date
    assert info["time"] == expected_time
    assert not info["ambiguous"]


def test_date_only_name_of_the_2023_season():
    info = parse_capture_filename("20231210_Bogachiel_River.pdf")
    assert (info["style"], info["date"], info["time"], info["stem"]) == ("date_only", "2023-12-10", None, "Bogachiel_River")


def test_ambiguous_name_needs_a_hint():
    name = "2026121_090014 AM_NOAA_Forecast.pdf"  # Jan 21 or Dec 1
    info = parse_capture_filename(name)
    assert info["ambiguous"] and info["date"] is None
    assert info["date_candidates"] == ["2026-01-21", "2026-12-01"]
    assert parse_capture_filename(name, hint_date=date(2026, 12, 1))["date"] == "2026-12-01"
    assert parse_capture_filename(name, hint_date=date(2026, 1, 22))["date"] == "2026-01-21"
    # the latest reading on or before the hint wins
    assert parse_capture_filename(name, hint_date=date(2026, 12, 3))["date"] == "2026-12-01"


def test_copy_suffix_and_text_extension_are_tolerated():
    info = parse_capture_filename("20251210_090025 AM_NOAA_Forecast (1).pdf")
    assert info["duplicate_copy"] and info["stem"] == "NOAA_Forecast" and info["date"] == "2025-12-10"
    assert parse_capture_filename("20251210_090025 AM_NOAA_Forecast.txt")["date"] == "2025-12-10"


def test_malformed_five_digit_time_is_read():
    info = parse_capture_filename("2025121_09000 AM_Bogachiel_River.pdf", hint_date=date(2025, 12, 1))
    assert (info["date"], info["time"]) == ("2025-12-01", "09:00:00")


def test_unknown_name_gives_nothing():
    info = parse_capture_filename("holiday photo.pdf")
    assert info["style"] is None and info["date"] is None and info["stem"] is None


def test_record_takes_the_date_hint_from_the_pdf_creation_time():
    created = datetime(2025, 12, 1, 17, 0, 18, tzinfo=timezone.utc)  # 9:00 am Pacific on Dec 1
    rec = captures.make_record("2025121_090002 AM_NOAA_Forecast.pdf", created=created)
    assert rec["date"] == "2025-12-01" and rec["time"] == "09:00:02"
    assert rec["captured_at"] == "2025-12-01T09:00:02-08:00"
    assert rec["pdf_created"] == "2025-12-01T09:00:18-08:00"
    assert rec["source"] == "forecast"


def test_record_without_any_hint_reports_the_missing_date():
    rec = captures.make_record("2025121_090002 AM_NOAA_Forecast.pdf")
    assert rec["date"] is None
    assert "capture date could not be read from the file name" in rec["problems"]


def test_date_only_name_takes_its_time_from_the_pdf():
    created = datetime(2023, 12, 10, 17, 3, 34, tzinfo=timezone.utc)
    rec = captures.make_record("20231210_Bogachiel_River.pdf", created=created)
    assert (rec["date"], rec["time"]) == ("2023-12-10", "09:03:34")


def test_unrecognised_file_is_reported_not_parsed():
    rec = captures.make_record("2026-12-01_090014_Something_Else.pdf")
    assert rec["source"] is None and rec["parsed"] is None
    assert rec["problems"] == ["file name not recognised as one of the daily captures"]


@pytest.mark.parametrize("name", [
    "2026-12-01_090014_NOAA_Forecast.pdf", "20251210_090016 AM_Quillayute_River_Bar_Report.pdf",
    "20251210_090025 AM_NOAA_Forecast (1).pdf",
])
def test_safe_names_are_accepted(name):
    assert captures.safe_capture_name(name) == name


@pytest.mark.parametrize("name", [
    "../2026-12-01_090014_NOAA_Forecast.pdf", "a/b.pdf", "a\\b.pdf", "..pdf", ".hidden.pdf", "x..y.pdf",
    "2026-12-01_090014_NOAA_Forecast.json", "2026-12-01_090014_NOAA_Forecast", "", "na\x00me.pdf",
    "name;rm -rf.pdf", "a" * 200 + ".pdf",
])
def test_unsafe_names_are_refused(name):
    with pytest.raises(ValueError):
        captures.safe_capture_name(name)
