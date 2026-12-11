"""将开发用字段契约与项目内留存的两份 Word 原件逐项比对。"""

import hashlib
import json
from pathlib import Path
import re
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
SOURCES = HERE.parent / "原始资料"
BASELINE = json.loads((HERE / "原文约定.json").read_text(encoding="utf-8"))
PAPER = "临时开柜审批表.docx"
ONLINE = "手机柜线上审批.docx"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def read_body(name):
    with ZipFile(SOURCES / name) as archive:
        return ET.fromstring(archive.read("word/document.xml")).find(W + "body")


def inner_text(node):
    return "".join(part.text or "" for part in node.iter(W + "t"))


def table_rows(table):
    return [[inner_text(cell) for cell in row.findall(W + "tc")]
            for row in table.findall(W + "tr")]


def grid_spans(table):
    rows = []
    for row in table.findall(W + "tr"):
        spans = []
        for cell in row.findall(W + "tc"):
            span = cell.find(f"{W}tcPr/{W}gridSpan")
            spans.append(int(span.get(W + "val")) if span is not None else 1)
        rows.append(spans)
    return rows


class SourceContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.online = read_body(ONLINE)
        cls.paper = read_body(PAPER)
        cls.lines = [inner_text(p) for p in cls.online.findall(W + "p")]

    def line(self, prefix):
        matches = [line for line in self.lines if line.startswith(prefix)]
        self.assertEqual(len(matches), 1, prefix)
        return matches[0]

    def test_original_file_identities(self):
        self.assertEqual(set(BASELINE["来源"]), {PAPER, ONLINE})
        for name, digest in BASELINE["来源"].items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((SOURCES / name).read_bytes()).hexdigest(), digest)

    def test_print_template_structure_and_sample_date(self):
        self.assertEqual(len(self.paper.findall(W + "tbl")), 1)
        self.assertEqual(len(self.online.findall(W + "tbl")), 2)
        for body, example_date in [(self.online, ""), (self.paper, BASELINE["独立纸样示例申请时间"])]:
            self.assertIn(BASELINE["纸单标题"], [inner_text(p) for p in body.findall(W + "p")])
            template = body.find(W + "tbl")
            rows = table_rows(template)
            self.assertEqual(rows[0][1], example_date)
            rows[0][1] = ""
            self.assertEqual(rows, BASELINE["纸样行"])
            self.assertEqual(grid_spans(template), BASELINE["纸样各行跨列数"])
        self.assertIn("水印内容为" + BASELINE["成品水印"], self.line("- 取还登记完成后"))

    def test_export_columns_and_sort_key(self):
        export_table = self.online.findall(W + "tbl")[1]
        self.assertEqual(table_rows(export_table), [BASELINE["Excel列序"]])
        self.assertIn("按照" + BASELINE["Excel主排序字段"] + "排序", self.line("- 支持一键导出"))

    def test_form_fields_and_listed_reasons(self):
        field_line = self.line("- 表单字段")
        field_text = re.sub(r"（[^）]*）", "", field_line.partition("：")[2]).rstrip("；")
        self.assertEqual(field_text.split("、"), BASELINE["线上申请字段"])
        reason_line = self.line("- 申请原因做成")
        reasons = re.search(r"（(.+?)等）", reason_line).group(1).split("、")
        self.assertEqual(reasons, BASELINE["列举的申请原因"])
        self.assertIn('选"其他"可补充说明', reason_line)

    def test_roles_and_default_numbers(self):
        role_lines = [line for line in self.lines if re.match(r"^[1-4]\. .+?：", line)]
        roles = [line.split("：", 1)[0].split(". ", 1)[1] for line in role_lines]
        self.assertEqual(roles, BASELINE["角色"])
        self.assertIn(f"默认 {BASELINE['设备管理员默认人数']} 人，可增减", role_lines[1])
        self.assertEqual(BASELINE["审批级数"], 1)
        self.assertIn("一级审批", role_lines[2])

    def test_allowed_window_and_quick_periods(self):
        line = self.line("- 取设备时间与还设备时间").replace("：", ":")
        times = [f"{int(hour):02d}:{minute}" for hour, minute in re.findall(r"(\d{1,2}):(\d{2})", line)]
        names = re.search(r"快速选择，(.+?)取还", line).group(1).split("、")
        self.assertEqual(times[:2], BASELINE["取还时分范围"])
        self.assertEqual(len(times[2:]), 2 * len(names))
        periods = dict(zip(names, [times[i:i + 2] for i in range(2, len(times), 2)]))
        self.assertEqual(periods, BASELINE["快捷时段"])


if __name__ == "__main__":
    unittest.main()
