"""1.4.0 专项测试：人员绑柜自动带出、跨楼层合单(7-8)、PDF/Word双格式与放大水印、密码复杂度及手机柜记录核对防漏提。"""

import base64
from io import BytesIO
import shutil
import subprocess
import unittest
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from cabinet import auth, exports
from tests.test_acceptance_http import read_form, workbook
from tests.test_business import APIHarness


class V14FeaturesAndReconcileTests(APIHarness):
    def test_v31_roster_maintains_cabinet_for_all_roles_without_privilege_escalation(self):
        # Device admin f (has roster=True, admin=False) can bind cabinet floor/door/code for ordinary AND approver/admin users
        updated_approver = self.ok(
            self.req("f", "PATCH", "/people/e", {"floor": "7楼", "door": "008", "cabinetCode": "001098290"})
        )
        self.assertEqual(
            (updated_approver["floor"], updated_approver["door"], updated_approver["cabinetCode"]),
            ("7", "008", "001098290"),
        )
        updated_applicant = self.ok(
            self.req("f", "PATCH", "/people/a", {"floor": "7", "door": "018", "cabinetCode": "001349947"})
        )
        self.assertEqual((updated_applicant["floor"], updated_applicant["door"]), ("7", "018"))

        # Roster user f MUST NOT be able to alter role flags or edit name/dept/active of a role-holder
        self.bad(self.req("f", "PATCH", "/people/e", {"approve": False}), (403,))
        self.bad(self.req("f", "PATCH", "/people/e", {"name": "篡改姓名"}), (403,))
        self.bad(self.req("f", "PATCH", "/people/e", {"active": False}), (403,))
        self.bad(self.req("f", "PATCH", "/people/a", {"admin": True}), (403,))
        # Ordinary user a cannot maintain people
        self.bad(self.req("a", "PATCH", "/people/b", {"floor": "7", "door": "019"}), (403,))

    def test_v32_auto_derive_bound_doors_and_preserve_historical_snapshot(self):
        self.ok(self.req("s", "PATCH", "/people/b", {"floor": "7", "door": "019"}))
        self.ok(self.req("s", "PATCH", "/people/c", {"floor": "8", "door": "007"}))

        # Submit order without explicit floor/door -> automatically derived from users b & c!
        order = self.ok(
            self.req(
                "a",
                "POST",
                "/orders",
                {
                    "users": ["b", "c"],
                    "approver": "e",
                    "handler": "f",
                    "start": "2026-12-04",
                    "end": "2026-12-04",
                    "take": "09:30",
                    "back": "11:30",
                    "reason": "客户接待",
                },
            )
        )
        self.assertEqual(order["floor"], "7-8")
        self.assertEqual(order["floors"], ["7", "8"])
        self.assertEqual(order["door"], "7-019、8-007")
        self.assertFalse(order["doorCountMismatch"])
        self.act("e", order, "approve")

        # Later person b changes cabinet to 8楼 030; historical order & exports MUST keep original 7-8 / 7-019、8-007!
        self.ok(self.req("s", "PATCH", "/people/b", {"floor": "8", "door": "030"}))
        reloaded = self.ok(self.req("b", "GET", f"/orders/{order['id']}?view=mine"))
        self.assertEqual((reloaded["floor"], reloaded["door"]), ("7-8", "7-019、8-007"))
        ledger_rows = workbook(self.req("f", "POST", "/exports/ledger", {}).body)
        self.assertEqual(ledger_rows[1][3:5], ["7-8", "7-019、8-007"])

    def test_v33_cross_floor_same_door_number_and_single_floor_search(self):
        # 7-002 and 8-002 share the same door string "002" on different floors; duplicate 7-002 is strictly rejected!
        self.bad(
            self.req(
                "a",
                "POST",
                "/orders",
                {
                    "users": ["b", "c", "d"],
                    "approver": "e",
                    "handler": "f",
                    "start": "2026-11-28",
                    "end": "2026-12-02",
                    "take": "09:30",
                    "back": "15:00",
                    "doorItems": [
                        {"floor": "7楼", "door": "002"},
                        {"floor": "8", "door": "002"},
                        {"floor": "7", "door": "002"},
                    ],
                    "reason": "同业来访",
                },
            ),
            (400,),
        )
        created = self.ok(
            self.req(
                "a",
                "POST",
                "/orders",
                {
                    "users": ["b", "c"],
                    "approver": "e",
                    "handler": "f",
                    "start": "2026-11-28",
                    "end": "2026-12-02",
                    "take": "09:30",
                    "back": "15:00",
                    "doorItems": [
                        {"floor": "7楼", "door": "002"},
                        {"floor": "8", "door": "002"},
                    ],
                    "reason": "同业来访",
                },
            )
        )
        approved = self.act("e", created, "approve")
        self.assertEqual(approved["floor"], "7-8")
        self.assertEqual(approved["door"], "7-002、8-002")

        # Search by single floor "7", single floor "8", combined "7-8", door "002", "7-002", or "8-002" all hit!
        for fl in ("7", "7楼", "8", "7-8"):
            self.assertEqual(self.ids("f", "ledger", floor=fl), [approved["id"]], fl)
        self.assertEqual(self.ids("f", "ledger", floor="9"), [])
        for dr in ("002", "7-002", "8-002", "7楼002", "8楼002"):
            self.assertEqual(self.ids("f", "ledger", door=dr), [approved["id"]], dr)
        # Cross-month date interval overlap: filtering December (2026-12-01..2026-12-31) hits 11-28..12-02 order!
        self.assertEqual(self.ids("f", "ledger", **{"from": "2026-12-01", "to": "2026-12-31"}), [approved["id"]])

    def test_v34_pdf_and_docx_dual_export_enlarged_watermark_and_strict_approved_scope(self):
        # 1 auto-approved cross-floor order (3 applicants -> 3 distinct floor-prefixed doors), 1 manual-approved order, 1 pending, 1 rejected
        o_auto = self.act(
            "e",
            self.ok(
                self.req(
                    "a",
                    "POST",
                    "/orders",
                    {
                        "users": ["a", "b", "c"],
                        "approver": "e",
                        "handler": "f",
                        "start": "2026-12-04",
                        "end": "2026-12-05",
                        "take": "09:30",
                        "back": "11:30",
                        "doorItems": [
                            {"floor": "7", "door": "001"},
                            {"floor": "7", "door": "002"},
                            {"floor": "8", "door": "005"},
                        ],
                        "reason": "其他",
                        "note": "跨楼层联合调研与外部筛查验证归档测试",
                    },
                )
            ),
            "approve",
        )
        o_manual = self.act("e", self.create("b", take="10:00", back="11:00"), "approve")
        o_pending = self.create("c", take="10:15", back="11:15")
        o_rejected = self.act("e", self.create("d", take="10:20", back="11:20"), "reject", note="不予批准")

        # Strict scope: pending and rejected MUST be refused in both pdf and docx formats
        for fmt in ("pdf", "docx"):
            for forbidden in (o_pending["id"], o_rejected["id"]):
                res = self.req("m", "POST", "/exports/papers", {"view": "ledger", "ids": [forbidden], "format": fmt})
                self.assertIn(res.status, (404, 409))

        # Single PDF export
        pdf_res = self.req("m", "POST", "/exports/papers", {"view": "ledger", "ids": [o_auto["id"]], "format": "pdf"})
        self.assertEqual(pdf_res.status, 200)
        self.assertEqual(pdf_res.headers["content-type"], "application/pdf")
        self.assertTrue(pdf_res.body.startswith(b"%PDF-1.4"))
        self.assertIn(b"/Subtype /Image", pdf_res.body)
        self.assertIn(b"/SMask", pdf_res.body)
        if shutil.which("pdftotext"):
            proc = subprocess.run(["pdftotext", "-", "-"], input=pdf_res.body, stdout=subprocess.PIPE, check=True)
            extracted = proc.stdout.decode("utf-8")
            for expected_text in ("临时开柜审批表", "2026/12/04 至 2026/12/05", "7-8 楼", "7-001", "7-002", "8-005", "林清、方可、陈思", "周宁", "王岚"):
                self.assertIn(expected_text, extracted)

        # Batch PDF ZIP export (includes both auto and manual approved orders!)
        zip_res = self.req(
            "f", "POST", "/exports/papers", {"view": "ledger", "ids": [o_auto["id"], o_manual["id"]], "format": "pdf"}
        )
        self.assertEqual(zip_res.status, 200)
        self.assertEqual(zip_res.headers["content-type"], "application/zip")
        with ZipFile(BytesIO(zip_res.body)) as z:
            self.assertEqual(
                sorted(z.namelist()),
                sorted([f"临时开柜审批表-{o_auto['id']}.pdf", f"临时开柜审批表-{o_manual['id']}.pdf"]),
            )
            for member in z.namelist():
                self.assertTrue(z.read(member).startswith(b"%PDF-1.4"))

        # Verify enlarged Word watermark extent in .docx export
        docx_res = self.req("m", "POST", "/exports/papers", {"view": "ledger", "ids": [o_auto["id"]], "format": "docx"})
        self.assertEqual(docx_res.status, 200)
        form = read_form(docx_res.body)
        self.assertTrue(form["water"])
        self.assertEqual(form["rows"][2], ["保管柜楼层：", "7-8 楼", "柜门号码：", "7-001、7-002、8-005"])
        with ZipFile(BytesIO(docx_res.body)) as z:
            doc_xml = z.read("word/document.xml").decode("utf-8")
            self.assertIn('cx="4880000" cy="2218000"', doc_xml)

    def test_v35_password_complexity_weak_passwords_and_legacy_hash_compatibility(self):
        for weak in ("short1!", "1234567890", "abcdefghij", "password123", "aaaaaaaa11", "newuser123"):
            with self.subTest(weak=weak):
                uid = "newuser123" if weak == "newuser123" else "a"
                if uid == "newuser123" and not any(p["id"] == uid for p in self.ok(self.req("s", "GET", "/people"))):
                    self.ok(self.req("s", "POST", "/people", {"id": uid, "name": "测试员", "dept": "测试部"}))
                res = self.req("s", "POST", f"/people/{uid}/password", {"newPassword": weak})
                self.assertEqual(res.status, 422)

        # Valid complex 8-char password succeeds
        self.ok(self.req("s", "POST", "/people/b", {"name": "方可"}) if False else self.req("s", "POST", "/people/b/password", {"newPassword": "Safe88!x"}))
        self.login("b", "Safe88!x")

        # Legacy 600,000-round PBKDF2 hash remains 100% compatible
        import hashlib
        salt = b"0123456789abcdef"
        digest = hashlib.pbkdf2_hmac("sha256", b"LegacyPass99", salt, 600_000)
        legacy_encoded = f"pbkdf2_sha256$600000${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"
        self.assertTrue(auth.matches("LegacyPass99", legacy_encoded))
        self.assertFalse(auth.matches("WrongPass99", legacy_encoded))

    def test_v37_v38_reconcile_real_sample_photo_admin_open_and_approval_matching(self):
        # Set up employees matching the real 2026/08/26 cabinet record sample photo!
        staff = [
            ("guoxialin", "郭夏霖", "7", "5", "001349947"),
            ("zhaolinxi", "赵蔺玺", "7", "23", "001419111"),
            ("gaoyunfei", "高云飞", "7", "21", "001098290"),
            ("wangzhongjie", "王中杰", "7", "13", "001333343"),
            ("zhangru", "张茹", "7", "4", "000953423"),
            ("duanyiming", "段一鸣", "7", "25", "0001652112"),
            ("guanrundan", "关闰丹", "7", "6", "001336429"),
        ]
        for uid, name, fl, dr, code in staff:
            self.ok(
                self.req(
                    "s",
                    "POST",
                    "/people",
                    {"id": uid, "name": name, "dept": "投资交易部", "floor": fl, "door": dr, "cabinetCode": code},
                )
            )

        # Build the exact 2026/08/26 table from the user's sample image (including Zhang Ru's 11:31:50/11:31:54,
        # Wang Duo's 13:35:40 管理员验证 with empty box, and 管理员 13:35:49 管理员开 box 23!)
        header = ["记录id", "操作时间", "用户编号", "用户姓名", "操作类型", "开箱类型", "打开箱柜", "操作截图地址"]
        sample_rows = [
            ["31826", "2026/08/26 15:04:23", "001349947", "郭夏霖", "取", "人脸验证", "5", "/mnt/sdcard/face_record/1.jpg"],
            ["31825", "2026/08/26 15:01:01", "001419111", "赵蔺玺", "取", "人脸验证", "23", "/mnt/sdcard/face_record/2.jpg"],
            ["31824", "2026/08/26 15:00:55", "001098290", "高云飞", "取", "人脸验证", "21", "/mnt/sdcard/face_record/3.jpg"],
            ["31823", "2026/08/26 15:00:48", "001333343", "王中杰", "取", "人脸验证", "13", "/mnt/sdcard/face_record/4.jpg"],
            ["31822", "2026/08/26 15:00:43", "000953423", "张茹", "取", "人脸验证", "4", "/mnt/sdcard/face_record/5.jpg"],
            ["31821", "2026/08/26 15:00:31", "0001652112", "段一鸣", "取", "人脸验证", "25", "/mnt/sdcard/face_record/6.jpg"],
            ["31820", "2026/08/26 15:00:18", "001336429", "关闰丹", "取", "人脸验证", "6", "/mnt/sdcard/face_record/7.jpg"],
            ["31819", "2026/08/26 13:35:49", "0000_manager_te", "管理员", "管理员开", "管理员开柜", "23", ""],
            ["31818", "2026/08/26 13:35:40", "1", "王铎1", "管理员验证", "", "", "/mnt/sdcard/face_record/admin.jpg"],
            ["31817", "2026/08/26 13:05:13", "001336429", "关闰丹", "存", "人脸验证", "6", "/mnt/sdcard/face_record/8.jpg"],
            ["31816", "2026/08/26 12:42:28", "001098290", "高云飞", "存", "人脸验证", "21", "/mnt/sdcard/face_record/9.jpg"],
            ["31815", "2026/08/26 12:41:32", "0001652112", "段一鸣", "存", "人脸验证", "25", "/mnt/sdcard/face_record/10.jpg"],
            ["31814", "2026/08/26 12:39:34", "001349947", "郭夏霖", "存", "人脸验证", "5", "/mnt/sdcard/face_record/11.jpg"],
            ["31813", "2026/08/26 12:15:36", "001333343", "王中杰", "存", "人脸验证", "13", "/mnt/sdcard/face_record/12.jpg"],
            ["31812", "2026/08/26 11:33:10", "001336429", "关闰丹", "取", "人脸验证", "6", "/mnt/sdcard/face_record/13.jpg"],
            ["31811", "2026/08/26 11:32:55", "001333343", "王中杰", "取", "人脸验证", "13", "/mnt/sdcard/face_record/14.jpg"],
            ["31810", "2026/08/26 11:32:30", "001419111", "赵蔺玺", "取", "人脸验证", "23", "/mnt/sdcard/face_record/15.jpg"],
            ["31809", "2026/08/26 11:32:20", "001349947", "郭夏霖", "取", "人脸验证", "5", "/mnt/sdcard/face_record/16.jpg"],
            ["31808", "2026/08/26 11:31:54", "000953423", "张茹", "存", "人脸验证", "4", "/mnt/sdcard/face_record/17.jpg"],
            ["31807", "2026/08/26 11:31:50", "000953423", "张茹", "取", "人脸验证", "4", "/mnt/sdcard/face_record/18.jpg"],
            ["31806", "2026/08/26 11:31:36", "0001652112", "段一鸣", "取", "人脸验证", "25", "/mnt/sdcard/face_record/19.jpg"],
            ["31805", "2026/08/26 11:31:23", "001098290", "高云飞", "取", "人脸验证", "21", "/mnt/sdcard/face_record/20.jpg"],
            ["31804", "2026/08/26 09:27:29", "001419111", "赵蔺玺", "存", "人脸验证", "23", "/mnt/sdcard/face_record/21.jpg"],
            ["31803", "2026/08/26 09:25:57", "001349947", "郭夏霖", "存", "人脸验证", "5", "/mnt/sdcard/face_record/22.jpg"],
            ["31802", "2026/08/26 09:14:15", "001336429", "关闰丹", "存", "人脸验证", "6", "/mnt/sdcard/face_record/23.jpg"],
            ["31801", "2026/08/26 09:07:41", "001098290", "高云飞", "存", "人脸验证", "21", "/mnt/sdcard/face_record/24.jpg"],
            ["31800", "2026/08/26 09:07:32", "0001652112", "段一鸣", "存", "人脸验证", "25", "/mnt/sdcard/face_record/25.jpg"],
            ["31799", "2026/08/26 08:37:29", "001333343", "王中杰", "存", "人脸验证", "13", "/mnt/sdcard/face_record/26.jpg"],
            ["31798", "2026/08/26 08:27:55", "000953423", "张茹", "存", "人脸验证", "4", "/mnt/sdcard/face_record/27.jpg"],
        ]
        xlsx_bytes = exports.build_xlsx("手机柜记录", [header, *sample_rows])
        b64 = base64.b64encode(xlsx_bytes).decode("ascii")

        # Permission check: ordinary user a and pure approver e cannot call /reconcile/analyze
        for denied_uid in ("a", "e"):
            self.bad(
                self.req(denied_uid, "POST", "/reconcile/analyze", {"files": [{"name": "7楼.xlsx", "contentBase64": b64}]}),
                (403,),
            )

        # 1. Analyze before any online approval exists:
        # 6 employees are normal (存=2, 取=2, 0 window ops); 赵蔺玺 has 存=1, 取=2 + 13:35:49 管理员开(23号) -> missing!
        # 王铎1 管理员验证 is filtered (adminAuthCount == 1)
        res = self.ok(
            self.req("f", "POST", "/reconcile/analyze", {"files": [{"name": "7楼记录.xlsx", "floor": "7", "contentBase64": b64}]})
        )
        self.assertEqual(res["adminAuthCount"], 1)
        self.assertEqual(res["counts"], {"total": 7, "missing": 1, "covered": 0, "normal": 6})
        zhao = next(it for it in res["items"] if it["userName"] == "赵蔺玺")
        self.assertEqual((zhao["verdict"], zhao["depositCount"], zhao["takeCount"], zhao["adminOpenCount"]), ("missing", 1, 2, 1))
        self.assertTrue(any("13:35:49" in op for op in zhao["afternoonOps"]))

        # 2. Submit a PENDING afternoon order for 赵蔺玺 -> still "missing", with pending order hint!
        pending_order = self.create(
            "a",
            users=["zhaolinxi"],
            start="2026-08-26",
            end="2026-08-26",
            take="13:30",
            back="15:00",
            floor="7",
            door="23",
            reason="外出办事",
        )
        res_pending = self.ok(
            self.req("f", "POST", "/reconcile/analyze", {"files": [{"name": "7楼记录.xlsx", "floor": "7", "contentBase64": b64}]})
        )
        zhao_pending = next(it for it in res_pending["items"] if it["userName"] == "赵蔺玺")
        self.assertEqual(zhao_pending["verdict"], "missing")
        self.assertIn(pending_order["id"], zhao_pending["hint"])

        # 3. Approve 赵蔺玺's afternoon order -> now becomes "covered" (已审批报备), 0 missing!
        self.act("e", pending_order, "approve")
        res_approved = self.ok(
            self.req("m", "POST", "/reconcile/analyze", {"files": [{"name": "7楼记录.xlsx", "floor": "7", "contentBase64": b64}]})
        )
        self.assertEqual(res_approved["counts"], {"total": 7, "missing": 0, "covered": 1, "normal": 6})

        # 4. Turn on includeRoster=True with an additional bound person (b -> 8楼 019) who had 0 records on 2026-08-26:
        self.ok(self.req("s", "PATCH", "/people/b", {"floor": "8", "door": "019"}))
        # Give person b ONLY a morning approved order (09:30-11:30), while b had 0 deposits all day -> afternoon still missing!
        half_order = self.create(
            "a", users=["b"], start="2026-08-26", end="2026-08-26", take="09:30", back="11:30", floor="8", door="019"
        )
        self.act("e", half_order, "approve")
        res_roster = self.ok(
            self.req(
                "f",
                "POST",
                "/reconcile/analyze",
                {"files": [{"name": "7楼记录.xlsx", "floor": "7", "contentBase64": b64}], "includeRoster": True},
            )
        )
        b_item = next(it for it in res_roster["items"] if it["accountId"] == "b")
        self.assertEqual((b_item["depositCount"], b_item["takeCount"], b_item["verdict"]), (0, 0, "missing"))
        self.assertIn("缺少下午时段", b_item["hint"])

        # Add afternoon approval for b as well -> now full day is covered!
        pm_order = self.create(
            "a", users=["b"], start="2026-08-26", end="2026-08-26", take="13:30", back="15:00", floor="8", door="019"
        )
        self.act("e", pm_order, "approve")
        res_full = self.ok(
            self.req(
                "f",
                "POST",
                "/reconcile/analyze",
                {"files": [{"name": "7楼记录.xlsx", "floor": "7", "contentBase64": b64}], "includeRoster": True},
            )
        )
        self.assertEqual(next(it for it in res_full["items"] if it["accountId"] == "b")["verdict"], "covered")

        # 5. Export reconciliation report Excel
        rep = self.req(
            "f",
            "POST",
            "/reconcile/export",
            {"files": [{"name": "7楼记录.xlsx", "floor": "7", "contentBase64": b64}], "includeRoster": True},
        )
        self.assertEqual(rep.status, 200)
        rep_rows = workbook(rep.body)
        self.assertEqual(rep_rows[0][0], "核对日期")
        self.assertEqual(len(rep_rows), 1 + 8)

    def test_v39_reconcile_sparse_xlsx_gb18030_csv_html_xls_and_multi_floor_same_box(self):
        # 7楼 box 10 -> person b; 8楼 box 10 -> person c
        self.ok(self.req("s", "PATCH", "/people/b", {"floor": "7", "door": "10"}))
        self.ok(self.req("s", "PATCH", "/people/c", {"floor": "8", "door": "10"}))

        # File 1: GB18030 encoded CSV for Floor 7 (with admin open on box 10 at 10:15:00!)
        csv_gbk = (
            "记录id,操作时间,用户编号,用户姓名,操作类型,开箱类型,打开箱柜\n"
            "1,2026/09/01 09:10:00,U1,方可,存,人脸验证,10\n"
            "2,2026/09/01 10:15:00,M0,管理员,管理员开,管理员开柜,10\n"
            "3,2026/09/01 11:35:00,U1,方可,取,人脸验证,10\n"
            "4,2026/09/01 13:10:00,U1,方可,存,人脸验证,10\n"
            "5,2026/09/01 15:05:00,U1,方可,取,人脸验证,10\n"
        ).encode("gb18030")

        # File 2: HTML pseudo-.xls for Floor 8 (person c normal 2 deposits + 2 takes on box 10)
        html_xls = """<html><body><table>
        <tr><th>操作时间</th><th>用户姓名</th><th>操作类型</th><th>打开箱柜</th></tr>
        <tr><td>2026-09-01 09:00:00</td><td>陈思</td><td>存</td><td>10</td></tr>
        <tr><td>2026-09-01 11:31:00</td><td>陈思</td><td>取</td><td>10</td></tr>
        <tr><td>2026-09-01 13:20:00</td><td>陈思</td><td>存</td><td>10</td></tr>
        <tr><td>2026-09-01 15:02:00</td><td>陈思</td><td>取</td><td>10</td></tr>
        </table></body></html>""".encode("utf-8")

        res = self.ok(
            self.req(
                "m",
                "POST",
                "/reconcile/analyze",
                {
                    "files": [
                        {"name": "7楼导出.csv", "floor": "7", "contentBase64": base64.b64encode(csv_gbk).decode()},
                        {"name": "8楼导出.xls", "floor": "8", "contentBase64": base64.b64encode(html_xls).decode()},
                    ]
                },
            )
        )
        by_user = {it["userName"]: it for it in res["items"]}
        # Floor 7 box 10 admin open at 10:15 attributed ONLY to 方可 (missing), while Floor 8 box 10 陈思 is normal!
        self.assertEqual(by_user["方可"]["verdict"], "missing")
        self.assertEqual(by_user["方可"]["adminOpenCount"], 1)
        self.assertEqual(by_user["陈思"]["verdict"], "normal")
        self.assertEqual(by_user["陈思"]["adminOpenCount"], 0)

        # Binary OLE2 .xls header returns clean 400 guidance
        ole2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
        err = self.bad(
            self.req(
                "m",
                "POST",
                "/reconcile/analyze",
                {"files": [{"name": "legacy.xls", "contentBase64": base64.b64encode(ole2).decode()}]},
            ),
            (400,),
        )
        self.assertEqual(err["code"], "UNSUPPORTED_BINARY_XLS")

    def test_v40_pure_device_cabinet_mapping_atomic_swap_and_1to1_uniqueness(self):
        # Create a pure device manager (device=True ONLY, without roster/ledger/admin)
        self.ok(self.req("s", "POST", "/people", {"id": "puredev", "name": "纯设备员", "dept": "设备部", "device": True}))
        self.ok(self.req("s", "POST", "/people/puredev/password", {"newPassword": "EquipMgr#9026"}))
        self.login("puredev", "EquipMgr#9026")
        # Also create a pure ledger user
        self.ok(self.req("s", "POST", "/people", {"id": "pureled", "name": "纯台账员", "dept": "台账部", "ledger": True}))
        self.ok(self.req("s", "POST", "/people/pureled/password", {"newPassword": "LedgerViewer#9026"}))
        self.login("pureled", "LedgerViewer#9026")

        # Pure device manager CAN access GET/POST /cabinets, CANNOT access /people mutation!
        self.bad(self.req("puredev", "PATCH", "/people/a", {"floor": "7", "door": "001"}), (403,))
        # Ordinary user a, pure approver e, and pure ledger cannot access /cabinets
        for uid in ("a", "e", "pureled"):
            self.bad(self.req(uid, "GET", "/cabinets"), (403,))
            self.bad(self.req(uid, "POST", "/cabinets", {"mappings": [{"id": "a", "cabinetDoor": "7-001"}]}), (403,))

        # Pure device assigns 7-001 (from "7-1"), 7-002, and 8-001 (same door 001 on floor 8!)
        mapped = self.ok(
            self.req(
                "puredev",
                "POST",
                "/cabinets",
                {
                    "mappings": [
                        {"id": "a", "cabinetDoor": "7-1", "cabinetCode": "C001"},
                        {"id": "b", "floor": "7楼", "door": "2", "cabinetCode": "C002"},
                        {"id": "c", "cabinetDoor": "8-1", "cabinetCode": "C801"},
                    ]
                },
            )
        )
        self.assertEqual(mapped["summary"]["mappedCount"], 3)
        by_id = {it["id"]: it for it in mapped["items"]}
        self.assertEqual(by_id["a"]["cabinetDoor"], "7-001")
        self.assertEqual(by_id["b"]["cabinetDoor"], "7-002")
        self.assertEqual(by_id["c"]["cabinetDoor"], "8-001")

        # Duplicate cabinet assignment (d -> 7-001, or batch collision) MUST fail with 409 CABINET_OCCUPIED!
        dup1 = self.bad(self.req("puredev", "POST", "/cabinets", {"mappings": [{"id": "d", "cabinetDoor": "7-001"}]}), (409,))
        self.assertEqual(dup1["code"], "CABINET_OCCUPIED")
        dup2 = self.bad(self.req("s", "PATCH", "/people/d", {"floor": "7", "door": "1"}), (409,))
        self.assertEqual(dup2["code"], "CABINET_OCCUPIED")

        # Atomic SWAP between a (7-001) and b (7-002) succeeds cleanly in a single transaction!
        swapped = self.ok(
            self.req(
                "puredev",
                "POST",
                "/cabinets",
                {"mappings": [{"id": "a", "cabinetDoor": "7-002"}, {"id": "b", "cabinetDoor": "7-001"}]},
            )
        )
        by_id_after = {it["id"]: it for it in swapped["items"]}
        self.assertEqual((by_id_after["a"]["cabinetDoor"], by_id_after["b"]["cabinetDoor"]), ("7-002", "7-001"))

        # Unbind b -> 7-001 becomes free and can now be assigned to d!
        self.ok(self.req("puredev", "POST", "/cabinets", {"mappings": [{"id": "b", "cabinetDoor": ""}]}))
        reassigned = self.ok(self.req("puredev", "POST", "/cabinets", {"mappings": [{"id": "d", "cabinetDoor": "7-001"}]}))
        by_id_final = {it["id"]: it for it in reassigned["items"]}
        self.assertEqual((by_id_final["b"]["cabinetDoor"], by_id_final["d"]["cabinetDoor"]), ("", "7-001"))

    def test_v41_screenshot_comma_doors_same_period_and_cross_order_cabinet_lock(self):
        # 1. Exact client screenshot scenario: 3 applicants on floor 7 typing "1, 2, 3" -> formatted as 7-001、7-002、7-003!
        order3 = self.ok(
            self.req(
                "a",
                "POST",
                "/orders",
                {
                    "users": ["b", "c", "d"],
                    "approver": "e",
                    "handler": "f",
                    "start": "2026-11-26",
                    "end": "2026-11-26",
                    "take": "09:30",
                    "back": "15:00",
                    "floor": "7",
                    "door": "1, 2, 3",
                    "reason": "会议使用",
                },
            )
        )
        self.assertEqual(order3["floor"], "7")
        self.assertEqual(order3["doors"], ["7-001", "7-002", "7-003"])
        self.assertEqual(order3["door"], "7-001、7-002、7-003")
        self.act("e", order3, "approve")
        sheet = read_form(
            self.req("m", "POST", "/exports/papers", {"view": "ledger", "ids": [order3["id"]], "format": "docx"}).body
        )
        self.assertEqual(sheet["rows"][2], ["保管柜楼层：", "7 楼", "柜门号码：", "7-001、7-002、7-003"])

        # 2. Cross-order cabinet lock: during 2026-11-26 09:30-15:00, 7-001 is occupied by b;
        # another person a CANNOT apply for 7-001 in an overlapping slot (10:00-11:00)!
        occ = self.bad(
            self.req(
                "a",
                "POST",
                "/orders",
                self.payload("a", start="2026-11-26", end="2026-11-26", take="10:00", back="11:00", floor="7", door="001"),
            ),
            (409,),
        )
        self.assertEqual(occ["code"], "CABINET_OCCUPIED")

        # 3. Same-time-period & valid interval checks:
        # take == back (10:00-10:00), back < take on single-day AND multi-day, and per-item mismatched periods are all rejected!
        for bad_time_payload in [
            self.payload("a", start="2026-11-27", end="2026-11-27", take="10:00", back="10:00", door="051"),
            self.payload("a", start="2026-11-27", end="2026-11-27", take="14:00", back="10:00", door="051"),
            self.payload("a", start="2026-11-27", end="2026-11-29", take="14:00", back="10:00", door="051"),
            {
                "users": ["b", "c"],
                "approver": "e",
                "handler": "f",
                "start": "2026-11-27",
                "end": "2026-11-27",
                "take": "09:30",
                "back": "11:30",
                "doorItems": [
                    {"floor": "7", "door": "061", "take": "09:30", "back": "11:30"},
                    {"floor": "7", "door": "062", "take": "13:30", "back": "15:00"},
                ],
                "reason": "会议使用",
            },
            {
                "users": [{"id": "b", "take": "09:30"}, {"id": "c", "take": "13:30"}],
                "approver": "e",
                "handler": "f",
                "start": "2026-11-27",
                "end": "2026-11-27",
                "take": "09:30",
                "back": "11:30",
                "doors": ["7-061", "7-062"],
                "reason": "会议使用",
            },
        ]:
            self.bad(self.req("a", "POST", "/orders", bad_time_payload), (400,))

    def test_v42_deactivation_releases_cabinet_reactivation_guard_and_reconcile_linkage(self):
        # Bind b -> 7-015, then deactivate b -> 7-015 is released for active user c!
        self.ok(self.req("f", "POST", "/cabinets", {"mappings": [{"id": "b", "cabinetDoor": "7-015"}]}))
        self.ok(self.req("s", "PATCH", "/people/b", {"active": False}))
        self.ok(self.req("f", "POST", "/cabinets", {"mappings": [{"id": "c", "cabinetDoor": "7-015"}]}))

        # Re-activating b while c holds 7-015 MUST fail with 409 CABINET_OCCUPIED!
        react_err = self.bad(self.req("s", "PATCH", "/people/b", {"active": True}), (409,))
        self.assertEqual(react_err["code"], "CABINET_OCCUPIED")

        # Re-activating b while simultaneously assigning b a free door 7-016 succeeds!
        react_ok = self.ok(self.req("s", "PATCH", "/people/b", {"active": True, "cabinetDoor": "7-016"}))
        self.assertEqual((react_ok["active"], react_ok["cabinetDoor"]), (True, "7-016"))

        # Verify mapped ownership guard on order creation: a cannot use c's mapped 7-015, and c cannot apply with 7-099!
        self.bad(self.req("a", "POST", "/orders", self.payload("a", floor="7", door="015")), (400,))
        self.bad(self.req("c", "POST", "/orders", self.payload("c", floor="7", door="099")), (400,))

        # Reconcile linkage: admin open on Floor 7 Box 15 attributes directly to c (陈思) and displays "7-015"!
        csv_text = (
            "记录id,操作时间,用户编号,用户姓名,操作类型,开箱类型,打开箱柜\n"
            "1,2026-10-12 10:20:00,,管理员,管理员开,管理员开柜,15\n"
        )
        rec = self.ok(
            self.req(
                "f",
                "POST",
                "/reconcile/analyze",
                {"files": [{"name": "7楼.csv", "floor": "7", "contentBase64": base64.b64encode(csv_text.encode()).decode()}]},
            )
        )
        self.assertEqual(len(rec["items"]), 1)
        self.assertEqual((rec["items"][0]["accountId"], rec["items"][0]["boxDisplay"]), ("c", "7-015"))

    def test_v43_person_edit_floor_without_door_and_duplicate_cabinet_intercept(self):
        # 1. Selecting floor without filling door in /people MUST be rejected explicitly
        self.bad(self.req("s", "PATCH", "/people/a", {"floor": "7", "door": ""}), (400,))
        self.bad(self.req("s", "PATCH", "/people/a", {"floor": "7"}), (400,))

        # 2. Bind a -> 7-001; attempting to bind b (or inactive x, or newly created user) to 7-001 MUST fail with 409 CABINET_OCCUPIED
        bound_a = self.ok(self.req("s", "PATCH", "/people/a", {"floor": "7", "door": "1"}))
        self.assertEqual(bound_a["cabinetDoor"], "7-001")

        for dup_payload in (
            {"floor": "7", "door": "001"},
            {"floor": "7楼", "door": "1"},
            {"cabinetDoor": "7-001"},
        ):
            err = self.bad(self.req("s", "PATCH", "/people/b", dup_payload), (409,))
            self.assertEqual(err["code"], "CABINET_OCCUPIED")
            self.assertIn("7-001", err["message"])

        # Even editing an inactive person to claim 7-001 is intercepted
        self.ok(self.req("s", "POST", "/people", {"id": "inact", "name": "停用员", "dept": "历史部", "active": False}))
        err_inactive = self.bad(self.req("s", "PATCH", "/people/inact", {"floor": "7", "door": "001"}), (409,))
        self.assertEqual(err_inactive["code"], "CABINET_OCCUPIED")
        # Creating a brand-new person claiming 7-001 is also intercepted
        err_new = self.bad(
            self.req("s", "POST", "/people", {"id": "newdup", "name": "重柜测试", "dept": "测试部", "floor": "7", "door": "001"}),
            (409,),
        )
        self.assertEqual(err_new["code"], "CABINET_OCCUPIED")

        # 3. Switching a from 7-001 to 8-001 releases 7-001 so b can bind 7-001 while a keeps 8-001!
        moved_a = self.ok(self.req("s", "PATCH", "/people/a", {"floor": "8"}))
        self.assertEqual(moved_a["cabinetDoor"], "8-001")
        bound_b = self.ok(self.req("s", "PATCH", "/people/b", {"floor": "7", "door": "001"}))
        self.assertEqual(bound_b["cabinetDoor"], "7-001")
        # Unbinding b via empty floor & door clears both
        unbound_b = self.ok(self.req("s", "PATCH", "/people/b", {"floor": "", "door": ""}))
        self.assertEqual((unbound_b["floor"], unbound_b["door"], unbound_b["cabinetDoor"]), ("", "", ""))


if __name__ == "__main__":
    unittest.main()
