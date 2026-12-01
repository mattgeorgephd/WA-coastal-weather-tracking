"""The in-place updater: only its own cells, human edits win, Review notes survive,
the text box survives, formulas get stored results."""

import copy
import re
from datetime import date

import pytest
from conftest import (CRITERIA_TEXT, DAY, DAY_FILES, DAY_NOTE, DAY_VALUES, PERSON_DAY, PERSON_VALUES,
                      make_table_workbook, package_names, package_text, records)
from openpyxl import load_workbook

from fishable_days import layout, review, table, workbook

OWNED = set(workbook.OWNED)


def day_rows(**changes):
    """Table rows for the fixture day, optionally with some automatic values replaced."""
    rows = copy.deepcopy(table.build_table(records(DAY_FILES)))
    note = changes.pop("N_comment", None)
    rows[0]["values"].update(changes)
    if note is not None:
        rows[0]["N_comment"] = note or None
    return rows


def fill(color):
    return color.fgColor.rgb if color.fill_type == "solid" else None


def cells(path, sheet="LaPush"):
    """{coordinate: (value, font, border, alignment, number format, fill colour)} for every cell of a sheet."""
    ws = load_workbook(path)[sheet]
    out = {}
    for row in ws.iter_rows():
        for c in row:
            out[c.coordinate] = (c.value, c.font.name, c.font.sz, c.font.b, c.border.left.style, c.border.right.style,
                                 c.border.bottom.style, c.alignment.horizontal, c.number_format, fill(c.fill))
    return out


@pytest.fixture
def book(tmp_path):
    src = tmp_path / "table.xlsx"
    where = make_table_workbook(str(src))
    return {"src": str(src), "out": str(tmp_path / "out.xlsx"), "out2": str(tmp_path / "out2.xlsx"),
            "row": where[DAY], "where": where, "dir": tmp_path}


def test_fills_the_days_weather_cells(book):
    report = workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    ws = load_workbook(book["out"])["LaPush"]
    r = book["row"]
    assert r == 24  # Dec 10 when Dec 1 is on row 15
    got = {col: ws["%s%d" % (col, r)].value for col in workbook.OWNED}
    assert got == DAY_VALUES
    assert report["changed"] and report["dates_with_values"] == 1 and report["dates_in_sheet"] == 40
    assert set(w for w in report["written"] if " " not in w) == {"%s%d" % (c, r) for c, v in DAY_VALUES.items() if v is not None}


def test_writes_nothing_outside_its_own_cells(book):
    before = cells(book["src"])
    workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    after = cells(book["out"])
    r = book["row"]
    assert set(before) == set(after)
    for coord, was in before.items():
        col, row = coord.rstrip("0123456789"), int(coord.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        if row == r and col in OWNED:
            # value may change; font, border, alignment and number format may not
            assert after[coord][1:9] == was[1:9], coord
            if col != "N":
                assert after[coord][9] == was[9], coord
        else:
            assert after[coord] == was, coord
    # C, H, L, M, U, V, W and X of the filled row are exactly as they were
    for col in "CHLMUVWX":
        assert after["%s%d" % (col, r)] == before["%s%d" % (col, r)]


def test_hand_filled_row_is_left_alone_and_reported(book):
    # one row holds a person's entries; give the pipeline different values for that date
    rows = day_rows()
    rows[0]["date"] = PERSON_DAY
    r = book["where"][PERSON_DAY]
    report = workbook.update_workbook(book["src"], book["out"], rows, season="2025-26")
    ws = load_workbook(book["out"])["LaPush"]
    assert {c: ws["%s%d" % (c, r)].value for c in PERSON_VALUES} == PERSON_VALUES
    assert ws["C%d" % r].value == "YES" and ws["U%d" % r].value == 2 and ws["V%d" % r].value == 1200
    assert "D: table has 12, automatic value is 15" in report["kept"][PERSON_DAY]
    assert "N: table has NO RESTRICTIONS, automatic value is RESTRICTED" in report["kept"][PERSON_DAY]
    assert not ws["N%d" % r].comment  # no note is added to a person's cell
    assert fill(ws["N%d" % r].fill) == "FFCCCCFF"
    # the empty S cell is not "kept": there was nothing to keep and nothing to write
    assert not [k for k in report["kept"][PERSON_DAY] if k.startswith("S:")]
    assert report["written"] == []
    rv = load_workbook(book["out"])["Review"]
    kept_col = [c.column for c in rv[review._header_row(rv)] if str(c.value).startswith("Hand values kept")][0]
    line = [x for x in rv.iter_rows(min_row=review._header_row(rv) + 1)
            if x[0].value and x[0].value.date() == date.fromisoformat(PERSON_DAY)][0]
    assert "D: table has 12, automatic value is 15" in line[kept_col - 1].value


def test_human_edit_wins_on_later_runs(book):
    workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    wb = load_workbook(book["out"])
    r = book["row"]
    wb["LaPush"]["D%d" % r] = 77          # a person corrects the forecast wind
    wb["LaPush"]["K%d" % r] = None        # and clears the bar height
    wb.save(book["out"])
    report = workbook.update_workbook(book["out"], book["out2"], day_rows(D=20, E="W", K=12), season="2025-26")
    ws = load_workbook(book["out2"])["LaPush"]
    assert ws["D%d" % r].value == 77                      # the person's value stays
    assert ws["E%d" % r].value == "W"                     # an untouched automatic value follows the new reading
    assert ws["K%d" % r].value == 12                      # an emptied cell is filled again
    assert report["kept"][DAY] == ["D: table has 77, automatic value is 20"]
    assert set(w for w in report["written"]) == {"E%d" % r, "K%d" % r}
    # and it keeps winning
    report = workbook.update_workbook(book["out2"], book["out"], day_rows(D=25, E="W", K=12), season="2025-26")
    assert load_workbook(book["out"])["LaPush"]["D%d" % r].value == 77
    assert report["written"] == [] and report["kept"][DAY] == ["D: table has 77, automatic value is 25"]


def test_value_typed_by_a_person_that_equals_the_automatic_one_is_still_theirs(book):
    wb = load_workbook(book["src"])
    r = book["row"]
    wb["LaPush"]["D%d" % r] = 15
    wb.save(book["src"])
    report = workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    assert DAY not in report["kept"] and "D%d" % r not in report["written"]
    report = workbook.update_workbook(book["out"], book["out2"], day_rows(D=30), season="2025-26")
    assert load_workbook(book["out2"])["LaPush"]["D%d" % r].value == 15
    assert report["kept"][DAY] == ["D: table has 15, automatic value is 30"]


def test_automatic_value_is_not_erased_when_a_later_run_has_none(book):
    workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    report = workbook.update_workbook(book["out"], book["out2"], day_rows(O=None, P=None, Q=None), season="2025-26")
    ws = load_workbook(book["out2"])["LaPush"]
    r = book["row"]
    assert (ws["O%d" % r].value, ws["P%d" % r].value, ws["Q%d" % r].value) == (21.4, "SW", 7.9)
    assert "O: this run has no automatic value, the cell keeps 21.4 from an earlier run" in report["kept"][DAY]


def test_second_run_with_the_same_captures_changes_nothing(book):
    workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    report = workbook.update_workbook(book["out"], book["out2"], day_rows(), season="2025-26")
    assert report["written"] == [] and report["changed"] is False
    assert cells(book["out"]) == cells(book["out2"])
    assert review.snapshot(load_workbook(book["out"])["Review"]) == review.snapshot(load_workbook(book["out2"])["Review"])


def test_restrictions_follow_the_technicians_convention(book):
    workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    r = book["row"]
    n = load_workbook(book["out"])["LaPush"]["N%d" % r]
    assert n.value == "RESTRICTED" and fill(n.fill) == layout.FILL_RESTRICTED == "FFFFFF00"
    assert n.comment.text == "Automatic, from the bar report:\n" + DAY_NOTE
    assert 'rFont val="Arial"' in package_text(book["out"], "xl/comments/comment1.xml")
    # later the bar report says no restrictions: green, and the pipeline's own note goes
    workbook.update_workbook(book["out"], book["out2"], day_rows(N="NO RESTRICTIONS", N_comment=""), season="2025-26")
    n = load_workbook(book["out2"])["LaPush"]["N%d" % r]
    assert n.value == "NO RESTRICTIONS" and fill(n.fill) == layout.FILL_NO_RESTRICTIONS == "FF92D050"
    assert n.comment is None


def test_note_changed_by_a_person_is_kept(book):
    workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    wb = load_workbook(book["out"])
    r = book["row"]
    wb["LaPush"]["N%d" % r].comment.text = "Checked with the station by phone."
    wb.save(book["out"])
    report = workbook.update_workbook(book["out"], book["out2"], day_rows(N_comment="Recreational:ALL / Uninspected Passenger Vessels:ALL"),
                                      season="2025-26")
    assert load_workbook(book["out2"])["LaPush"]["N%d" % r].comment.text == "Checked with the station by phone."
    assert "N: the cell note was written by hand and is kept" in report["kept"][DAY]


def test_light_and_variable_merges_i_and_j_and_a_number_unmerges_them(book):
    r = book["row"]
    pair = "I%d:J%d" % (r, r)
    before = cells(book["src"])
    workbook.update_workbook(book["src"], book["out"], day_rows(I="LIGHT/VARIABLE", J=None), season="2025-26")
    ws = load_workbook(book["out"])["LaPush"]
    assert ws["I%d" % r].value == "LIGHT/VARIABLE" and pair in [str(m) for m in ws.merged_cells.ranges]
    assert re.search(r'<mergeCell ref="%s"\s*/>' % pair, package_text(book["out"], "xl/worksheets/sheet1.xml"))
    # the 11 am report gives a wind: back to two cells, J with the look it had
    workbook.update_workbook(book["out"], book["out2"], day_rows(I=10, J="NW"), season="2025-26")
    ws = load_workbook(book["out2"])["LaPush"]
    assert (ws["I%d" % r].value, ws["J%d" % r].value) == (10, "NW")
    assert pair not in [str(m) for m in ws.merged_cells.ranges]
    after = cells(book["out2"])
    assert after["J%d" % r][1:] == before["J%d" % r][1:] and after["I%d" % r][1:] == before["I%d" % r][1:]


def test_a_persons_direction_stops_the_merge(book):
    wb = load_workbook(book["src"])
    r = book["row"]
    wb["LaPush"]["J%d" % r] = "E"
    wb.save(book["src"])
    report = workbook.update_workbook(book["src"], book["out"], day_rows(I="LIGHT/VARIABLE", J=None), season="2025-26")
    ws = load_workbook(book["out"])["LaPush"]
    assert ws["I%d" % r].value == "LIGHT/VARIABLE" and ws["J%d" % r].value == "E"
    assert not ws.merged_cells.ranges
    assert "J: table has E, so I and J were not merged" in report["kept"][DAY]


def test_review_sheet_lists_sources_values_flags_and_aids(book):
    rows = day_rows()
    rows[0]["flags"] = ["missing capture: no buoy capture"]
    workbook.update_workbook(book["src"], book["out"], rows, season="2025-26")
    wb = load_workbook(book["out"])
    assert wb.sheetnames == ["LaPush", "Review", "_auto"]
    assert wb["_auto"].sheet_state == "hidden" and wb["Review"].sheet_state == "visible"
    rv = wb["Review"]
    head = review._header_row(rv)
    labels = [c.value for c in rv[head]]
    for name in ("Date", "Flags: what to look at", "Checked by", "Checked on", "Notes", "Auto D\nforecast wind (kt)",
                 "Auto N note\n(restriction text)", "Forecast file", "Forecast captured", "Forecast page time (issued)",
                 "Bar report file", "Bar report page time (observed)", "River page time (observed)"):
        assert name in labels, name
    aid_labels = [x for x in labels if x.startswith("AID ONLY, not a determination.")]
    assert len(aid_labels) == 3
    line = {labels[i]: c.value for i, c in enumerate(
        [r for r in rv.iter_rows(min_row=head + 1) if r[0].value.date() == date(2025, 12, 10)][0])}
    assert line["Table row"] == book["row"] and line["Day"] == "Wed"
    assert line["Flags: what to look at"] == "missing capture: no buoy capture"
    assert line["Auto D\nforecast wind (kt)"] == 15 and line["Auto T\nriver at flood"] == "YES"
    assert line["Forecast file"] == "20251210_090025 AM_NOAA_Forecast.pdf"
    assert line["Forecast captured"] == "09:00:25" and line["Forecast page time (issued)"] == "issued 205 AM PST Wed Dec 10 2025"
    assert line["Bar report captured"] == "09:00:16\n11:00:12"
    # river at flood, so none of the three is met; the row a person filled in meets all three
    assert [line[x] for x in aid_labels] == ["not met", "not met", "not met"]
    person = {labels[i]: c.value for i, c in enumerate(
        [r for r in rv.iter_rows(min_row=head + 1) if r[0].value.date() == date.fromisoformat(PERSON_DAY)][0])}
    assert [person[x] for x in aid_labels] == ["met", "met", "met"]
    assert person["Auto D\nforecast wind (kt)"] is None      # nothing automatic for that day
    assert len([r for r in rv.iter_rows(min_row=head + 1) if r[0].value]) == 40  # one row per date
    top = " ".join(str(rv.cell(r, 1).value) for r in range(1, head))
    assert "aids, not determinations" in top and "decided by a person" in top
    for row in rv.iter_rows():
        for c in row:
            if c.value is not None:
                assert c.font.name == "Arial", c.coordinate


def test_aids_use_fishable_by_criteria():
    assert review.aids({"F": 12, "D": 25, "K": 13, "I": "LIGHT/VARIABLE", "Q": 4.9, "O": 26, "T": "NO"}) == [True, False, False]
    assert review.aids({"F": 6, "D": 5, "K": 4, "I": "LIGHT/VARIABLE", "Q": 4, "O": 3, "T": "YES"}) == [False, False, False]
    assert review.aids({"F": 6, "D": 5, "T": "NO"}) == [True, None, None]
    # text where a number belongs is "no answer", never a guess
    assert review.aids({"F": "6-8", "D": 5, "K": 4, "I": "strong", "Q": 4, "O": 3, "T": "maybe"}) == [None, None, None]


def test_checkers_columns_survive_later_runs(book):
    workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    wb = load_workbook(book["out"])
    rv = wb["Review"]
    head = review._header_row(rv)
    col = {c.value: c.column for c in rv[head]}
    line = [r for r in rv.iter_rows(min_row=head + 1) if r[0].value.date() == date(2025, 12, 10)][0][0].row
    rv.cell(line, col["Checked by"], "AB")
    rv.cell(line, col["Checked on"], date(2025, 12, 11)).number_format = "d-mmm-yy"
    rv.cell(line, col["Notes"], "bar height read as 10, PDF agrees")
    other = [r for r in rv.iter_rows(min_row=head + 1) if r[0].value.date() == date(2025, 12, 25)][0][0].row
    rv.cell(other, col["Notes"], "no captures, holiday")
    wb.save(book["out"])
    # a later run with different readings and one more flag
    rows = day_rows(D=20)
    rows[0]["flags"] = ["missing capture: no buoy capture"]
    workbook.update_workbook(book["out"], book["out2"], rows, season="2025-26")
    workbook.update_workbook(book["out2"], book["out"], rows, season="2025-26")
    rv = load_workbook(book["out"])["Review"]
    head = review._header_row(rv)
    col = {c.value: c.column for c in rv[head]}
    by_date = {r[0].value.date(): r[0].row for r in rv.iter_rows(min_row=head + 1) if r[0].value}
    line = by_date[date(2025, 12, 10)]
    assert rv.cell(line, col["Checked by"]).value == "AB"
    assert rv.cell(line, col["Checked on"]).value.date() == date(2025, 12, 11)
    assert rv.cell(line, col["Checked on"]).number_format == "d-mmm-yy"
    assert rv.cell(line, col["Notes"]).value == "bar height read as 10, PDF agrees"
    assert rv.cell(by_date[date(2025, 12, 25)], col["Notes"]).value == "no captures, holiday"
    assert rv.cell(line, col["Auto D\nforecast wind (kt)"]).value == 20  # the rest of the row was refreshed
    assert rv.cell(line, col["Flags: what to look at"]).value == "missing capture: no buoy capture"


def test_text_box_survives(book):
    assert CRITERIA_TEXT in package_text(book["src"], "xl/drawings/drawing1.xml")
    # openpyxl alone loses it
    plain = str(book["dir"] / "plain.xlsx")
    load_workbook(book["src"]).save(plain)
    assert "xl/drawings/drawing1.xml" not in package_names(plain)
    # the updater puts it back, on the first run and on every later one
    report = workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    assert report["drawing"] == "kept (xl/drawings/drawing1.xml)"
    workbook.update_workbook(book["out"], book["out2"], day_rows(D=20), season="2025-26")
    for path in (book["out"], book["out2"]):
        assert CRITERIA_TEXT in package_text(path, "xl/drawings/drawing1.xml")
        sheet = package_text(path, "xl/worksheets/sheet1.xml")
        assert sheet.count("<drawing ") == 1
        assert sheet.index("<drawing ") < sheet.index("<legacyDrawing")   # the order the file format requires
        assert "drawings/drawing1.xml" in package_text(path, "xl/worksheets/_rels/sheet1.xml.rels")
        assert 'PartName="/xl/drawings/drawing1.xml"' in package_text(path, "[Content_Types].xml")
        load_workbook(path)  # still a workbook openpyxl can read


def test_workbook_without_a_text_box_is_fine(tmp_path):
    src, out = str(tmp_path / "t.xlsx"), str(tmp_path / "o.xlsx")
    make_table_workbook(src, text_box=False)
    report = workbook.update_workbook(src, out, day_rows(), season="2025-26")
    assert report["drawing"] == "the sheet has no drawing to keep"
    assert "<drawing " not in package_text(out, "xl/worksheets/sheet1.xml")


def test_formulas_keep_their_text_and_get_stored_results(book):
    workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    r = book["row"]
    formulas = load_workbook(book["out"])["LaPush"]
    values = load_workbook(book["out"], data_only=True)["LaPush"]
    assert formulas["H%d" % r].value == "=F%d+G%d" % (r, r) and values["H%d" % r].value == 22
    assert formulas["M%d" % r].value == "=K%d+L%d" % (r, r) and values["M%d" % r].value == 10
    p = book["where"][PERSON_DAY]
    assert values["H%d" % p].value == 5 and values["M%d" % p].value == 3   # the row a person filled in
    assert values["H16"].value == 0                                         # an empty row
    assert formulas["W%d" % p].value == '=IF(C%d="YES",1,0)' % p and values["W%d" % p].value == 1 and values["W16"].value == 0
    assert values["X%d" % p].value == 1 and values["X16"].value == 0
    # day numbers written as formulas (=B46+1 ...) and the totals
    assert formulas["B47"].value == "=B46+1" and values["B47"].value == 2 and values["B54"].value == 9
    assert values["W57"].value == 1 and values["C57"].value == 1 and values["U57"].value == 2
    sheet = package_text(book["out"], "xl/worksheets/sheet1.xml")
    assert "<f>F%d+G%d</f><v>22</v>" % (r, r) in sheet
    assert not re.search(r"<v\s*/>|<v>\s*</v>", sheet)        # no formula is left without a result
    assert workbook.update_workbook(book["out"], book["out2"], day_rows(F=12), season="2025-26")["formulas_cached"] > 100
    assert load_workbook(book["out2"], data_only=True)["LaPush"]["H%d" % r].value == 23


def test_dates_are_found_by_reading_the_sheet_not_by_row_number(tmp_path):
    src, out = str(tmp_path / "t.xlsx"), str(tmp_path / "o.xlsx")
    where = make_table_workbook(src, first_row=19)
    wb = load_workbook(src)
    assert workbook.read_season(wb["LaPush"]) == "2025-26"
    found, warnings = workbook.date_rows(wb["LaPush"], "2025-26")
    assert found == where and warnings == []
    assert found["2025-12-10"] == 28 and found["2026-01-05"] == 54   # Jan 5's day number is a formula
    workbook.update_workbook(src, out, day_rows(), season="2025-26")
    ws = load_workbook(out)["LaPush"]
    assert ws["D28"].value == 15 and ws["D24"].value is None


def test_season_must_agree_with_the_title(book):
    with pytest.raises(workbook.WorkbookError) as err:
        workbook.update_workbook(book["src"], book["out"], day_rows(), season="2026-27")
    assert "2025-26" in str(err.value) and "2026-27" in str(err.value)
    # with no season asked for, the title decides
    assert workbook.update_workbook(book["src"], book["out"], day_rows())["season"] == "2025-26"


def test_dates_without_a_row_are_reported_not_written(book):
    rows = day_rows()
    rows[0]["date"] = "2026-02-20"   # the test table ends on Jan 9
    report = workbook.update_workbook(book["src"], book["out"], rows, season="2025-26")
    assert report["not_in_sheet"] == ["2026-02-20"] and report["written"] == []


def test_wrong_workbook_is_refused(tmp_path):
    from openpyxl import Workbook
    path = str(tmp_path / "other.xlsx")
    wb = Workbook()
    wb.active["A1"] = "something else"
    wb.save(path)
    with pytest.raises(workbook.WorkbookError):
        workbook.update_workbook(path, str(tmp_path / "o.xlsx"), day_rows(), season="2025-26")


def test_updating_in_place_works(book):
    report = workbook.update_workbook(book["src"], book["src"], day_rows(), season="2025-26")
    assert report["out"] == book["src"]
    assert load_workbook(book["src"])["LaPush"]["D%d" % book["row"]].value == 15
    assert CRITERIA_TEXT in package_text(book["src"], "xl/drawings/drawing1.xml")
    assert [p.name for p in book["dir"].iterdir() if p.name.startswith(".")] == []  # no temporary file left behind


def test_a_persons_own_sheet_named_review_is_never_replaced(book):
    wb = load_workbook(book["src"])
    wb.create_sheet("Review")["A1"] = "my own review notes"
    wb.save(book["src"])
    with pytest.raises(workbook.WorkbookError) as err:
        workbook.update_workbook(book["src"], book["out"], day_rows(), season="2025-26")
    assert "did not make" in str(err.value)
    assert not (book["dir"] / "out.xlsx").exists()


def test_only_xlsx_is_accepted(tmp_path):
    with pytest.raises(workbook.WorkbookError):
        workbook.update_workbook(str(tmp_path / "table.xlsm"), str(tmp_path / "o.xlsx"), day_rows(), season="2025-26")
