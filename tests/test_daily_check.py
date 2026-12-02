"""The daily check (tools/daily_check.py): what it lists, and that it reads a branch through git."""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from datetime import date, datetime

import pytest
from conftest import ROOT, fake_pdf

from fishable_days import ingest
from fishable_days.captures import PACIFIC

spec = importlib.util.spec_from_file_location("daily_check", str(ROOT / "tools" / "daily_check.py"))
daily_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(daily_check)

DAY = date(2026, 12, 2)
LABELS = [slot[0] for slot in daily_check.SLOTS[:7]]


def at(hhmm, day=DAY):
    return datetime.combine(day, datetime.strptime(hhmm, "%H:%M").time(), PACIFIC)


def rec(label, time="09:00:36", day=DAY, problems=()):
    name = "%s_%s_%s.pdf" % (day, time.replace(":", ""), label)
    return {"name": name, "stem": label, "date": day.isoformat(), "time": time, "problems": list(problems),
            "sha256": "0" * 64}


def morning(day=DAY, **problems):
    return [rec(label, day=day, problems=problems.get(label, ())) for label in LABELS]


def full_row(day=DAY, **changes):
    row = {"date": day.isoformat(), "D": "25", "E": "S", "F": "8", "G": "8", "I": "10", "J": "SE", "K": "6",
           "N": "NO RESTRICTIONS", "N_note": "", "O": "17.5", "P": "SE", "Q": "4.9", "R": "19", "S": "", "T": "NO",
           "flags": ""}
    row.update(changes)
    return row


# ------------------------------------------------------------------ what is due

def test_captures_are_due_a_quarter_of_an_hour_after_their_time():
    assert daily_check.slots_due(DAY, at("09:10")) == []
    assert len(daily_check.slots_due(DAY, at("09:15"))) == 7
    assert len(daily_check.slots_due(DAY, at("11:10"))) == 7
    assert len(daily_check.slots_due(DAY, at("11:15"))) == 8
    assert len(daily_check.slots_due(date(2026, 12, 1), at("06:00"))) == 8      # a day that is over
    assert daily_check.slots_due(date(2026, 12, 3), at("23:00")) == []          # a day that has not come


# -------------------------------------------------------------------- one day

def test_a_complete_morning_has_nothing_to_look_at():
    res = daily_check.check_day(DAY, at("09:45"), morning(), full_row(), {})
    assert res["look"] == [] and res["due"] == 7 and len(res["captures"]) == 7
    assert res["empty"] == [] and res["changed"] is None        # S is always empty and is not listed


def test_a_capture_that_never_arrived_is_listed():
    records = [r for r in morning() if r["stem"] != "Cape_Elizabeth_Buoy"]
    row = full_row(O="", P="", Q="", flags="missing capture: no buoy capture")
    res = daily_check.check_day(DAY, at("09:45"), records, row, {})
    assert res["look"] == [
        "2026-12-02: no Cape_Elizabeth_Buoy capture between 8:30 and 10:30; nothing reached GitHub",
        "2026-12-02: empty in the table row: O, P, Q",
        "2026-12-02: flag: missing capture: no buoy capture",
    ]


def test_a_capture_that_arrived_but_was_not_taken_in_is_told_apart():
    records = [r for r in morning() if r["stem"] != "DI_Station"]
    pointers = {"2026-12-02_090036_DI_Station": at("09:02")}
    res = daily_check.check_day(DAY, at("09:45"), records, full_row(R=""), pointers)
    assert res["look"][0].startswith("2026-12-02: 2026-12-02_090036_DI_Station reached GitHub at 09:02:00 but there "
                                     "is no record of it")


def test_the_11_am_bar_report_is_its_own_capture():
    records = morning()                                         # the 9 am report does not stand in for it
    res = daily_check.check_day(DAY, at("11:30"), records, full_row(), {})
    assert res["look"] == ["2026-12-02: no Quillayute_River_Bar_Report capture between 10:30 and 12:30; "
                           "nothing reached GitHub"]
    records.append(rec("Quillayute_River_Bar_Report", "11:00:47"))
    assert daily_check.check_day(DAY, at("11:30"), records, full_row(), {})["look"] == []


def test_a_problem_in_a_record_is_listed_once_though_the_row_flags_it_too():
    wording = "series height read from unusual wording, check it: '10 TO 14 FEET STEEP ON THE SERIES'"
    records = morning(Quillayute_River_Bar_Report=[wording])
    row = full_row(flags="parse problem: bar report 09:00: " + wording)
    res = daily_check.check_day(DAY, at("09:45"), records, row, {})
    assert res["look"] == ["2026-12-02: 2026-12-02_090036_Quillayute_River_Bar_Report.pdf: " + wording]


def test_flags_are_split_at_their_kind_only():
    row = full_row(flags="old observation: buoy shows an observation from 05:20; old, and stale; "
                         "fallback: the 09:00 bar report was not posted on time, bar values read from the 11:00 report")
    assert daily_check.row_flags(row) == [
        "old observation: buoy shows an observation from 05:20; old, and stale",
        "fallback: the 09:00 bar report was not posted on time, bar values read from the 11:00 report"]
    assert daily_check.row_flags(full_row()) == []


def test_light_winds_leave_j_empty_by_design():
    assert daily_check.empty_cells(full_row(I="LIGHT/VARIABLE", J="")) == []
    assert daily_check.empty_cells(full_row(I="10", J="")) == ["J"]
    assert daily_check.empty_cells(full_row(I="", J="", K="", N="")) == ["I", "J", "K", "N"]


def test_a_day_without_a_row_is_listed():
    res = daily_check.check_day(DAY, at("09:45"), morning(), None, {})
    assert res["look"] == ["2026-12-02: the table has no row for this day"]
    assert daily_check.check_day(DAY, at("08:00"), [], None, {})["look"] == []     # nothing is due yet


def test_the_workbook_must_hold_the_same_values_as_the_table():
    book = {"D": 25, "E": "S", "F": 8, "G": 8, "I": 10, "J": "SE", "K": 6, "N": "NO RESTRICTIONS", "O": 17.5,
            "P": "SE", "Q": 4.9, "R": 19, "S": None, "T": "NO"}
    assert daily_check.check_day(DAY, at("09:45"), morning(), full_row(), {}, book)["look"] == []
    res = daily_check.check_day(DAY, at("09:45"), morning(), full_row(), {}, dict(book, K=8, T=None))
    assert res["look"] == ["2026-12-02: the AUTO workbook differs from the table in K, T"]
    res = daily_check.check_day(DAY, at("09:45"), morning(), full_row(), {}, False)
    assert res["look"] == ["2026-12-02: the AUTO workbook has no row for this day"]


# ------------------------------------------------------------- the day before

def test_the_day_before_lists_only_what_is_new_since_that_morning():
    day = date(2026, 12, 1)
    wording = "series height read from unusual wording, check it: 'X'"
    old_flag = "parse problem: bar report 09:00: " + wording
    records = morning(day, Quillayute_River_Bar_Report=[wording])
    records.append(rec("Quillayute_River_Bar_Report", "11:00:51", day, ["the page had no observation on it"]))
    pointers = {r["name"][:-4]: at("09:02", day) for r in records[:7]}
    pointers[records[7]["name"][:-4]] = at("11:01", day)
    earlier = {"cutoff": at("10:00", day), "row": full_row(day, flags=old_flag)}

    same = daily_check.check_day(day, at("09:45"), records, full_row(day, flags=old_flag), pointers, None, earlier)
    assert same["changed"] == []
    assert same["look"] == ["2026-12-01: 2026-12-01_110051_Quillayute_River_Bar_Report.pdf: "
                            "the page had no observation on it"]       # the 9 am problem was seen that morning

    new_flag = "fallback: the 09:00 bar report was not posted on time, bar values read from the 11:00 report"
    row = full_row(day, K="14", flags=old_flag + "; " + new_flag)
    later = daily_check.check_day(day, at("09:45"), records[:7] + [rec("Quillayute_River_Bar_Report", "11:00:51", day)],
                                  row, pointers, None, earlier)
    assert later["changed"] == ["K 6 -> 14"]
    assert later["look"] == ["2026-12-01: flag: " + new_flag]


def test_what_is_still_open_the_day_before_is_listed_again():
    day = date(2026, 12, 1)
    flag = "old observation: no bar report from this day in the captures, columns I, J, K and N are left empty"
    row = full_row(day, I="", J="", K="", N="", flags=flag)
    records = morning(day)                                      # and the 11 am report never came
    pointers = {r["name"][:-4]: at("09:02", day) for r in records}
    res = daily_check.check_day(day, at("09:45"), records, row, pointers, None,
                                {"cutoff": at("10:00", day), "row": dict(row)})
    assert res["look"] == [
        "2026-12-01: no Quillayute_River_Bar_Report capture between 10:30 and 12:30; nothing reached GitHub",
        "2026-12-01: still empty in the table row: I, J, K, N"]
    new = daily_check.check_day(day, at("09:45"), records, row, pointers, None, {"cutoff": at("10:00", day), "row": None})
    assert new["changed"] == ["the row is new"] and "2026-12-01: flag: " + flag in new["look"]


# ---------------------------------------------------------------------- inbox

def test_inbox_waiting_and_failed():
    now = at("09:45")
    files = ["inbox/.gitkeep", "inbox/README.md", "inbox/_note.json", "inbox/2026-12-02_090036_DI_Station.json",
             "inbox/2026-12-02_094000_NOAA_Forecast.json", "inbox/failed/2026-12-01_090039_Bogachiel_River.json"]
    pushed = {files[3]: at("09:02"), files[4]: at("09:40")}
    look, waiting = daily_check.check_inbox(files, pushed, now, {files[5]: "the file is not a PDF"})
    assert look == ["still waiting in inbox/: 2026-12-02_090036_DI_Station, pushed 2026-12-02 09:02",
                    "could not be taken in: 2026-12-01_090039_Bogachiel_River (the file is not a PDF)"]
    assert waiting == ["2026-12-02_094000_NOAA_Forecast"]       # pushed five minutes ago, still being taken in
    assert daily_check.check_inbox(files[:3], {}, now) == ([], [])


def test_dropbox_content_hash():
    one = b"x" * 1000
    assert daily_check.dropbox_content_hash(one) == hashlib.sha256(hashlib.sha256(one).digest()).hexdigest()
    block = 4 * 1024 * 1024
    two = b"a" * block + b"b" * 10
    joined = hashlib.sha256(two[:block]).digest() + hashlib.sha256(two[block:]).digest()
    assert daily_check.dropbox_content_hash(two) == hashlib.sha256(joined).hexdigest()
    assert daily_check.dropbox_content_hash(b"") == hashlib.sha256(b"").hexdigest()


# ------------------------------------------------------- through git, end to end

MORNING = {
    "2026-12-01_090011_DI_Station": "20251210_090006 AM_DI_Station.pdf",
    "2026-12-01_090012_Cape_Elizabeth_Buoy": "20251210_090012 AM_Cape_Elizabeth_Buoy.pdf",
    "2026-12-01_090013_Quillayute_River_Bar_Report": "20251210_090016 AM_Quillayute_River_Bar_Report.pdf",
    "2026-12-01_090014_NOAA_Forecast": "20251210_090025 AM_NOAA_Forecast.pdf",
    "2026-12-01_090015_Coastal_Bar_Reports": "20251210_090026 AM_Coastal_Bar_Reports.pdf",
    "2026-12-01_090016_Bogachiel_River": "20251210_090031 AM_Bogachiel_River.pdf",
}


def git(repo, *args, when=None):
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    if when:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = when
    subprocess.run(("git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                    "-c", "commit.gpgsign=false") + args, check=True, capture_output=True, env=env)


@pytest.fixture
def store(tmp_path, fake_pdftotext):
    """A small captures branch: six pointers pushed at 9 am on 1 Dec 2026, then taken in."""
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    repo = tmp_path / "store"
    (repo / "inbox").mkdir(parents=True)
    (repo / "inbox" / ".gitkeep").write_text("")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "start", when="2026-11-30T12:00:00-08:00")
    for i, stem in enumerate(MORNING):
        pointer = {"name": stem + ".pdf", "pdf_url": "https://storage.googleapis.com/some-bucket/%s.pdf" % stem}
        (repo / "inbox" / (stem + ".json")).write_text(json.dumps(pointer))
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "capture: " + stem, when="2026-12-01T09:01:%02d-08:00" % (10 + i))

    def take_in(when):
        ingest.ingest_inbox(str(repo / "inbox"), str(repo / "data"), str(repo / "output"), log=lambda *_: None,
                            fetch=lambda url: fake_pdf(MORNING[url.rsplit("/", 1)[-1][:-4]]))
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "Update captures, table and AUTO workbook", when=when)

    return repo, take_in


def run_check(repo, capsys, *args):
    status = daily_check.main(["--repo", str(repo), "--ref", "HEAD", "--no-fetch"] + list(args))
    return status, capsys.readouterr().out


def test_the_check_reads_a_branch_through_git(store, capsys):
    store, take_in = store
    take_in("2026-12-01T09:03:00-08:00")
    status, out = run_check(store, capsys, "--date", "2026-12-01", "--now", "2026-12-01T09:45")
    assert status == 1
    assert "inbox: nothing waiting, nothing failed" in out
    assert "captures: 6 of 7 due are there" in out                      # these fixtures have no coastal waters page
    assert "09:00:14  NOAA_Forecast                  reached GitHub 09:01:13" in out
    assert "table row: D=15  E=SW  F=11  G=11  I=-  J=-  K=-  N=-  O=21.4  P=SW  Q=7.9  R=22  S=-  T=YES" in out
    assert "2026-11-30\n  not checked: before the first capture of the season (2026-12-01)" in out
    look = out[out.index("RESULT: LOOK"):]
    assert "no NOAA_coastal_waters_forecast capture between 8:30 and 10:30; nothing reached GitHub" in look
    assert "2026-12-01: empty in the table row: I, J, K, N" in look      # the pages are from another day
    assert "the AUTO workbook" not in look                              # the workbook agrees with the table
    assert "Fishable_Days_La_Push.2026.2027.AUTO.xlsx" in out and "Dropbox content hash " in out


def test_the_check_sees_what_was_left_waiting_and_what_failed(store, capsys):
    store, take_in = store
    status, out = run_check(store, capsys, "--date", "2026-12-01", "--now", "2026-12-01T09:45", "--days", "1")
    assert status == 1                                                  # nothing has been taken in
    assert "still waiting in inbox/: 2026-12-01_090014_NOAA_Forecast, pushed 2026-12-01 09:01" in out
    assert "2026-12-01_090014_NOAA_Forecast reached GitHub at 09:01:13 but there is no record of it" in out
    assert "2026-12-01: the table has no row for this day" in out

    bad = store / "inbox" / "2026-12-01_090500_DI_Station.json"
    bad.write_text(json.dumps({"name": "2026-12-01_090500_DI_Station.pdf", "pdf_url": "https://example.com/x.pdf"}))
    git(store, "add", "-A")
    git(store, "commit", "-q", "-m", "capture: 2026-12-01_090500_DI_Station", when="2026-12-01T09:05:30-08:00")
    take_in("2026-12-01T09:06:00-08:00")
    status, out = run_check(store, capsys, "--date", "2026-12-01", "--now", "2026-12-01T09:45", "--days", "1")
    assert status == 1 and "still waiting" not in out
    assert "could not be taken in: 2026-12-01_090500_DI_Station (" in out


def test_the_day_before_is_compared_with_that_morning(store, capsys):
    store, take_in = store
    take_in("2026-12-01T09:03:00-08:00")
    status, out = run_check(store, capsys, "--date", "2026-12-02", "--now", "2026-12-02T08:00")
    assert "2026-12-02\n  no capture is due yet" in out
    assert "since 10:00 that morning: no change in the row" in out
    look = out[out.index("RESULT: LOOK"):]
    assert "2026-12-01: still empty in the table row: I, J, K, N" in look
    assert "no Quillayute_River_Bar_Report capture between 10:30 and 12:30" in look     # the 11 am report
    assert "flag:" not in look                                          # the row's flags were there that morning


def test_a_repository_without_the_branch_cannot_be_checked(tmp_path, capsys):
    if not shutil.which("git"):
        pytest.skip("git is not installed")
    git(tmp_path, "init", "-q")
    assert daily_check.main(["--repo", str(tmp_path), "--ref", "HEAD", "--no-fetch"]) == 2
    assert "The check could not run" in capsys.readouterr().err
