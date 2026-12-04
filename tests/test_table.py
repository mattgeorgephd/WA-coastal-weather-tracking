"""Table rows: values, where they came from, and the flags."""

import csv
from datetime import datetime, timezone

from conftest import (DAY, DAY_FILES, DAY_NOTE, DAY_VALUES, EVENING_FILES, LIGHT_WIND_BAR, LOADING_RIVER,
                      record, records)

from fishable_days import derive, table


def kinds(row):
    return [f.split(":")[0] for f in row["flags"]]


def test_an_ordinary_day():
    rows = table.build_table(records(DAY_FILES))
    assert len(rows) == 1
    row = rows[0]
    assert row["date"] == DAY
    assert row["values"] == DAY_VALUES
    assert set(row["values"]) == set(table.COLUMNS) and "L" not in row["values"] and "H" not in row["values"]
    assert row["N_comment"] == DAY_NOTE
    assert row["flags"] == []


def test_provenance_names_the_file_and_the_pages_own_time():
    row = table.build_table(records(DAY_FILES))[0]
    assert row["provenance"]["D"] == {"source": "forecast", "files": ["20251210_090025 AM_NOAA_Forecast.pdf"],
                                      "captured": ["09:00:25"], "observed": ["issued 205 AM PST Wed Dec 10 2025"]}
    # the wind, the height and the restriction all come from the 9 am bar report
    assert row["provenance"]["K"]["files"] == ["20251210_090016 AM_Quillayute_River_Bar_Report.pdf"]
    assert row["provenance"]["N"]["files"] == ["20251210_090016 AM_Quillayute_River_Bar_Report.pdf"]
    assert row["provenance"]["N"]["observed"] == ["2025-12-10 07:46"]
    assert row["provenance"]["O"]["observed"] == ["2025-12-10 08:30 PST"]
    assert row["provenance"]["T"]["files"] == ["20251210_090031 AM_Bogachiel_River.pdf"]
    # the all-bars page was captured but not needed
    assert [e["used"] for e in row["sources"]["allbars"]] == [False]
    # the 11 am bar report is a backup and was not needed either
    assert [(e["time"], e["used"]) for e in row["sources"]["bar"]] == [("09:00:16", True), ("11:00:12", False)]


def test_provenance_follows_the_default_rules():
    # table.py tells which captures feed a column from the rule's name; this pins the names it relies on
    assert derive.DEFAULT_RULES["I"] == derive.DEFAULT_RULES["J"] == derive.DEFAULT_RULES["N"] == "report_of_record"
    assert derive.DEFAULT_RULES["K"] == "series_report_of_record"
    assert [table._bar_scope(derive.DEFAULT_RULES[c]) for c in "IJKN"] == ["record"] * 4
    assert table._bar_scope("first_report") == "first" and table._bar_scope("restricted_if_any") == "all"
    assert table._bar_scope("last_report") == "last" and table._bar_scope("series_max_of_reports") == "all"
    assert set(table.SOURCE_OF_COLUMN) == set(table.COLUMNS)
    assert set(table.COLUMNS) == set(derive.DEFAULT_RULES) - {"L"}


def test_missing_captures_are_flagged():
    row = table.build_table(records([n for n in DAY_FILES if "Buoy" not in n and "110012" not in n]))[0]
    assert row["values"]["O"] is None and row["values"]["Q"] is None and row["values"]["D"] == 15
    assert "missing capture: no buoy capture" in row["flags"]
    # the 9 am bar report was posted on time, so the missing 11 am backup is not a problem
    assert not [f for f in row["flags"] if "bar report" in f]


def test_river_page_still_loading_is_flagged_and_leaves_t_empty():
    created = datetime(2025, 12, 3, 17, 0, 17, tzinfo=timezone.utc)
    row = table.build_table([record(LOADING_RIVER, created=created)])[0]
    assert row["date"] == "2025-12-03" and row["values"]["T"] is None
    assert "page still loading: river 09:00 capture has no data on it, column T is left empty" in row["flags"]
    assert not [f for f in row["flags"] if f.startswith("parse problem")]


def test_light_and_variable_wind_has_no_direction():
    created = datetime(2025, 12, 1, 17, 0, 18, tzinfo=timezone.utc)
    row = table.build_table([record(LIGHT_WIND_BAR, created=created)])[0]
    assert row["values"]["I"] == "LIGHT/VARIABLE" and row["values"]["J"] is None
    assert row["values"]["N"] == "NO RESTRICTIONS" and row["N_comment"] is None


def test_wind_chop_in_the_mouth_does_not_hide_the_wind():
    # 3 Dec 2026: "IN THE MOUTH 2 TO 4 FEET WITH WIND CHOP. MAIN CHANNEL ... WINDS 10 TO 15 KNOTS OUT OF THE SOUTHEAST."
    row = table.build_table([record("2026-12-03_090039_Quillayute_River_Bar_Report.pdf")])[0]
    assert row["date"] == "2026-12-03"
    assert (row["values"]["I"], row["values"]["J"], row["values"]["K"]) == (15, "SE", 6)
    assert not [f for f in row["flags"] if f.startswith("parse problem")]


def test_a_wind_written_without_the_word_fills_the_row_and_is_flagged():
    # 4 Dec 2026: "... 8 TO 10 FEET ON THE SERIES.5 TO 10 KNOTS EAST. VISIBILITY ..."
    row = table.build_table([record("2026-12-04_090032_Quillayute_River_Bar_Report.pdf")])[0]
    assert row["date"] == "2026-12-04"
    assert (row["values"]["I"], row["values"]["J"], row["values"]["K"]) == (10, "E", 10)
    assert ("parse problem: bar report 09:00: wind read from a speed in knots without the word WIND, "
            "check it: '5 TO 10 KNOTS EAST'") in row["flags"]


def test_capture_at_an_unexpected_hour_is_used_and_flagged():
    row = table.build_table(records(EVENING_FILES))[0]
    assert row["date"] == "2026-11-30"
    # read from the pages as they looked at the start of the 2026-27 season
    assert row["values"] == {"D": 30, "E": "NW", "F": 9, "G": 11, "I": 10, "J": "SE", "K": 8, "N": "RESTRICTED",
                             "O": 21.4, "P": "WNW", "Q": 11.2, "R": 11, "S": None, "T": "NO"}
    assert row["N_comment"] == "Recreational:20 / Uninspected Passenger Vessels:0"
    assert kinds(row).count("unexpected hour") == 5
    assert any("forecast was captured at 21:05" in f for f in row["flags"])


def test_the_scheduled_capture_wins_over_one_from_another_hour():
    morning = record("20251210_090025 AM_NOAA_Forecast.pdf")
    early = record("20261130_090538 PM_NOAA_Forecast.pdf", as_name="20251210_061500 AM_NOAA_Forecast.pdf")
    row = table.build_table([early, morning])[0]
    assert row["values"]["D"] == 15  # from the 9 am page, although the 6:15 capture is earlier
    assert row["provenance"]["D"]["files"] == ["20251210_090025 AM_NOAA_Forecast.pdf"]
    assert [(e["time"], e["used"]) for e in row["sources"]["forecast"]] == [("06:15:00", False), ("09:00:25", True)]
    assert not [f for f in row["flags"] if f.startswith("unexpected hour")]


def test_file_name_and_pdf_disagreeing_about_the_time_is_flagged():
    created = datetime(2025, 12, 10, 20, 18, 0, tzinfo=timezone.utc)  # 12:18 pm, name says 9:00
    row = table.build_table([record("20251210_090025 AM_NOAA_Forecast.pdf", created=created)])[0]
    assert "unexpected hour: forecast file name says 09:00 but the PDF was made at 12:18 on 2025-12-10" in row["flags"]


def test_old_observation_is_flagged():
    # the same bar report page, filed as the next morning's capture
    stale = record("20251210_090016 AM_Quillayute_River_Bar_Report.pdf", as_name="20251211_090016 AM_Quillayute_River_Bar_Report.pdf")
    buoy = record("20251210_090012 AM_Cape_Elizabeth_Buoy.pdf", as_name="20251211_090012 AM_Cape_Elizabeth_Buoy.pdf")
    row = table.build_table([stale, buoy])[0]
    assert "old observation: bar report 09:00 shows an observation from 2025-12-10 07:46" in row["flags"]
    assert "old observation: buoy 09:00 shows 2025-12-10 08:30 PST" in row["flags"]


def test_old_observation_with_no_backup_capture_says_so():
    stale = record("20251210_090016 AM_Quillayute_River_Bar_Report.pdf", as_name="20251211_090016 AM_Quillayute_River_Bar_Report.pdf")
    row = table.build_table([stale])[0]
    assert "old observation: bar report 09:00 shows an observation from 2025-12-10 07:46" in row["flags"]
    assert "old observation: no bar report from this day in the captures, columns I, J, K and N are left empty" in row["flags"]
    assert "missing capture: 1 of 2 bar report captures found (09:00)" in row["flags"]
    # an older report is never passed off as the day's
    assert [row["values"][c] for c in "IJKN"] == [None, None, None, None] and row["N_comment"] is None
    assert row["provenance"]["K"]["files"] == [] and [e["used"] for e in row["sources"]["bar"]] == [False]


def test_bar_columns_stay_empty_when_neither_capture_has_a_report_from_the_day():
    nine = record("20251210_090016 AM_Quillayute_River_Bar_Report.pdf", as_name="20251211_090016 AM_Quillayute_River_Bar_Report.pdf")
    eleven = record("20251210_110012 AM_Quillayute_River_Bar_Report.pdf", as_name="20251211_110012 AM_Quillayute_River_Bar_Report.pdf")
    buoy = record("20251210_090012 AM_Cape_Elizabeth_Buoy.pdf", as_name="20251211_090012 AM_Cape_Elizabeth_Buoy.pdf")
    row = table.build_table([nine, eleven, buoy])[0]
    assert [row["values"][c] for c in "IJKN"] == [None, None, None, None]
    assert row["values"]["O"] == 21.4  # the other pages are not affected
    assert "old observation: bar report 09:00 shows an observation from 2025-12-10 07:46" in row["flags"]
    assert "old observation: bar report 11:00 shows an observation from 2025-12-10 09:00" in row["flags"]
    assert "old observation: no bar report from this day in the captures, columns I, J, K and N are left empty" in row["flags"]
    assert not [f for f in row["flags"] if "bar report captures found" in f]


def test_the_11_am_bar_report_is_only_a_backup():
    nine = record("20251210_090016 AM_Quillayute_River_Bar_Report.pdf")
    nine["parsed"] = dict(nine["parsed"], status="No Restrictions", restrictions="No Restrictions",
                          restriction_recreational=None, restriction_upv=None)
    eleven = record("20251210_110012 AM_Quillayute_River_Bar_Report.pdf")  # restricted
    row = table.build_table([nine, eleven])[0]
    assert row["values"]["N"] == "NO RESTRICTIONS" and row["N_comment"] is None
    assert row["provenance"]["N"]["files"] == ["20251210_090016 AM_Quillayute_River_Bar_Report.pdf"]
    assert [e["used"] for e in row["sources"]["bar"]] == [True, False]
    assert not [f for f in row["flags"] if "bar" in f]
    # the rule that looks at both reports is still there for whoever wants it
    assert table.build_table([nine, eleven], rules={"N": "restricted_if_any"})[0]["values"]["N"] == "RESTRICTED"


def test_backup_report_is_used_when_the_9_am_report_was_not_posted_on_time():
    # 11 Dec: at 9 am the page still shows the observation of 10 Dec; by 11 am the day's report is up
    stale = record("20251210_090016 AM_Quillayute_River_Bar_Report.pdf", as_name="20251211_090016 AM_Quillayute_River_Bar_Report.pdf")
    late = record("20251210_110012 AM_Quillayute_River_Bar_Report.pdf", as_name="20251211_110012 AM_Quillayute_River_Bar_Report.pdf")
    late["parsed"] = dict(late["parsed"], obs_date="2025-12-11", obs_time="09:48:00", obs_datetime="2025-12-11T09:48:00",
                          wind={"hi_kt": 20, "lo_kt": 15, "dir": "NW"}, channel_buoy_hi_ft=12,
                          channel_buoy_series_hi_ft=None, status="No Restrictions", restrictions="No Restrictions")
    row = table.build_table([stale, late])[0]
    assert row["date"] == "2025-12-11"
    assert (row["values"]["I"], row["values"]["J"], row["values"]["K"], row["values"]["N"]) == (20, "NW", 12, "NO RESTRICTIONS")
    assert row["provenance"]["K"]["files"] == ["20251211_110012 AM_Quillayute_River_Bar_Report.pdf"]
    assert [e["used"] for e in row["sources"]["bar"]] == [False, True]
    assert "fallback: the 09:00 bar report was not posted on time, bar values read from the 11:00 report" in row["flags"]
    assert "old observation: bar report 09:00 shows an observation from 2025-12-10 07:46" in row["flags"]
    assert not [f for f in row["flags"] if "bar report captures" in f]


def test_the_9_am_all_bars_page_comes_before_the_11_am_backup():
    empty = record("20251210_090016 AM_Quillayute_River_Bar_Report.pdf")
    empty["parsed"] = dict(empty["parsed"], conditions=None, status=None, wind={}, heights=[], channel_buoy_hi_ft=None,
                           obs_date=None, obs_time=None, obs_datetime=None)
    eleven = record("20251210_110012 AM_Quillayute_River_Bar_Report.pdf")
    row = table.build_table([empty, record("20251210_090026 AM_Coastal_Bar_Reports.pdf"), eleven])[0]
    assert row["provenance"]["I"]["source"] == "allbars"
    assert row["provenance"]["I"]["files"] == ["20251210_090026 AM_Coastal_Bar_Reports.pdf"]
    assert any(f.startswith("fallback: bar values read from the all-bars page") for f in row["flags"])


def test_all_bars_page_stands_in_for_an_empty_bar_report():
    empty = record("20251210_090016 AM_Quillayute_River_Bar_Report.pdf")
    empty["parsed"] = dict(empty["parsed"], conditions=None, status=None, wind={}, heights=[], channel_buoy_hi_ft=None)
    row = table.build_table([empty, record("20251210_090026 AM_Coastal_Bar_Reports.pdf")])[0]
    assert (row["values"]["I"], row["values"]["K"], row["values"]["N"]) == (5, 10, "RESTRICTED")
    assert row["provenance"]["I"]["source"] == "allbars"
    assert row["provenance"]["I"]["files"] == ["20251210_090026 AM_Coastal_Bar_Reports.pdf"]
    assert any(f.startswith("fallback: bar values read from the all-bars page") for f in row["flags"])
    assert "parse problem: bar report 09:00: the page had no observation on it" in row["flags"]


def test_parse_problems_are_flagged_with_the_capture_they_belong_to():
    rec = record("20251210_090016 AM_Quillayute_River_Bar_Report.pdf")
    rec["problems"] = ["height read from a number written without units"]
    row = table.build_table([rec])[0]
    assert "parse problem: bar report 09:00: height read from a number written without units" in row["flags"]


def test_closed_bar_is_flagged():
    rec = record("20251210_090016 AM_Quillayute_River_Bar_Report.pdf")
    rec["parsed"] = dict(rec["parsed"], status="COTP Closure")
    row = table.build_table([rec])[0]
    assert row["values"]["N"] == "CLOSED"
    assert "bar closed: the bar report shows a closure, check column N by hand" in row["flags"]


def test_days_without_any_capture_show_up_as_gaps():
    later = [record(n, as_name=n.replace("20251210", "20251213")) for n in DAY_FILES]
    rows = table.build_table(records(DAY_FILES) + later)
    assert [r["date"] for r in rows] == ["2025-12-10", "2025-12-11", "2025-12-12", "2025-12-13"]
    assert rows[1]["flags"] == ["missing capture: no captures at all for this date"]
    assert all(v is None for v in rows[1]["values"].values())
    assert len(table.build_table(records(DAY_FILES) + later, fill_gaps=False)) == 2


def test_season_filter():
    recs = records(DAY_FILES) + records(EVENING_FILES)
    assert [r["date"] for r in table.build_table(recs, season="2025-26")] == ["2025-12-10"]
    assert [r["date"] for r in table.build_table(recs, season="2026-27")] == ["2026-11-30"]
    assert table.season_of("2026-06-30") == "2025-26" and table.season_of("2026-07-01") == "2026-27"
    assert table.season_of("1999-12-31") == "1999-00"
    assert table.season_bounds("1999-00")[0].year == 1999


def test_table_csv_holds_automatic_values_and_provenance_only(tmp_path):
    path = tmp_path / "table_auto.csv"
    table.write_csv(str(path), table.build_table(records(DAY_FILES)))
    rows = list(csv.DictReader(path.read_text(encoding="utf-8").splitlines()))
    assert len(rows) == 1
    r = rows[0]
    assert (r["date"], r["D"], r["E"], r["I"], r["N"], r["O"], r["S"], r["T"]) == (DAY, "15", "SW", "5", "RESTRICTED", "21.4", "", "YES")
    assert r["N_note"] == DAY_NOTE
    assert r["forecast_file"] == "20251210_090025 AM_NOAA_Forecast.pdf" and r["forecast_captured"] == "09:00:25"
    assert r["bar_captured"] == "09:00:16" and r["bar_page"] == "bar report page"
    # nothing a person enters is in the file: no FISHABLE, no landings, no sums
    assert not {"C", "H", "L", "M", "U", "V", "FISHABLE"} & set(r)


def test_values_agree_is_the_comparison_used_for_validation():
    assert table.values_agree(4.9, 4.9000000000000004) and table.values_agree("se", "SE ") and table.values_agree(None, "")
    assert not table.values_agree(27, 27.2) and not table.values_agree(None, 0) and not table.values_agree("N", "NW")
