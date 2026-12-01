"""What is repaired after openpyxl saves: notes written by a person keep their look,
cells inside a person's merge keep their style."""

import re
import zipfile
from pathlib import Path

from conftest import DAY, DAY_FILES, PERSON_DAY, make_table_workbook, package_text, records
from openpyxl import load_workbook
from openpyxl.comments import Comment

from fishable_days import table, workbook, xlsxfix

RICH = ('<r><rPr><b/><sz val="9"/><color indexed="81"/><rFont val="Tahoma"/><family val="2"/></rPr><t>Checker:</t></r>'
        '<r><rPr><sz val="9"/><color indexed="81"/><rFont val="Tahoma"/><family val="2"/></rPr>'
        '<t xml:space="preserve">\r\nAt action level</t></r>')


def rewrite(path, part, change):
    """Edit one part of a workbook as text, the way a file saved by Excel would differ."""
    with zipfile.ZipFile(path) as z:
        parts = {i.filename: z.read(i.filename) for i in z.infolist()}
    parts[part] = change(parts[part].decode("utf-8")).encode("utf-8")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)


def test_a_persons_note_keeps_its_bold_line_and_its_size(tmp_path):
    src, out, out2 = (str(tmp_path / n) for n in ("t.xlsx", "o.xlsx", "o2.xlsx"))
    where = make_table_workbook(src, text_box=False)
    r = where[PERSON_DAY]
    wb = load_workbook(src)
    wb["LaPush"]["T%d" % r].comment = Comment("Checker:\nAt action level", "Checker", height=120, width=300)
    wb.save(src)
    # Excel writes the first line of a note in bold; put that into the file
    rewrite(src, "xl/comments/comment1.xml",
            lambda xml: re.sub(r"<text>.*?</text>", "<text>%s</text>" % RICH, xml, flags=re.S))
    assert load_workbook(src)["LaPush"]["T%d" % r].comment.text == "Checker:\nAt action level"

    rows = table.build_table(records(DAY_FILES))
    report = workbook.update_workbook(src, out, rows, season="2025-26")
    assert report["notes_restored"] == 1 and report["notes_in_arial"] == 1
    workbook.update_workbook(out, out2, rows, season="2025-26")
    for path in (out, out2):
        notes = package_text(path, "xl/comments/comment1.xml")
        assert "<b/>" in notes and notes.count('rFont val="Tahoma"') == 2     # the person's note, as it was
        assert notes.count('rFont val="Arial"') == 2                           # the pipeline's own note on N
        ws = load_workbook(path)["LaPush"]
        assert ws["T%d" % r].comment.text == "Checker:\nAt action level"
        vml = package_text(path, "xl/drawings/commentsDrawing1.vml")
        assert "width:300px;height:120px" in vml


def test_note_sizes_are_read_in_any_unit():
    vml = ("<xml xmlns:v='urn:schemas-microsoft-com:vml' xmlns:x='urn:schemas-microsoft-com:office:excel'>"
           "<v:shape id='a' style='position:absolute;\n margin-left:59.25pt;width:153pt;height:76.5pt;z-index:1'>"
           "<x:ClientData ObjectType='Note'><x:Row>9</x:Row><x:Column>10</x:Column></x:ClientData></v:shape>"
           "<v:shape id='b' style=\"width:2in;height:96px\"><x:ClientData><x:Row>0</x:Row><x:Column>0</x:Column>"
           "</x:ClientData></v:shape></xml>")
    parts = {
        "xl/workbook.xml": ('<workbook xmlns="%s" xmlns:r="%s"><sheets><sheet name="LaPush" sheetId="1" r:id="rId1"/>'
                            "</sheets></workbook>" % (xlsxfix.NS_MAIN, xlsxfix.NS_REL)).encode(),
        "xl/_rels/workbook.xml.rels": ('<Relationships xmlns="%s"><Relationship Id="rId1" Type="%s/worksheet" '
                                       'Target="worksheets/sheet1.xml"/></Relationships>' % (xlsxfix.NS_PKG_REL, xlsxfix.NS_REL)).encode(),
        "xl/worksheets/_rels/sheet1.xml.rels": ('<Relationships xmlns="%s"><Relationship Id="rId3" Type="%s/vmlDrawing" '
                                                'Target="../drawings/vmlDrawing1.vml"/></Relationships>' % (xlsxfix.NS_PKG_REL, xlsxfix.NS_REL)).encode(),
        "xl/drawings/vmlDrawing1.vml": vml.encode(),
    }
    assert xlsxfix.sheet_part(parts, "LaPush") == "xl/worksheets/sheet1.xml"
    assert xlsxfix.sheet_part(parts, "Other") is None
    assert xlsxfix.note_sizes(parts, "LaPush") == {(10, 11): (204, 102), (1, 1): (192, 96)}


def test_cells_of_a_persons_merge_keep_their_style(tmp_path):
    src, out = str(tmp_path / "t.xlsx"), str(tmp_path / "o.xlsx")
    where = make_table_workbook(src, text_box=False)
    r = where[PERSON_DAY]
    wb = load_workbook(src)
    ws = wb["LaPush"]
    ws["I%d" % r], ws["J%d" % r] = "LIGHT/VARIABLE", None
    ws.merge_cells("I%d:J%d" % (r, r))
    wb.save(src)
    sheet = package_text(src, "xl/worksheets/sheet1.xml")
    style_i = re.search(r'<c r="I%d" s="(\d+)"' % r, sheet).group(1)
    style_j = re.search(r'<c r="J%d" s="(\d+)"' % r, sheet).group(1)
    assert style_i != style_j           # openpyxl gave the second cell a bare style: no fill, no alignment
    # in a file saved by Excel both cells of a merged pair carry the full style
    rewrite(src, "xl/worksheets/sheet1.xml", lambda xml: xml.replace('<c r="J%d" s="%s"' % (r, style_j), '<c r="J%d" s="%s"' % (r, style_i)))
    assert xlsxfix.merged_cell_styles(xlsxfix.read_parts(src), "LaPush") == {(r, 9): int(style_i), (r, 10): int(style_i)}

    workbook.update_workbook(src, out, table.build_table(records(DAY_FILES)), season="2025-26")
    after = package_text(out, "xl/worksheets/sheet1.xml")
    assert re.search(r'<mergeCell ref="I%d:J%d"\s*/>' % (r, r), after)
    # both cells still share one style in the saved file, and that style has the fill
    assert re.search(r'<c r="I%d" s="(\d+)"' % r, after).group(1) == re.search(r'<c r="J%d" s="(\d+)"' % r, after).group(1)
    wb2 = load_workbook(out)
    index = int(re.search(r'<c r="J%d" s="(\d+)"' % r, after).group(1))
    assert wb2._fills[wb2._cell_styles[index].fillId].fgColor.rgb == "FFCCCCFF"
    # the person's entry is untouched, and the fixture day was filled as usual
    assert wb2["LaPush"]["I%d" % r].value == "LIGHT/VARIABLE" and wb2["LaPush"]["D%d" % where[DAY]].value == 15


def test_stored_results_have_the_right_cell_types():
    from fishable_days.formulas import ExcelError
    xml = ('<worksheet><sheetData><row r="1"><c r="A1" s="3"><f>B1+1</f><v></v></c><c r="B1"><f>"a"&amp;"b"</f><v/></c>'
           '<c r="C1"><f>1/0</f><v></v></c><c r="D1"><f>1&gt;0</f></c><c r="E1" t="n"><v>5</v></c>'
           '<c r="F1"><f>XLOOKUP(1,2,3)</f><v></v></c></row></sheetData></worksheet>')
    parts = {"xl/workbook.xml": ('<workbook xmlns="%s" xmlns:r="%s"><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets>'
                                 "</workbook>" % (xlsxfix.NS_MAIN, xlsxfix.NS_REL)).encode(),
             "xl/_rels/workbook.xml.rels": ('<Relationships xmlns="%s"><Relationship Id="rId1" Type="%s/worksheet" '
                                            'Target="/xl/worksheets/sheet1.xml"/></Relationships>' % (xlsxfix.NS_PKG_REL, xlsxfix.NS_REL)).encode(),
             "xl/worksheets/sheet1.xml": xml.encode()}
    done = xlsxfix.set_cached_values(parts, "S", {"A1": 12.100000000000001, "B1": "a<b", "C1": ExcelError("#DIV/0!"), "D1": True})
    out = parts["xl/worksheets/sheet1.xml"].decode()
    assert done == 4
    assert '<c r="A1" s="3"><f>B1+1</f><v>12.1</v></c>' in out
    assert '<c r="B1" t="str"><f>"a"&amp;"b"</f><v>a&lt;b</v></c>' in out
    assert '<c r="C1" t="e"><f>1/0</f><v>#DIV/0!</v></c>' in out
    assert '<c r="D1" t="b"><f>1&gt;0</f><v>1</v></c>' in out
    assert '<c r="E1" t="n"><v>5</v></c>' in out                           # a plain value is not touched
    assert '<c r="F1"><f>XLOOKUP(1,2,3)</f><v></v></c>' in out            # no result known: left as it was


def test_same_parts_give_the_same_zip_bytes(tmp_path):
    parts = {"b.xml": b"<b/>", "[Content_Types].xml": b"<Types/>", "a/c.xml": b"<c/>"}
    one, two = str(tmp_path / "1.zip"), str(tmp_path / "2.zip")
    xlsxfix.write_parts(one, parts)
    xlsxfix.write_parts(two, dict(reversed(list(parts.items()))))
    assert Path(one).read_bytes() == Path(two).read_bytes()
    with zipfile.ZipFile(one) as z:
        assert z.namelist()[0] == "[Content_Types].xml"
        assert {i.date_time for i in z.infolist()} == {(1980, 1, 1, 0, 0, 0)}
    assert xlsxfix.read_parts(one) == parts
