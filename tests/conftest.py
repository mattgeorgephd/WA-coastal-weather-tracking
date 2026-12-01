"""Shared helpers for the tests. Everything here works offline."""

import re
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fishable_days import captures  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# one ordinary day: the six pages at 9 am and the second bar report at 11 am
DAY = "2025-12-10"
DAY_FILES = [
    "20251210_090006 AM_DI_Station.pdf",
    "20251210_090012 AM_Cape_Elizabeth_Buoy.pdf",
    "20251210_090016 AM_Quillayute_River_Bar_Report.pdf",
    "20251210_090025 AM_NOAA_Forecast.pdf",
    "20251210_090026 AM_Coastal_Bar_Reports.pdf",
    "20251210_090031 AM_Bogachiel_River.pdf",
    "20251210_110012 AM_Quillayute_River_Bar_Report.pdf",
]
# what the rules read from that day's pages
DAY_VALUES = {"D": 15, "E": "SW", "F": 11, "G": 11, "I": 5, "J": "S", "K": 10, "N": "RESTRICTED",
              "O": 21.4, "P": "SW", "Q": 7.9, "R": 22, "S": None, "T": "YES"}
DAY_NOTE = "Recreational:30 / Uninspected Passenger Vessels:30"
# test captures made at 9 pm on the evening before the 2026-27 season started
EVENING_FILES = [
    "20261130_090531 PM_Quillayute_River_Bar_Report.pdf",
    "20261130_090533 PM_DI_Station.pdf",
    "20261130_090536 PM_Bogachiel_River.pdf",
    "20261130_090537 PM_Cape_Elizabeth_Buoy.pdf",
    "20261130_090538 PM_NOAA_Forecast.pdf",
]
LIGHT_WIND_BAR = "2025121_090002 AM_Quillayute_River_Bar_Report.pdf"
LOADING_RIVER = "2025123_090005 AM_Bogachiel_River.pdf"


def fixture_text(name, mode):
    """Text of a fixture: ``name`` is the capture's file name, ``mode`` 'plain' or 'layout'."""
    stem = name[:-4] if name.lower().endswith(".pdf") else name
    return (FIXTURES / ("%s.%s.txt" % (stem, mode))).read_text(encoding="utf-8")


def record(name, as_name=None, **kwargs):
    """Capture record built from a fixture's two texts. ``as_name`` files it under another name."""
    return captures.make_record(as_name or name, fixture_text(name, "plain"), fixture_text(name, "layout"), **kwargs)


def records(names):
    return [record(n) for n in names]


def fake_pdf(fixture_name):
    """Bytes that pass for a PDF in the tests and say which fixture holds their text."""
    return b"%PDF-1.4\n%%fixture:" + fixture_name.encode("utf-8") + b"\n%%EOF\n"


@pytest.fixture
def fake_pdftotext(monkeypatch):
    """Replace the calls to pdftotext and pdfinfo: text comes from the fixture named inside the fake PDF."""
    def pdf_text(pdf, mode="plain", cache_file=None):
        data = Path(pdf).read_bytes()
        m = re.search(rb"%%fixture:(.*)\n", data)
        return fixture_text(m.group(1).decode("utf-8"), mode) if m else ""
    monkeypatch.setattr(captures, "pdf_text", pdf_text)
    monkeypatch.setattr(captures, "pdf_created", lambda pdf: None)
    monkeypatch.setattr(captures, "require_pdftotext", lambda: None)


def tiny_pdf(lines, created="D:20251210170052+00'00'"):
    """A real one-page PDF with the given text lines, for the tests that run pdftotext."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = "BT /F1 10 Tf 40 760 Td 13 TL " + " ".join("(%s) Tj T*" % esc(x) for x in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        "<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "<< /CreationDate (%s) /Producer (test) >>" % created,
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += ("%d 0 obj\n%s\nendobj\n" % (i, body)).encode("latin-1")
    xref = len(out)
    out += ("xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)).encode()
    for off in offsets:
        out += ("%010d 00000 n \n" % off).encode()
    out += ("trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)).encode()
    return out


# ---------------------------------------------------------------- a table workbook

CRITERIA_TEXT = "A day when the combined swell and sea height is 12 feet or less"
# the row of the test table that 'a person filled in': invented numbers, not from any real table
PERSON_DAY = "2026-01-08"
PERSON_VALUES = {"D": 12, "E": "NE", "F": 3, "G": 2, "I": 8, "J": "E", "K": 3, "N": "NO RESTRICTIONS",
                 "O": 7.7, "P": "ENE", "Q": 2.5, "R": 9, "T": "NO"}


def make_table_workbook(path, season="2025-26", first_row=15, days=40, text_box=True):
    """A small workbook laid out like the fishable-days table (made here, never stored).

    Row ``first_row`` is Dec 1; Jan 2 onward use a formula for the day number.
    One row (``PERSON_DAY``) is 'filled in by a person' with made-up values.
    Returns ``{date: row}``.
    """
    from datetime import date, timedelta

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "LaPush"
    ws["A1"] = "FISHABLE DAYS - LA PUSH %s" % season
    ws["A3"] = "CRITERIA: "
    for coord, text in (("D10", "NOAA FORECAST"), ("A12", "MONTH"), ("B12", "DAY"), ("C12", "FISHABLE"),
                        ("H12", "COMB"), ("N13", "RESTRICTIONS"), ("U13", "(number)"), ("V13", "(pounds)")):
        ws[coord] = text
    ws.cell(first_row - 1, 1, "Nov.")
    ws.cell(first_row - 1, 2, "TOTAL")
    thin = Side(style="thin")
    font = Font(name="Arial", size=10)
    start = int(season[:4])
    labels = {12: "Dec.", 1: "Jan.", 2: "Feb.", 3: "Mar."}
    where = {}
    for i in range(days):
        d = date(start, 12, 1) + timedelta(days=i)
        r = first_row + i
        where[d.isoformat()] = r
        ws.cell(r, 1, labels[d.month])
        ws.cell(r, 2, d.day if (d.month == 12 or d.day == 1) else "=B%d+1" % (r - 1))
        ws.cell(r, 8, "=F%d+G%d" % (r, r))
        ws.cell(r, 13, "=K%d+L%d" % (r, r))
        ws.cell(r, 23, '=IF(C%d="YES",1,0)' % r)
        ws.cell(r, 24, "=IF(U%d = 0,0,1)" % r)
        for c in range(1, 23):
            cell = ws.cell(r, c)
            cell.font = font
            cell.border = Border(left=thin, right=thin, bottom=thin)
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.fill = PatternFill("solid", fgColor="FFCCCCFF")
        for c in (15, 17):
            ws.cell(r, c).number_format = "0"
    last = first_row + days - 1
    total = last + 3
    ws.cell(total, 1, "TOTAL FISHABLE DAYS:")
    ws.cell(total, 3, "=W%d" % total)
    ws.cell(total, 23, "=SUM(W%d:W%d)" % (first_row, last))
    ws.cell(total, 21, "=SUM(U%d:U%d)" % (first_row, last))
    # one row filled in by a person (made-up values on a made-up day)
    r = where[PERSON_DAY]
    ws.cell(r, 3, "YES").fill = PatternFill("solid", fgColor="FF92D050")
    for letter, value in PERSON_VALUES.items():
        ws["%s%d" % (letter, r)] = value
    ws.cell(r, 21, 2)
    ws.cell(r, 22, 1200)
    wb.save(path)
    if text_box:
        add_text_box(path, CRITERIA_TEXT)
    return where


_DRAWING = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><xdr:oneCellAnchor><xdr:from><xdr:col>2</xdr:col>'
    '<xdr:colOff>0</xdr:colOff><xdr:row>2</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:ext cx="6000000" cy="600000"/>'
    '<xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="2" name="Text Box 1"/><xdr:cNvSpPr txBox="1"/></xdr:nvSpPr>'
    '<xdr:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="6000000" cy="600000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/>'
    '</a:prstGeom><a:solidFill><a:srgbClr val="C0C0C0"/></a:solidFill></xdr:spPr><xdr:txBody><a:bodyPr wrap="square"/>'
    '<a:lstStyle/><a:p><a:r><a:rPr lang="en-US" sz="1000"/><a:t>%s</a:t></a:r></a:p></xdr:txBody></xdr:sp>'
    '<xdr:clientData/></xdr:oneCellAnchor></xdr:wsDr>')


def add_text_box(path, text):
    """Give sheet1 of a workbook a drawing part holding one text box (the way Excel stores it)."""
    with zipfile.ZipFile(path) as z:
        parts = {i.filename: z.read(i.filename) for i in z.infolist()}
    parts["xl/drawings/drawing1.xml"] = (_DRAWING % text).encode("utf-8")
    types = parts["[Content_Types].xml"].decode("utf-8")
    parts["[Content_Types].xml"] = types.replace(
        "</Types>", '<Override PartName="/xl/drawings/drawing1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/></Types>').encode("utf-8")
    rel = ('<Relationship Id="rIdBox" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" '
           'Target="../drawings/drawing1.xml"/>')
    rels_name = "xl/worksheets/_rels/sheet1.xml.rels"
    if rels_name in parts:
        parts[rels_name] = parts[rels_name].decode("utf-8").replace("</Relationships>", rel + "</Relationships>").encode("utf-8")
    else:
        parts[rels_name] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns='
                            '"http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>' % rel).encode("utf-8")
    sheet = parts["xl/worksheets/sheet1.xml"].decode("utf-8")
    tag = '<drawing xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rIdBox"/>'
    spot = sheet.index("<legacyDrawing") if "<legacyDrawing" in sheet else sheet.rindex("</worksheet>")
    parts["xl/worksheets/sheet1.xml"] = (sheet[:spot] + tag + sheet[spot:]).encode("utf-8")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)


def package_text(path, part):
    with zipfile.ZipFile(path) as z:
        return z.read(part).decode("utf-8")


def package_names(path):
    with zipfile.ZipFile(path) as z:
        return z.namelist()
