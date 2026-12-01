"""The AUTO workbook built from code: same positions as the official table, nothing a person fills in."""

import copy
import re
from pathlib import Path

from conftest import DAY_FILES, DAY_NOTE, LIGHT_WIND_BAR, package_names, package_text, record, records
from openpyxl import load_workbook

from fishable_days import layout, review, table


def build(tmp_path, season="2025-26", rows=None, name="auto.xlsx"):
    path = str(tmp_path / name)
    rows = table.build_table(records(DAY_FILES)) if rows is None else rows
    layout.write_auto_workbook(path, season, rows)
    return path


def test_positions_match_the_official_table(tmp_path):
    path = build(tmp_path)
    wb = load_workbook(path)
    assert wb.sheetnames == ["LaPush", "Review"]
    ws = wb["LaPush"]
    assert ws["A1"].value == "FISHABLE DAYS - LA PUSH 2025-26 (AUTO)"
    assert (ws["D10"].value, ws["I10"].value, ws["O10"].value, ws["R10"].value, ws["T10"].value) == (
        "NOAA FORECAST", "USCG QUILLAYUTE BAR REPORT", "CAPE ELIZABETH BUOY", "DI STATION", "BOGACHIEL")
    assert (ws["A12"].value, ws["B12"].value, ws["C12"].value, ws["H12"].value, ws["N13"].value) == (
        "MONTH", "DAY", "FISHABLE", "COMB", "RESTRICTIONS")
    assert (ws["A15"].value, ws["B15"].value) == ("Dec.", 1)
    assert (ws["A45"].value, ws["B45"].value, ws["A46"].value, ws["B46"].value) == ("Dec.", 31, "Jan.", 1)
    assert (ws["A107"].value, ws["B107"].value) == ("Mar.", 3)
    assert ws["A108"].value is None
    assert ws.freeze_panes == "A14"
    # Dec 10 is row 24: the weather columns hold the automatic values
    got = {c: ws["%s24" % c].value for c in table.COLUMNS}
    assert got == {"D": 15, "E": "SW", "F": 11, "G": 11, "I": 5, "J": "S", "K": 10, "N": "RESTRICTED",
                   "O": 21.4, "P": "SW", "Q": 7.9, "R": 22, "S": None, "T": "YES"}


def test_a_leap_year_season_has_one_more_row(tmp_path):
    ws = load_workbook(build(tmp_path, season="2027-28", rows=[]))["LaPush"]
    assert ws["A1"].value == "FISHABLE DAYS - LA PUSH 2027-28 (AUTO)"
    assert (ws["A105"].value, ws["B105"].value) == ("Feb.", 29)
    assert (ws["A108"].value, ws["B108"].value) == ("Mar.", 3)
    assert len(layout.season_days("2027-28")) == 94 and len(layout.season_days("2025-26")) == 93


def test_table_grows_when_captures_run_past_march_3(tmp_path):
    rows = copy.deepcopy(table.build_table(records(DAY_FILES)))
    rows[0]["date"] = "2026-03-10"
    ws = load_workbook(build(tmp_path, rows=rows))["LaPush"]
    assert (ws["A114"].value, ws["B114"].value, ws["D114"].value) == ("Mar.", 10, 15)


def test_columns_a_person_fills_stay_empty_and_say_so(tmp_path):
    ws = load_workbook(build(tmp_path))["LaPush"]
    for r in range(15, 108):
        for col in ("C", "L", "U", "V"):
            assert ws["%s%d" % (col, r)].value is None
    top = " ".join(str(ws.cell(r, 1).value) for r in range(3, 9))
    assert "Columns C (FISHABLE), U and V (crab landings) are filled by a person in the official table" in top
    assert ws["C13"].value == "(by a person)" and ws["U12"].value == "(by a person)"
    # no helper columns or totals that count FISHABLE days
    assert ws.max_column == 22 and ws.max_row == 107


def test_formulas_and_their_stored_results(tmp_path):
    path = build(tmp_path)
    ws, values = load_workbook(path)["LaPush"], load_workbook(path, data_only=True)["LaPush"]
    for r in (15, 24, 107):
        assert ws["H%d" % r].value == "=F%d+G%d" % (r, r) and ws["M%d" % r].value == "=K%d+L%d" % (r, r)
    assert (values["H24"].value, values["M24"].value, values["H15"].value) == (22, 10, 0)
    formulas = [c.coordinate for row in ws.iter_rows() for c in row if c.data_type == "f"]
    assert len(formulas) == 2 * 93 and {f[0] for f in formulas} == {"H", "M"}
    assert not re.search(r"<v\s*/>|<v>\s*</v>", package_text(path, "xl/worksheets/sheet1.xml"))


def test_restriction_fill_and_note(tmp_path):
    path = build(tmp_path)
    n = load_workbook(path)["LaPush"]["N24"]
    assert n.fill.fgColor.rgb == "FFFFFF00"
    assert n.comment.text == "Automatic, from the bar report:\n" + DAY_NOTE
    assert 'rFont val="Arial"' in package_text(path, "xl/comments/comment1.xml")
    rows = copy.deepcopy(table.build_table(records(DAY_FILES)))
    rows[0]["values"]["N"], rows[0]["N_comment"] = "NO RESTRICTIONS", None
    n = load_workbook(build(tmp_path, rows=rows, name="b.xlsx"))["LaPush"]["N24"]
    assert n.fill.fgColor.rgb == "FF92D050" and n.comment is None


def test_light_and_variable_is_written_in_i_with_i_and_j_merged(tmp_path):
    from datetime import datetime, timezone
    rec = record(LIGHT_WIND_BAR, created=datetime(2025, 12, 1, 17, 0, 18, tzinfo=timezone.utc))
    ws = load_workbook(build(tmp_path, rows=table.build_table([rec])))["LaPush"]
    assert ws["I15"].value == "LIGHT/VARIABLE"
    assert "I15:J15" in [str(m) for m in ws.merged_cells.ranges]
    assert "I24:J24" not in [str(m) for m in ws.merged_cells.ranges]


def test_everything_is_arial(tmp_path):
    wb = load_workbook(build(tmp_path))
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if c.value is not None:
                    assert c.font.name == "Arial", (ws.title, c.coordinate)


def test_review_sheet_has_no_columns_for_the_checker(tmp_path):
    rv = load_workbook(build(tmp_path))["Review"]
    head = review._header_row(rv)
    labels = [c.value for c in rv[head]]
    assert not set(review.HUMAN_COLUMNS) & set(labels)
    assert not [x for x in labels if str(x).startswith("Hand values kept")]
    assert len([x for x in labels if str(x).startswith("AID ONLY, not a determination.")]) == 3
    top = " ".join(str(rv.cell(r, 1).value) for r in range(1, head))
    assert "Checks are recorded in the official table, not here" in top
    assert "aids, not determinations" in top
    lines = [r for r in rv.iter_rows(min_row=head + 1) if r[0].value]
    assert len(lines) == 93
    dec10 = {labels[i]: c.value for i, c in enumerate(lines[9])}
    assert dec10["Table row"] == 24 and dec10["Forecast file"] == "20251210_090025 AM_NOAA_Forecast.pdf"
    assert dec10["Bar report page time (observed)"] == "2025-12-10 07:46\n2025-12-10 09:00"


def test_nothing_from_the_official_workbook_is_in_the_file(tmp_path):
    path = build(tmp_path)
    names = package_names(path)
    assert not [n for n in names if n.startswith("xl/drawings/drawing")]     # no text box
    everything = " ".join(package_text(path, n) for n in names if n.endswith((".xml", ".rels", ".vml")))
    for word in ("CRITERIA", "Harvest Management Agreement", "500 pounds", "_auto"):
        assert word not in everything, word
    assert "<dc:creator>fishable_days</dc:creator>" in everything.replace(' xmlns:dc="http://purl.org/dc/elements/1.1/"', "")


def test_same_captures_give_the_same_bytes(tmp_path):
    a, b = build(tmp_path, name="a.xlsx"), build(tmp_path, name="b.xlsx")
    assert Path(a).read_bytes() == Path(b).read_bytes()
    rows = copy.deepcopy(table.build_table(records(DAY_FILES)))
    rows[0]["values"]["D"] = 20
    assert Path(build(tmp_path, rows=rows, name="c.xlsx")).read_bytes() != Path(a).read_bytes()


def test_file_name_carries_the_season_with_dots():
    assert layout.auto_workbook_name("2026-27") == "Fishable_Days_La_Push.2026.2027.AUTO.xlsx"
    assert layout.auto_workbook_name("1999-00") == "Fishable_Days_La_Push.1999.2000.AUTO.xlsx"
