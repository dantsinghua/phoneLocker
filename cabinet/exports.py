"""Create the authorized ledger Excel and approval sheets (PDF & Word) on the server."""

from io import BytesIO
from pathlib import Path
import re
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED

from . import domain, pdf_export
from .errors import APIError

HEADERS = ["申请日期", "取设备时间", "还设备时间", "保管柜楼层", "柜门号码", "申请原因", "申请人", "部门负责人", "设备管理员"]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF = "application/pdf"
TEMPLATE = Path(__file__).with_name("assets") / "approval-template.docx"
OPC = "http://schemas.openxmlformats.org"
SHEET = OPC + "/spreadsheetml/2006/main"
OFFICE_REL = OPC + "/officeDocument/2006/relationships"
PACKAGE_REL = OPC + "/package/2006/relationships"
TYPES = OPC + "/package/2006/content-types"
TOKEN = re.compile(r"\{\{(DATE|PEOPLE|FLOOR|DOOR|TAKE|BACK|REASON|HANDLER|APPROVER)\}\}")


def packed(parts):
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as z:
        for path, data in parts:
            z.writestr(path, data)
    return stream.getvalue()


def safe_xml(value):
    return escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(value)))


def _col_ref(index):
    """0-based column index to Excel column letters (A..Z, AA..ZZ)."""
    letters = ""
    n = index + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def build_xlsx(sheet_name, matrix, col_width=18):
    col_count = max((len(r) for r in matrix), default=1)
    rows = []
    for i, values in enumerate(matrix, 1):
        cells = (
            f'<c r="{_col_ref(j)}{i}" t="inlineStr"><is><t xml:space="preserve">{safe_xml(v)}</t></is></c>'
            for j, v in enumerate(values)
        )
        rows.append(f'<row r="{i}">' + "".join(cells) + "</row>")

    def relation(kind, path):
        return (
            f'<Relationships xmlns="{PACKAGE_REL}">'
            f'<Relationship Id="rId1" Type="{OFFICE_REL}/{kind}" Target="{path}"/>'
            f"</Relationships>"
        )

    parts = [
        (
            "[Content_Types].xml",
            f'<Types xmlns="{TYPES}">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        ),
        ("_rels/.rels", relation("officeDocument", "xl/workbook.xml")),
        (
            "xl/workbook.xml",
            f'<workbook xmlns="{SHEET}" xmlns:r="{OFFICE_REL}"><sheets>'
            f'<sheet name="{safe_xml(sheet_name)}" sheetId="1" r:id="rId1"/>'
            "</sheets></workbook>",
        ),
        ("xl/_rels/workbook.xml.rels", relation("worksheet", "worksheets/sheet1.xml")),
        (
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{SHEET}"><cols><col min="1" max="{col_count}" width="{col_width}" customWidth="1"/></cols>'
            "<sheetData>" + "".join(rows) + "</sheetData></worksheet>",
        ),
    ]
    return packed(parts)


def ledger(conn, actor, filters=None):
    domain.require_ledger_access(conn, actor)
    records = domain.orders(conn, actor, "ledger", filters or {})
    matrix = [HEADERS] + [
        [
            r["start"],
            r["take"],
            r["back"],
            r["floor"],
            r["door"],
            r["reason"],
            "、".join(r["applicantNames"]),
            r["approverName"],
            r["handlerName"],
        ]
        for r in records
    ]
    return "已同意开柜台账.xlsx", XLSX, build_xlsx("已同意台账", matrix, col_width=18)


def paper_docx(row, template):
    start, end = row["start"].replace("-", "/"), row["end"].replace("-", "/")
    floor_val = str(row["floor"]).strip()
    floor_label = floor_val if floor_val.endswith("楼") else (floor_val + " 楼")
    values = {
        "DATE": start if start == end else f"{start} 至 {end}",
        "PEOPLE": "、".join(row["applicantNames"]),
        "FLOOR": floor_label,
        "DOOR": row["door"],
        "TAKE": row["take"],
        "BACK": row["back"],
        "REASON": row["reason"] + (" · " + row["note"] if row["note"] else ""),
        "HANDLER": row["handlerName"],
        "APPROVER": row["approverName"],
    }
    original = template["word/document.xml"].decode("utf-8")
    result = TOKEN.sub(lambda m: safe_xml(values[m[1]]), original).encode("utf-8")
    return packed((name, result if name == "word/document.xml" else data) for name, data in template.items())


def papers(conn, actor, view, ids, fmt="docx"):
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 200
        or any(not isinstance(i, str) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise APIError(400, "INVALID_FIELD", "请选择 1–200 笔不同的申请。", "ids")
    fmt = (fmt or "docx").strip().lower()
    if fmt not in ("pdf", "docx"):
        raise APIError(400, "INVALID_FIELD", "审批单导出格式仅支持 pdf 或 docx。", "format")
    records = [domain.detail(conn, actor, view, i) for i in ids]
    if any(r["status"] not in domain.GRANTED for r in records):
        raise APIError(409, "NOT_PRINTABLE", "所选申请含尚未获批同意的记录，仅已审批同意单据可导出审批单。")

    if fmt == "pdf":
        if len(records) == 1:
            return f"临时开柜审批表-{records[0]['id']}.pdf", PDF, pdf_export.render_paper(records[0])
        return (
            f"临时开柜审批表-PDF-{len(records)}份.zip",
            "application/zip",
            packed((f"临时开柜审批表-{r['id']}.pdf", pdf_export.render_paper(r)) for r in records),
        )

    with ZipFile(TEMPLATE) as z:
        template = {name: z.read(name) for name in z.namelist()}
    if len(records) == 1:
        return f"临时开柜审批表-{records[0]['id']}.docx", DOCX, paper_docx(records[0], template)
    return (
        f"临时开柜审批表-{len(records)}份.zip",
        "application/zip",
        packed((f"临时开柜审批表-{r['id']}.docx", paper_docx(r, template)) for r in records),
    )
