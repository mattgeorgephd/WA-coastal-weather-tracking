"""Repairs applied to an .xlsx after openpyxl has saved it.

openpyxl rewrites the whole file, and three things go missing on the way:

* **text boxes and shapes** (the criteria box on the LaPush sheet lives in
  ``xl/drawings/drawing1.xml``): ``restore_drawing`` copies the original
  drawing part back and links it to the sheet again;
* **formula results**: ``set_cached_values`` stores a result next to each
  formula so that viewers which do not recalculate still show numbers. The
  formulas themselves stay;
* **the look of cell notes**: ``format_notes`` gives unchanged notes their
  original bold/plain runs back and writes the pipeline's own notes in Arial.

``read_parts`` / ``write_parts`` read and write the zip. ``write_parts`` uses
fixed entry times, so the same content always gives the same bytes.

Standard library only. The sheet XML is edited as text, in the exact form
openpyxl writes it; nothing else in the file is touched.
"""

import html
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET

from .formulas import Evaluator, ExcelError, Unsupported, number_text

__all__ = ["read_parts", "write_parts", "set_modified", "sheet_part", "compute_cached_values", "set_cached_values",
           "restore_drawing", "note_sizes", "merged_cell_styles", "format_notes"]

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
DRAWING_REL = NS_REL + "/drawing"
DRAWING_TYPE = "application/vnd.openxmlformats-officedocument.drawing+xml"
ZIP_TIME = (1980, 1, 1, 0, 0, 0)


# ------------------------------------------------------------------- zip in/out

def read_parts(path):
    """All parts of a package as ``{name: bytes}``, in file order."""
    with zipfile.ZipFile(path) as z:
        return {info.filename: z.read(info.filename) for info in z.infolist() if not info.is_dir()}


def write_parts(path, parts):
    """Write a package. Entry times are fixed so equal content gives equal bytes."""
    names = sorted(parts, key=lambda n: (n != "[Content_Types].xml", n))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            info = zipfile.ZipInfo(name, date_time=ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 0
            info.external_attr = 0
            z.writestr(info, parts[name])


def set_modified(parts, when):
    """Set the package's 'modified' time (openpyxl stamps the time of the save)."""
    name = "docProps/core.xml"
    if name not in parts:
        return
    stamp = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    xml = re.sub(r"(<dcterms:modified\b[^>]*>)[^<]*(</dcterms:modified>)",
                 lambda m: m.group(1) + stamp + m.group(2), parts[name].decode("utf-8"))
    parts[name] = xml.encode("utf-8")


# ------------------------------------------------------------ finding the parts

def _text(parts, name):
    return parts[name].decode("utf-8")


def _rels_name(part):
    folder, base = posixpath.split(part)
    return posixpath.join(folder, "_rels", base + ".rels")


def _resolve(base_part, target):
    """Part name a relationship target points to."""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base_part), target))


def _relationships(parts, part):
    """``[(id, type, part name, external?)]`` of one part."""
    name = _rels_name(part)
    if name not in parts:
        return []
    out = []
    for rel in ET.fromstring(parts[name]):
        external = rel.get("TargetMode") == "External"
        target = rel.get("Target") or ""
        out.append((rel.get("Id"), rel.get("Type"), target if external else _resolve(part, target), external))
    return out


def sheet_part(parts, sheet_name):
    """Part name of the worksheet called ``sheet_name``; None if there is none."""
    root = ET.fromstring(parts["xl/workbook.xml"])
    rid = None
    for sheet in root.iter("{%s}sheet" % NS_MAIN):
        if sheet.get("name") == sheet_name:
            rid = sheet.get("{%s}id" % NS_REL)
    if rid is None:
        return None
    for rel_id, _type, target, external in _relationships(parts, "xl/workbook.xml"):
        if rel_id == rid and not external:
            return target
    return None


def _related(parts, part, type_suffix):
    return [t for _id, typ, t, ext in _relationships(parts, part) if not ext and typ.endswith(type_suffix)]


# -------------------------------------------------------------- formula results

def compute_cached_values(wb):
    """Work out every formula in an openpyxl workbook.

    Returns ``(results, skipped)``: ``results[sheet title][coordinate]`` is a
    number, text, bool or ``ExcelError``; ``skipped`` lists the cells whose
    formula this module cannot evaluate (they are left without a result).
    """
    grids, formulas = {}, {}
    for ws in wb.worksheets:
        grid = {}
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if v is None:
                    continue
                if cell.data_type == "f" and not isinstance(v, str):
                    continue  # array and data-table formulas are left alone
                grid[(cell.row, cell.column)] = v
                if cell.data_type == "f" and isinstance(v, str) and v.startswith("="):
                    formulas.setdefault(ws.title, []).append((cell.row, cell.column, cell.coordinate))
        grids[ws.title] = grid

    def get_value(sheet, row, col):
        if sheet not in grids:
            raise Unsupported("reference to sheet %r" % (sheet,))
        v = grids[sheet].get((row, col))
        if v is not None and not isinstance(v, (str, bool, int, float)):
            if hasattr(v, "__iter__"):
                return "".join(str(p) for p in v)  # rich text
            raise Unsupported("cell value of type %s" % type(v).__name__)
        return v

    results, skipped = {}, []
    ev = Evaluator(get_value)
    for title, cells in formulas.items():
        for row, col, coord in cells:
            try:
                value = ev.cell(title, row, col)
                if isinstance(value, float):
                    number_text(value)  # refuses inf and nan
                results.setdefault(title, {})[coord] = value
            except (Unsupported, RecursionError):
                skipped.append("%s!%s" % (title, coord))
    return results, skipped


_FORMULA_CELL = re.compile(
    r'<c r="([A-Z]+[0-9]+)"((?:\s+[A-Za-z:]+="[^"]*")*)\s*>(<f(?:\s[^>]*)?>[^<]*</f>)(?:<v(?:\s*/>|>\s*</v>))?</c>')


def set_cached_values(parts, sheet_name, values):
    """Store results next to the formulas of one sheet. Returns how many were set."""
    part = sheet_part(parts, sheet_name)
    if part is None or not values:
        return 0
    done = [0]

    def repl(m):
        coord, attrs, formula = m.group(1), m.group(2), m.group(3)
        if coord not in values or ' t="array"' in formula or ' t="dataTable"' in formula:
            return m.group(0)
        value = values[coord]
        attrs = re.sub(r'\s+t="[^"]*"', "", attrs)
        if isinstance(value, ExcelError):
            kind, text = ' t="e"', value.code
        elif isinstance(value, bool):
            kind, text = ' t="b"', "1" if value else "0"
        elif isinstance(value, (int, float)):
            kind, text = "", number_text(value)
        elif value is None:
            return m.group(0)
        else:
            kind, text = ' t="str"', html.escape(str(value), quote=False)
        done[0] += 1
        return '<c r="%s"%s%s>%s<v>%s</v></c>' % (coord, attrs, kind, formula, text)

    parts[part] = _FORMULA_CELL.sub(repl, _text(parts, part)).encode("utf-8")
    return done[0]


# ---------------------------------------------------------------------- drawing

_TAIL_ELEMENTS = ("legacyDrawing", "legacyDrawingHF", "drawingHF", "picture", "oleObjects", "controls",
                  "webPublishItems", "tableParts", "extLst")


def _content_types(parts):
    text = _text(parts, "[Content_Types].xml")
    overrides = dict(re.findall(r'<Override\s+PartName="([^"]+)"\s+ContentType="([^"]+)"', text))
    overrides.update({p: c for c, p in re.findall(r'<Override\s+ContentType="([^"]+)"\s+PartName="([^"]+)"', text)})
    defaults = dict(re.findall(r'<Default\s+Extension="([^"]+)"\s+ContentType="([^"]+)"', text))
    defaults.update({e: c for c, e in re.findall(r'<Default\s+ContentType="([^"]+)"\s+Extension="([^"]+)"', text)})
    return overrides, defaults


def _add_content_type(parts, element):
    text = _text(parts, "[Content_Types].xml")
    parts["[Content_Types].xml"] = text.replace("</Types>", element + "</Types>").encode("utf-8")


def _closure(original, part, seen=None):
    """A part and everything it reaches through its relationships."""
    seen = seen if seen is not None else []
    if part in seen or part not in original:
        return seen
    seen.append(part)
    for _id, _type, target, external in _relationships(original, part):
        if not external:
            _closure(original, target, seen)
    return seen


def restore_drawing(parts, original, sheet_name):
    """Put the sheet's original drawing part (text boxes, shapes) back.

    ``parts`` is the package openpyxl wrote, ``original`` the package it was
    loaded from. Returns a short message saying what was done.
    """
    old_sheet = sheet_part(original, sheet_name)
    new_sheet = sheet_part(parts, sheet_name)
    if old_sheet is None or new_sheet is None:
        return "no sheet named %s" % sheet_name
    drawings = _related(original, old_sheet, "/drawing")
    if not drawings:
        return "the sheet has no drawing to keep"
    drawing = drawings[0]
    sheet_xml = _text(parts, new_sheet)
    if re.search(r"<drawing[\s/>]", sheet_xml):
        return "not restored: openpyxl wrote a drawing of its own for this sheet"
    needed = _closure(original, drawing)
    for part in needed:
        if part in parts and parts[part] != original[part]:
            return "not restored: part %s already exists with other content" % part
    old_over, old_def = _content_types(original)
    for part in needed:
        parts[part] = original[part]
        rels = _rels_name(part)
        if rels in original:
            parts[rels] = original[rels]
        new_over, new_def = _content_types(parts)
        key = "/" + part
        if key in old_over and key not in new_over:
            _add_content_type(parts, '<Override PartName="%s" ContentType="%s"/>' % (key, old_over[key]))
        elif key not in old_over:
            ext = part.rsplit(".", 1)[-1].lower()
            if ext in old_def and ext not in new_def and ext not in ("xml", "rels"):
                _add_content_type(parts, '<Default Extension="%s" ContentType="%s"/>' % (ext, old_def[ext]))
    if "/" + drawing not in _content_types(parts)[0]:
        _add_content_type(parts, '<Override PartName="/%s" ContentType="%s"/>' % (drawing, DRAWING_TYPE))

    rels_name = _rels_name(new_sheet)
    rels_xml = _text(parts, rels_name) if rels_name in parts else (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="%s"></Relationships>' % NS_PKG_REL)
    used = set(re.findall(r'\bId="([^"]+)"', rels_xml))
    rid, n = "rIdKeptDrawing", 1
    while rid in used:
        n += 1
        rid = "rIdKeptDrawing%d" % n
    entry = '<Relationship Id="%s" Type="%s" Target="/%s"/>' % (rid, DRAWING_REL, drawing)
    if re.search(r"<Relationships[^>]*/>", rels_xml):
        rels_xml = re.sub(r"<Relationships([^>]*)/>", lambda m: "<Relationships%s>%s</Relationships>" % (m.group(1), entry), rels_xml)
    else:
        rels_xml = rels_xml.replace("</Relationships>", entry + "</Relationships>")
    parts[rels_name] = rels_xml.encode("utf-8")

    element = '<drawing xmlns:r="%s" r:id="%s"/>' % (NS_REL, rid)
    spot = None
    for tag in _TAIL_ELEMENTS:  # the schema wants <drawing> before these
        m = re.search(r"<%s[\s/>]" % tag, sheet_xml)
        if m and (spot is None or m.start() < spot):
            spot = m.start()
    if spot is None:
        spot = sheet_xml.rindex("</worksheet>")
    parts[new_sheet] = (sheet_xml[:spot] + element + sheet_xml[spot:]).encode("utf-8")
    return "kept (%s)" % drawing


# ------------------------------------------------------------------------ notes

def _to_px(number, unit):
    value = float(number)
    return int(round({"pt": value * 96 / 72, "in": value * 96, "px": value}.get(unit, value)))


def note_sizes(original, sheet_name):
    """Box size of each note in the original file: ``{(row, column): (width_px, height_px)}``."""
    sheet = sheet_part(original, sheet_name)
    sizes = {}
    if sheet is None:
        return sizes
    for vml in _related(original, sheet, "/vmlDrawing"):
        text = original[vml].decode("utf-8", errors="replace")
        # the namespace prefixes differ between Excel (v:, x:) and openpyxl (ns0:, ns2:)
        for shape in re.findall(r"<(?:\w+:)?shape\b.*?</(?:\w+:)?shape>", text, re.S):
            row = re.search(r"<(?:\w+:)?Row>\s*(\d+)\s*</(?:\w+:)?Row>", shape)
            col = re.search(r"<(?:\w+:)?Column>\s*(\d+)\s*</(?:\w+:)?Column>", shape)
            style = re.search(r"""\bstyle=(['"])(.*?)\1""", shape, re.S)
            if not (row and col and style):
                continue
            w = re.search(r"(?<![-\w])width:\s*([\d.]+)\s*(pt|px|in)", style.group(2))
            h = re.search(r"(?<![-\w])height:\s*([\d.]+)\s*(pt|px|in)", style.group(2))
            if w and h:
                sizes[(int(row.group(1)) + 1, int(col.group(1)) + 1)] = (_to_px(*w.groups()), _to_px(*h.groups()))
    return sizes


def _col_number(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


def merged_cell_styles(original, sheet_name):
    """Style index of every cell inside a merged range of the original sheet.

    openpyxl rebuilds the styles of merged cells when it loads a file (the
    cells after the first lose their fill and alignment). With these indexes
    the caller can put the original styles back.
    """
    sheet = sheet_part(original, sheet_name)
    styles = {}
    if sheet is None:
        return styles
    xml = _text(original, sheet)
    wanted = set()
    for ref in re.findall(r'<mergeCell\s+ref="([^"]+)"', xml):
        m = re.fullmatch(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", ref)
        if not m:
            continue
        c1, r1, c2, r2 = _col_number(m.group(1)), int(m.group(2)), _col_number(m.group(3)), int(m.group(4))
        if (r2 - r1 + 1) * (c2 - c1 + 1) > 5000:
            continue
        wanted.update((r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1))
    if not wanted:
        return styles
    for m in re.finditer(r'<c\s+r="([A-Z]+)(\d+)"([^>]*)>', xml):
        key = (int(m.group(2)), _col_number(m.group(1)))
        if key in wanted:
            s = re.search(r'\bs="(\d+)"', m.group(3))
            styles[key] = int(s.group(1)) if s else 0
    return styles


_COMMENT = re.compile(r'(<comment\b[^>]*\bref="([A-Z]+[0-9]+)"[^>]*>)\s*<text>(.*?)</text>\s*(</comment>)', re.S)


def _plain(text_xml):
    """The text of a note with its formatting stripped (phonetic runs excluded)."""
    text_xml = re.sub(r"<rPh\b.*?</rPh>", "", text_xml, flags=re.S)
    text = html.unescape("".join(re.findall(r"<t(?:\s[^>]*)?>(.*?)</t>", text_xml, re.S)))
    return text.replace("\r\n", "\n").replace("\r", "\n")  # as an XML parser reads line ends


def _run(text, bold=False):
    props = "<rPr>%s<sz val=\"9\"/><color indexed=\"81\"/><rFont val=\"Arial\"/><family val=\"2\"/></rPr>" % ("<b/>" if bold else "")
    return '<r>%s<t xml:space="preserve">%s</t></r>' % (props, html.escape(text, quote=False))


def format_notes(parts, sheet_name, original=None, arial=None):
    """Formatting of the notes on one sheet after an openpyxl save.

    * a note whose text is unchanged gets the runs it had in ``original``
      back (Excel writes the author's name in bold; openpyxl flattens it);
    * a note listed in ``arial`` (``{coordinate: text}``, the pipeline's own
      notes) is written in Arial, its first line in bold.

    Returns ``(restored, set_in_arial)``.
    """
    sheet = sheet_part(parts, sheet_name)
    if sheet is None:
        return 0, 0
    targets = _related(parts, sheet, "/comments")
    if not targets:
        return 0, 0
    before = {}
    if original is not None:
        old_sheet = sheet_part(original, sheet_name)
        for part in (_related(original, old_sheet, "/comments") if old_sheet else []):
            for _head, ref, inner, _tail in _COMMENT.findall(_text(original, part)):
                # only plain spreadsheet markup can be moved across as text
                if not re.search(r"<\w+:|\s(?!xml:)\w+:\w+=", inner):
                    before[ref] = inner
    arial = arial or {}
    counts = [0, 0]

    def repl(m):
        head, ref, inner, tail = m.groups()
        text = _plain(inner)
        if ref in arial and text == arial[ref]:
            first, sep, rest = text.partition("\n")
            runs = _run(first + sep, bold=True) + (_run(rest) if rest else "") if sep else _run(text)
            counts[1] += 1
            return "%s<text>%s</text>%s" % (head, runs, tail)
        if ref in before and _plain(before[ref]) == text and before[ref] != inner:
            counts[0] += 1
            return "%s<text>%s</text>%s" % (head, before[ref], tail)
        return m.group(0)

    for part in targets:
        parts[part] = _COMMENT.sub(repl, _text(parts, part)).encode("utf-8")
    return counts[0], counts[1]
