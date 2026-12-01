"""Verify workbook exports and add native links for the two literal URL columns."""
import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(sys.argv[1])
matrix = json.loads((root / "Reproducibility/workbook_inputs.json").read_text(encoding="utf-8"))
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
P = "{http://schemas.openxmlformats.org/package/2006/relationships}"
def xcol(zero_index):
    col = ""
    while zero_index >= 0:
        zero_index, position = divmod(zero_index, 26)
        col = chr(65 + position) + col
        zero_index -= 1
    return col

for rel, specs in matrix:
    path = root / rel
    replacement = {}
    with ZipFile(path) as book:
        assert book.testzip() is None
        wb = ET.fromstring(book.read("xl/workbook.xml"))
        assert [s.get("name") for s in wb.find(S+"sheets")] == [spec["name"] for spec in specs]
        settings = wb.find(S+"calcPr")
        assert settings.get("calcMode") == "autoNoTable" and settings.get("iterate") in ("1","true")
        shared = []
        if "xl/sharedStrings.xml" in book.namelist():
            for entry in ET.fromstring(book.read("xl/sharedStrings.xml")):
                shared.append("".join(t.text or "" for t in entry.iter(S+"t")))
        for index, spec in enumerate(specs, 1):
            file = f"xl/worksheets/sheet{index}.xml"
            value = book.read(file).decode("utf-8")
            xml = ET.fromstring(value)
            cells = {c.get("r"):c for c in xml.iter(S+"c")}
            def text_at(cell):
                node = cells.get(cell)
                if node is None: return None
                node_value = node.findtext(S+"v")
                if node.get("t") == "s": return shared[int(node_value)]
                if node.get("t") == "inlineStr": return "".join(t.text or "" for t in node.iter(S+"t"))
                return node_value
            assert text_at("B2") == spec["title"]
            for row, values in enumerate([spec["headers"],*spec["rows"]],5):
                for col, v in enumerate(values,1):
                    addr = xcol(col)+str(row)
                    held = text_at(addr)
                    if v in ("", None) and held in ("", None):
                        continue
                    assert str(v) == held, (spec["name"],addr,str(v),held)
            assert all(cell.get("t") != "e" for cell in cells.values())
            if len(spec["rows"]) > 5:
                assert xml.find(".//"+S+"pane").get("ySplit") == "5"
            link_columns = [n for n,x in enumerate(spec["headers"],1) if x in {"Original record","Source anchor"}]
            links = [(xcol(col)+str(n), row[col-1]) for col in link_columns
                     for n,row in enumerate(spec["rows"],6) if str(row[col-1]).startswith("https://")]
            if not links:
                continue
            part = f"xl/worksheets/_rels/sheet{index}.xml.rels"
            assert part not in book.namelist() and xml.find(S+"hyperlinks") is None
            relationships = ET.Element(P+"Relationships")
            tags = []
            for n, (addr, target) in enumerate(links,1):
                rid = f"rId{n}"
                tags.append(f'<hyperlink ref="{addr}" r:id="{rid}"/>')
                ET.SubElement(relationships,P+"Relationship",Id=rid,
                              Type=R[1:-1]+"/hyperlink",Target=target,TargetMode="External")
            import re
            pattern = r"<(?:[A-Za-z0-9]+:)?(?:printOptions|pageMargins|pageSetup|headerFooter|drawing|extLst)\b"
            first = re.search(pattern, value)
            point = first.start() if first else value.rindex("</")
            tag = f'<hyperlinks xmlns="{S[1:-1]}" xmlns:r="{R[1:-1]}">'+"".join(tags)+"</hyperlinks>"
            replacement[file] = (value[:point]+tag+value[point:]).encode("utf-8")
            replacement[part] = ET.tostring(relationships,encoding="utf-8",xml_declaration=True)
            final_xml = ET.fromstring(replacement[file])
            assert len(final_xml.find(S+"hyperlinks")) == len(links)
    tmp = path.with_suffix(".qa.xlsx")
    with ZipFile(path) as original, ZipFile(tmp,"w",ZIP_DEFLATED) as final:
        for part in original.namelist():
            final.writestr(part,replacement.pop(part,original.read(part)))
        for part,data in replacement.items():
            final.writestr(part,data)
    assert ZipFile(tmp).testzip() is None
    tmp.replace(path)
    print(f"{path.name}: {len(specs)} tabs, {sum(len(s['rows']) for s in specs)} body rows cross-checked cell by cell")
