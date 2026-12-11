"""Exercise the real migration/backup and failure restore; systemd is replaced locally."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from cabinet import database
from deploy.schema_cutover import schema_cutover, version


class CutoverTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.old = self.data / ("a" * 64)
        self.new = self.data / ("b" * 64)
        self.old.mkdir()
        self.new.mkdir()
        self.db = self.data / "cabinet.sqlite3"
        with closing(sqlite3.connect(self.db)) as c:
            c.executescript(database.schema_sql(1))
            c.execute("INSERT INTO accounts(id,name,dept) VALUES ('employee','原姓名','原部门')")
            c.commit()
        self.calls = []
        patcher = patch("deploy.schema_cutover.subprocess.run")
        patcher.start().return_value.returncode = 0
        self.addCleanup(patcher.stop)

    def run_command(self, *cmd, **kwargs):
        self.calls.append(cmd)
        if cmd[0] == "runuser":
            database.migrate(self.db, self.data / cmd[-1])

    def window(self, explicit=True):
        return schema_cutover(
            self.data,
            self.old,
            self.new,
            explicit,
            self.run_command,
            lambda t: self.calls.append(("switch", t)),
        )

    def test_success_and_explicit_permission(self):
        with self.assertRaises(RuntimeError), self.window(False):
            pass
        self.assertFalse(self.calls)
        with self.window():
            self.assertTrue((self.data / ".schema-cutover.json").exists())
            self.assertEqual(version(self.db), 4)
        self.assertFalse((self.data / ".schema-cutover.json").exists())
        self.assertEqual(len(list(self.data.glob("before-schema4-*.sqlite3"))), 1)

    def test_v2_and_v3_to_v4_migration_and_rollback(self):
        for legacy_ver in (2, 3):
            with closing(sqlite3.connect(self.db)) as c:
                for obj in ("notifications", "return_receipts", "assignment_changes", "order_users", "order_doors",
                            "orders", "sessions", "login_limits", "request_keys", "push_deliveries",
                            "push_subscriptions", "push_vapid", "accounts"):
                    c.execute(f"DROP TABLE IF EXISTS {obj}")
                c.executescript(database.schema_sql(legacy_ver))
                c.execute("INSERT INTO accounts(id,name,dept) VALUES ('employee','旧版姓名','旧版部门')")
                c.commit()
            self.assertEqual(version(self.db), legacy_ver)
            with self.assertRaisesRegex(ValueError, "activation"), self.window():
                self.assertEqual(version(self.db), 4)
                raise ValueError("activation")
            self.assertEqual(version(self.db), legacy_ver)
            with self.window():
                self.assertEqual(version(self.db), 4)
            with closing(database.connect(self.db)) as c:
                database.verify_schema(c, 4)
                self.assertEqual(c.execute("SELECT name FROM accounts").fetchone()[0], "旧版姓名")

    def test_failure_restores_old_database_and_service(self):
        with self.assertRaisesRegex(ValueError, "activation"), self.window():
            raise ValueError("activation")
        self.assertEqual(version(self.db), 1)
        with closing(database.connect(self.db)) as c:
            self.assertEqual(c.execute("select name from accounts").fetchone()[0], "原姓名")
            database.verify_schema(c, 1)
            self.assertIsNone(c.execute("select 1 from sqlite_master where name='order_doors'").fetchone())
        self.assertIn(("switch", self.old), self.calls)
        self.assertEqual(self.calls[-1], ("systemctl", "start", "phonelocker.service"))
        self.assertFalse((self.data / ".schema-cutover.json").exists())
