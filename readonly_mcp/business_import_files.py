"""Bounded CSV/XLSX input. Never evaluate formulas or fetch workbook links."""
import csv
import io
import posixpath
import stat
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_BYTES=5_000_000
MAX_ROWS=1000


def elements(root,name):
    return [e for e in root.iter() if e.tag.split('}')[-1]==name]


def xml(data):
    text=data.decode('utf-8-sig')
    if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
        raise ValueError('XML entities are forbidden')
    return ET.fromstring(text)


def table_rows(table):
    if not table:raise ValueError('Empty input')
    headers=[str(v).strip() for v in table[0]]
    if not headers or len(headers)>30 or any(not h for h in headers) or len(set(headers))!=len(headers):
        raise ValueError('Empty, duplicate or too many columns')
    result=[]
    for index,row in enumerate(table[1:],2):
        if not any(str(v).strip() for v in row):continue
        if len(row)!=len(headers):raise ValueError(f'Row {index}: column count differs from header')
        result.append(dict(zip(headers,row)))
        if len(result)>MAX_ROWS:raise ValueError('Use at most 1000 rows')
    if not result:raise ValueError('No data rows')
    return result


def xlsx_rows(content,sheet):
    with zipfile.ZipFile(io.BytesIO(content)) as book:
        names=book.namelist()
        if len(names)!=len(set(names)) or len(names)>1000:raise ValueError('Invalid workbook members')
        if sum(i.file_size for i in book.infolist())>20_000_000:raise ValueError('Workbook expands beyond limit')
        def load(name):return xml(book.read(name))
        workbook=load('xl/workbook.xml');sheets=elements(workbook,'sheet')
        chosen=[s for s in sheets if sheet is None or s.get('name')==sheet]
        if len(chosen)!=1:raise ValueError('Specify one exact sheet name for a multi-sheet workbook')
        rid=next((v for k,v in chosen[0].attrib.items() if k.split('}')[-1]=='id'),None)
        links=elements(load('xl/_rels/workbook.xml.rels'),'Relationship')
        link=next((r for r in links if r.get('Id')==rid),None)
        if link is None or link.get('TargetMode')=='External':raise ValueError('Invalid sheet link')
        target=link.get('Target','');path=posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'xl/'+target)
        if not path.startswith('xl/worksheets/') or not path.endswith('.xml'):raise ValueError('Invalid worksheet path')
        strings=[]
        if 'xl/sharedStrings.xml' in names:
            strings=[''.join(t.text or '' for t in elements(s,'t')) for s in elements(load('xl/sharedStrings.xml'),'si')]
        root=load(path)
        if elements(root,'f'):raise ValueError('Workbook formulas are forbidden; paste values as text')
        table=[]
        for row in elements(root,'row'):
            values={}
            for cell in elements(row,'c'):
                ref=cell.get('r','');letters=''.join(c for c in ref if c.isalpha())
                col=0
                for letter in letters:col=col*26+ord(letter.upper())-64
                if not 1<=col<=30 or col in values:raise ValueError('Invalid or duplicate cell coordinate')
                kind=cell.get('t');v=elements(cell,'v');value=v[0].text or '' if v else ''
                if kind=='inlineStr':value=''.join(t.text or '' for t in elements(cell,'t'))
                elif kind=='s':value=strings[int(value)]
                elif kind=='b':value={'1':'true','0':'false'}[value]
                elif kind in ('e','str'):raise ValueError('Error or formula string cell is forbidden')
                elif kind not in (None,'n','d'):raise ValueError('Unsupported cell type')
                # Dates should be ISO text, avoiding Excel serial/calendar ambiguity.
                if kind in (None,'n') and (len(value.replace('.','').lstrip('-'))>15 or 'e' in value.lower()):
                    raise ValueError('Large numeric identifiers must be stored as text')
                values[col]=value
            if values:table.append([values.get(i,'') for i in range(1,max(values)+1)])
            if len(table)>MAX_ROWS+1:raise ValueError('Use at most 1000 rows')
        if table:
            width=len(table[0]);table=[r+['']*(width-len(r)) if len(r)<width else r for r in table]
        return table_rows(table)


def read_rows(path,sheet=None):
    file=Path(path)
    if not stat.S_ISREG(file.stat().st_mode) or file.stat().st_size>MAX_BYTES:raise ValueError('Use a regular file up to 5 MB')
    with file.open('rb') as handle:content=handle.read(MAX_BYTES+1)
    if len(content)>MAX_BYTES:raise ValueError('File exceeds 5 MB')
    if file.suffix.lower()=='.xlsx':return xlsx_rows(content,sheet)
    if file.suffix.lower()!='.csv':raise ValueError('Only CSV and XLSX are supported')
    text=content.decode('utf-8-sig')
    try:dialect=csv.Sniffer().sniff(text[:8192],delimiters=',;\t')
    except csv.Error:dialect=csv.excel
    return table_rows(list(csv.reader(io.StringIO(text),dialect,strict=True)))
