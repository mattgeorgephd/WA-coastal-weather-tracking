"""The small formula evaluator used to store results next to formulas."""

import pytest

from fishable_days.formulas import Evaluator, ExcelError, Unsupported, number_text


def evaluator(cells):
    grid = {}
    for coord, value in cells.items():
        col = ord(coord[0]) - 64
        grid[(int(coord[1:]), col)] = value
    return Evaluator(lambda sheet, row, col: grid.get((row, col)))


@pytest.mark.parametrize("formula, expected", [
    ("=F2+G2", 13), ("=K2+L2", 3), ('=IF(C2="YES",1,0)', 1), ("=IF(U2 = 0,0,1)", 0),
    ("=B1+1", 2), ("=SUM(F2:G3)", 24), ("=W2", 1), ('=IF(C3="YES",1,0)', 0),
    ("=1+2*3", 7), ("=(1+2)*3", 9), ("=-2^2", 4), ("=10/4", 2.5), ("=50%", 0.5),
    ('="a"&"b"&1', "ab1"), ("=3>2", True), ('="abc"="ABC"', True), ("=MAX(F2:G3)-MIN(F2:G3)", 7),
    ("=COUNT(F2:G3)", 4), ("=COUNTA(C2:C4)", 2), ('=COUNTIF(C2:C4,"YES")', 1), ("=AVERAGE(F2:F3)", 5.0),
    ("=ROUND(2.5,0)", 3), ("=ABS(-3)", 3), ("=AND(TRUE,F2>1)", True), ("=OR(FALSE,F2>100)", False),
    ("=NOT(TRUE)", False), ("=ISBLANK(L2)", True), ("=ISNUMBER(F2)", True), ('=IFERROR(1/0,"x")', "x"),
    ("=IF(1,,5)", 0), ("=IF(0,1)", False),
])
def test_formulas_of_the_kind_found_in_the_table(formula, expected):
    # the shapes of the table's formulas, on invented numbers
    ev = evaluator({"B1": 1, "C2": "YES", "C3": "NO", "F2": 8, "G2": 5, "F3": 2, "G3": 9,
                    "K2": 3, "W2": '=IF(C2="YES",1,0)'})
    value = ev.formula(formula)
    assert value == expected and type(value) is type(expected)


def test_blank_cells_and_text_follow_excel():
    ev = evaluator({"A1": "text", "A2": None, "A3": "5"})
    assert ev.formula("=A2+1") == 1                       # blank counts as zero
    assert ev.formula("=A3+1") == 6                       # text that is a number is used as one
    assert ev.formula("=A1+1") == ExcelError("#VALUE!")
    assert ev.formula("=1/A2") == ExcelError("#DIV/0!")
    assert ev.formula("=SUM(A1:A3)") == 0                 # SUM skips text in a range
    assert ev.formula('=A2=""') is True and ev.formula("=A2=0") is True
    assert ev.formula('=A1>5') is True                    # text sorts after numbers


def test_formula_cells_are_followed_and_loops_are_refused():
    ev = evaluator({"A1": "=A2+1", "A2": "=A3*2", "A3": 4, "B1": "=B2", "B2": "=B1"})
    assert ev.cell(None, 1, 1) == 9
    with pytest.raises(Unsupported):
        ev.cell(None, 1, 2)


def test_untaken_branch_is_not_evaluated():
    ev = evaluator({"A1": 0})
    assert ev.formula("=IF(A1=0,7,1/0)") == 7
    assert ev.formula("=IF(A1=0,7,XLOOKUP(1,2,3))") == 7


@pytest.mark.parametrize("formula", ["=XLOOKUP(1,A1:A3,B1:B3)", "=A1:A3", "=SUM(A1:A3", "=Foo", "=1 +* 2", "={1,2}"])
def test_what_is_not_supported_says_so(formula):
    with pytest.raises(Unsupported):
        evaluator({"A1": 1}).formula(formula)


def test_other_sheets_can_be_referenced():
    grids = {"One": {(1, 1): 21}, "Two words": {(1, 1): "='One'!A1*2"}}
    ev = Evaluator(lambda sheet, row, col: grids[sheet].get((row, col)), default_sheet="Two words")
    assert ev.cell("Two words", 1, 1) == 42
    assert ev.formula("=One!A1+'Two words'!A1") == 63


def test_number_text_is_how_excel_stores_numbers():
    assert number_text(4.9 + 7.2) == "12.1"
    assert number_text(11.0) == "11" and number_text(3) == "3" and number_text(True) == "1"
    assert number_text(0.1 + 0.2) == "0.3"
    with pytest.raises(Unsupported):
        number_text(float("inf"))
