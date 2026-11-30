import zipfile
import pytest
from readonly_mcp.business_import_files import read_rows


def test_csv_preserves_identifiers_and_decimal_comma(tmp_path):
    p=tmp_path/'cost.csv';p.write_text('article;sku;amount;effective_from\na;00123;12,50;2026-01-01\n',encoding='utf-8-sig')
    assert read_rows(str(p))[0]==dict(article='a',sku='00123',amount='12,50',effective_from='2026-01-01')


def test_duplicate_headers_and_extra_cells_rejected(tmp_path):
    p=tmp_path/'bad.csv';p.write_text('sku,sku\n1,2\n')
    with pytest.raises(ValueError):read_rows(str(p))
    p.write_text('sku,amount\n1,2,3\n')
    with pytest.raises(ValueError):read_rows(str(p))


def xlsx(path,cell):
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('xl/workbook.xml','<workbook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Costs" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml','<worksheet><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>sku</t></is></c></row><row r="2">'+cell+'</row></sheetData></worksheet>')


def test_xlsx_strings_supported_and_formulas_rejected(tmp_path):
    p=tmp_path/'book.xlsx';xlsx(p,'<c r="A2" t="inlineStr"><is><t>00123</t></is></c>')
    assert read_rows(str(p))==[{'sku':'00123'}]
    xlsx(p,'<c r="A2"><f>1+2</f><v>3</v></c>')
    with pytest.raises(ValueError,match='formula'):read_rows(str(p))


def test_xlsx_large_numeric_identifier_requires_text(tmp_path):
    p=tmp_path/'book.xlsx';xlsx(p,'<c r="A2"><v>1234567890123456</v></c>')
    with pytest.raises(ValueError,match='text'):read_rows(str(p))


def test_workbook_entities_and_oversize_inputs_are_rejected(tmp_path):
    from readonly_mcp.business_import_files import xml,MAX_BYTES
    with pytest.raises(ValueError,match='entities'):xml(b'<!DOCTYPE x [<!ENTITY e "text">]><x>&e;</x>')
    p=tmp_path/'big.csv'
    with p.open('wb') as f:f.truncate(MAX_BYTES+1)
    with pytest.raises(ValueError,match='5 MB'):read_rows(str(p))
