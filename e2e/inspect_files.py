"""Read back artifacts downloaded by the browser, using the original Word forms as gold."""
import argparse
import hashlib
import json
import posixpath
import re
import sys
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
DRAW = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
ROOT = Path(__file__).resolve().parents[1]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def good_zip(z):
    names = z.namelist()
    check(z.testzip() is None and len(names) == len(set(names)), "ZIP CRC 或成员唯一性检查失败")


def word_table(table):
    rows, spans, heights = [], [], []
    for row in table.findall(W + "tr"):
        cells = row.findall(W + "tc")
        rows.append(["".join(n.text or "" for n in c.iter(W + "t")) for c in cells])
        span = [c.find(W + "tcPr/" + W + "gridSpan") for c in cells]
        spans.append([int(s.get(W + "val")) if s is not None else 1 for s in span])
        h = row.find(W + "trPr/" + W + "trHeight")
        heights.append(None if h is None else h.get(W + "val"))
    grid = [col.get(W + "w") for col in table.find(W + "tblGrid")]
    return rows, spans, heights, grid


def template_gold(sources):
    with ZipFile(sources / "临时开柜审批表.docx") as z:
        table = ET.fromstring(z.read("word/document.xml")).find(".//" + W + "tbl")
        word = word_table(table)
    with ZipFile(sources / "手机柜线上审批.docx") as z:
        tables = ET.fromstring(z.read("word/document.xml")).findall(".//" + W + "tbl")
        headers = word_table(tables[-1])[0][0]
    check(len(headers) == 9 and len(word[0]) == 7, "原件与七行纸样／九列表头不符")
    return word, headers


def read_xlsx(z, original_header):
    good_zip(z)
    root = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
    sheet = root.find(X + "sheetData")
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        shared = ["".join(t.text or "" for t in row.iter(X + "t"))
                  for row in ET.fromstring(z.read("xl/sharedStrings.xml"))]
    result = []
    for i, row in enumerate(sheet.findall(X + "row"), 1):
        values = []
        for j, c in enumerate(row.findall(X + "c")):
            check(c.get("r") == f"{chr(65+j)}{i}", "XLSX 单元格地址不连续")
            check(c.find(X + "f") is None, "台账中不应出现可执行公式")
            style, value = c.get("t"), c.findtext(X + "v", "")
            if style == "inlineStr":
                value = "".join(t.text or "" for t in c.iter(X + "t"))
            elif style == "s":
                value = shared[int(value)]
            values.append(value)
        check(len(values) in (9, 13), "XLSX 行宽必须为标准九列台账或十三列核对报告")
        result.append(values)
    if result and len(result[0]) == 13 and result[0][0] == "核对日期":
        return {"kind": "reconcile-xlsx", "rows": result}
    check(result and result[0] == original_header, "XLSX 与原文九列表头不同")
    return {"kind": "xlsx", "rows": result}


def read_docx(z, gold):
    good_zip(z)
    document = ET.fromstring(z.read("word/document.xml"))
    tables = document.findall(".//" + W + "tbl")
    check(len(tables) == 1, "审批单应有且只有一张表")
    rows, spans, heights, widths = word_table(tables[0])
    original_rows, original_spans, original_heights, original_widths = gold
    check((spans, heights, widths) == (original_spans, original_heights, original_widths),
          "审批单合并关系、行高或列宽与原件不同")
    for i, row in enumerate(original_rows):
        for j, label in enumerate(row):
            if label.endswith("："):
                check(rows[i][j].startswith(label) if i == 4 else rows[i][j] == label,
                      "原七行纸表栏目不符")
    check(bool(rows[1][1]) and rows[5][1] == rows[1][1] and bool(rows[5][3]), "签字栏需要表内全部申请人姓名及审批人姓名")
    check(any("".join(t.text or "" for t in p.iter(W+"t")) == "临时开柜审批表"
              for p in document.findall(".//" + W + "body/" + W + "p")), "纸单标题不符")
    check(not re.search(r"\{\{[A-Z]+\}\}", "".join(document.itertext())), "纸单有未替换模板标记")
    marks = [d for d in document.iter(WP + "anchor")
             if any(p.get("name") == "已审批" or p.get("descr") == "已审批"
                    for p in d.iter(WP+"docPr"))]
    check(len(marks) == 1, "缺少唯一的已审批水印锚点")
    blip = next(marks[0].iter(DRAW + "blip"))
    rid = blip.get(REL + "embed")
    relations = ET.fromstring(z.read("word/_rels/document.xml.rels"))
    link = next((rel for rel in relations if rel.get("Id") == rid and rel.get("Type","").endswith("/image")), None)
    check(link is not None and not link.get("TargetMode"), "水印未指向内嵌图像")
    image = z.read(posixpath.normpath(posixpath.join("word", link.get("Target"))))
    check(image[:8] == b"\x89PNG\r\n\x1a\n" and len(image)>100, "水印图像无效")
    return {"kind":"docx","rows":rows,"spans":spans,"heights":heights,"widths":widths,
            "watermark":True,"watermarkSha256":hashlib.sha256(image).hexdigest(),"title":"临时开柜审批表"}


def read_pdf(raw):
    check(raw.startswith(b"%PDF-1.") and b"%%EOF" in raw[-64:], "PDF 文件头尾结构无效")
    check(b"/Subtype /Image" in raw and b"/SMask" in raw, "PDF 缺少已审批透明水印图层")
    pages = len(re.findall(rb"/Type\s*/Page\b", raw))
    check(pages >= 1, "PDF 缺少页面对象")
    return {"kind": "pdf", "pages": pages, "watermark": True, "bytes": len(raw)}


def inspect(file, sources):
    raw_head = Path(file).read_bytes()
    if raw_head.startswith(b"%PDF-"):
        return read_pdf(raw_head)
    word, headers = template_gold(sources)
    with ZipFile(file) as z:
        good_zip(z)
        if "word/document.xml" in z.namelist():
            return read_docx(z, word)
        if "xl/workbook.xml" in z.namelist():
            return read_xlsx(z, headers)
        files = z.namelist()
        if set(files) == {"Install.vbs","Uninstall.vbs","使用说明.txt"}:
            check(all(z.read(n) and (not n.endswith(".vbs") or z.read(n).isascii()) for n in files),
                  "客户端安装附件不完整")
            return {"kind":"client-zip","files":files}
        if files and all(re.fullmatch(r"临时开柜审批表-KG-[0-9]{4,18}\.pdf", n) for n in files):
            papers = [read_pdf(z.read(name)) for name in files]
            return {"kind": "pdf-zip", "files": files, "papers": papers}
        check(files and all(re.fullmatch(r"临时开柜审批表-KG-[0-9]{4,18}\.docx", n) for n in files),
              "审批单批量包存在无关文件或文件名不规范")
        papers = []
        for name in files:
            with ZipFile(BytesIO(z.read(name))) as child:
                papers.append(read_docx(child, word))
        return {"kind":"zip","files":files,"papers":papers}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file",type=Path)
    parser.add_argument("--sources",type=Path,default=ROOT/"原始资料")
    args = parser.parse_args()
    try:
        sys.stdout.buffer.write((json.dumps(inspect(args.file,args.sources),ensure_ascii=False)+"\n").encode("utf-8"))
    except (ValueError, KeyError, OSError) as err:
        parser.exit(1,str(err)+"\n")
