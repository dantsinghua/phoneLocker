"""开发者回归：账号交接、当前权限下的单笔幂等回执。"""

import tempfile
import unittest
from pathlib import Path

from cabinet import auth, database, domain
from cabinet.errors import APIError


class DomainInvariants(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "domain.sqlite3"
        database.initialize(path)
        self.db = database.connect(path)
        self.addCleanup(self.db.close)
        self.db.execute("BEGIN IMMEDIATE")
        self.db.execute(
            "INSERT INTO accounts(id,name,dept,admin,password_hash) VALUES(?,?,?,1,?)",
            ("admin", "后台", "管理", auth.credential("test-only-passphrase")),
        )

    def person(self, login, **flags):
        return domain.save_person(self.db, "admin", None, {
            "id": login, "name": login, "dept": "测试部门", **flags})

    def test_new_manager_must_have_credentials_before_last_manager_handoff(self):
        self.person("successor", admin=True)
        for field in ("active", "admin"):
            with self.subTest(field=field), self.assertRaises(APIError) as failure:
                domain.save_person(self.db, "admin", "admin", {field: False})
            self.assertEqual((failure.exception.status, failure.exception.code), (409, "LAST_ADMIN"))
        auth.set_password(self.db, "successor", "test-successor-password")
        result = domain.save_person(self.db, "admin", "admin", {"admin": False})
        self.assertFalse(result["admin"])
        self.assertTrue(domain.people(self.db, "successor"))

    def test_single_order_receipt_returns_only_current_initiator_projection(self):
        for login in ("a", "b", "c"):
            self.person(login)
        self.person("e", approve=True)
        self.person("f", device=True)
        request = dict(users=["a"], approver="e", handler="f", start="2026-11-25",
                       end="2026-11-25", take="09:30", back="11:30", floor="7",
                       door="018", reason="会议使用")
        personal = domain.create(self.db, "a", request)
        proxy = domain.create(self.db, "a", request | {"users": ["b"], "door": "019"})
        domain.action(self.db, "e", personal["id"], {"action": "approve", "version": 1})
        receipt = domain.mine_receipt(self.db, "a", personal["id"])
        self.assertEqual((receipt["status"], receipt["version"], receipt["door"]), ("auto", 2, "7-018"))
        initiator_view = domain.mine_receipt(self.db, "a", proxy["id"])
        self.assertFalse(initiator_view["summaryOnly"])
        self.assertEqual((initiator_view["door"], initiator_view["approverName"], initiator_view["reason"]), ("7-019", "e", "会议使用"))
        applicant_view = domain.mine_receipt(self.db, "b", proxy["id"])
        self.assertEqual(applicant_view["door"], "7-019")
        self.assertIsNone(domain.mine_receipt(self.db, "c", proxy["id"]))
        domain.action(self.db, "a", proxy["id"], {"action": "withdraw", "version": 1})
        self.assertIsNone(domain.mine_receipt(self.db, "a", proxy["id"]))
        self.assertIsNone(domain.mine_receipt(self.db, "b", proxy["id"]))
