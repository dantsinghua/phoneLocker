"""Linux demo provisioning checks. Exercise the same WSGI login used by the UI."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from cabinet import auth, database, domain
from cabinet.__main__ import TRIAL_ID
from cabinet.web import create_app
from deploy.seed_demo import LEGACY_PEOPLE, initialize, private_file
from tests.test_business import Client


class DemoSeedTest(unittest.TestCase):
    def test_concurrent_initialize_and_restart_preserve_edits(self):
        with TemporaryDirectory() as parent:
            state = Path(parent) / "state"
            source = Path(parent) / "operator-password"
            source.touch(mode=0o600)
            chosen = secrets.token_urlsafe(20)
            source.write_text(chosen + "\n", encoding="utf-8")
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda _: initialize(state, source), range(2)))
            self.assertCountEqual(results, [False, True])
            key = state / "shared-password.txt"
            db = state / "cabinet.sqlite3"
            self.assertEqual(private_file(key), chosen)
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            self.assertEqual(db.stat().st_mode & 0o777, 0o600)
            with closing(database.connect(db)) as conn, conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM orders").fetchone()[0], 16)
                conn.execute("UPDATE accounts SET dept=? WHERE id='chensiyu'", ("人工调整后",))
            self.assertFalse(initialize(state))
            with closing(database.connect(db)) as conn:
                self.assertEqual(conn.execute("SELECT dept FROM accounts WHERE id='chensiyu'").fetchone()[0], "人工调整后")
            source.write_text(secrets.token_urlsafe(20), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "不一致"):
                initialize(state, source)
            self.assertEqual(private_file(key), chosen)

    def test_shared_password_login_and_negative_controls(self):
        with TemporaryDirectory() as parent:
            state = Path(parent)
            # Recover from interruption after the credential was already published.
            key = state / "shared-password.txt"
            key.touch(mode=0o600)
            password = secrets.token_urlsafe(24)
            key.write_text(password + "\n", encoding="utf-8")
            self.assertTrue(initialize(state))
            app = create_app(state / "cabinet.sqlite3", secure_cookie=True)
            expected = ("wangduo", "liumingyuan", "chensiyu", "zhangzihan", "liwenjing", "zhaoyuhang",
                        "wangzhipeng", "zhouwanqing", "sunxiaomei", "xujianhua", "hejiayi", "wujunjie",
                        "huyue", "mahaiyan", "zhuchenyu", "s", "shenjianing")
            for identifier in expected:
                with self.subTest(identifier=identifier):
                    client = Client(app)
                    response = client.request("POST", "/api/v1/login", {"id": identifier, "password": password})
                    if identifier in ("mahaiyan", "s", "shenjianing"):
                        self.assertEqual(response.status, 401)
                        self.assertEqual(response.json()["error"]["code"], "LOGIN_FAILED")
                        continue
                    self.assertEqual(response.status, 200)
                    session = response.json()["data"]
                    self.assertEqual(session["user"]["id"], identifier)
                    client.csrf = session["csrf"]
                    self.assertEqual(client.request("GET", "/api/v1/session").json()["data"]["user"]["id"], identifier)
                    self.assertEqual(client.request("POST", "/api/v1/logout", {}).status, 200)

    def test_legacy_migration_keeps_history_and_refuses_colliding_identities(self):
        with TemporaryDirectory() as parent:
            state = Path(parent)
            key = state / "shared-password.txt"
            key.touch(mode=0o600)
            key.write_text(secrets.token_urlsafe(24))
            db = state / "cabinet.sqlite3"
            database.initialize(db)
            with closing(database.connect(db)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(f"PRAGMA application_id={TRIAL_ID}")
                for uid, (name, new_id) in LEGACY_PEOPLE.items():
                    conn.execute("""INSERT INTO accounts(id,name,dept,device,approve,admin) VALUES (?,?,?,?,?,?)""",
                                 (uid,name,"保留原有部门",uid in ("h","f"),uid=="e",uid=="s"))
                conn.execute("INSERT INTO accounts(id,name,dept) VALUES ('chensiyu','人工同名账号','保留')")
                row = domain.create(conn,"a",{"users":["a"], "approver":"e", "handler":"f",
                                              "start":"2026-11-24", "end":"2026-11-24", "take":"10:00",
                                              "back":"11:30", "reason":"同业来访", "floor":"6", "door":"004"})
                for uid, action in (("e",{"action":"approve"}),("a",{"action":"reassign","handler":"h"}),
                                    ("h",{"action":"return"})):
                    row = domain.action(conn, uid, row["id"], {**action,"version":row["version"]})
                conn.execute("UPDATE orders SET approver_name='留存签名'")
                conn.execute("INSERT INTO request_keys VALUES ('a','request','signature','\"KG-0001\"')")
                conn.execute("INSERT INTO login_limits VALUES (?,3,456)",("u:"+auth._key("a"),))
            with self.assertRaisesRegex(ValueError,"已占用"):
                initialize(state)
            self.assertFalse(list(state.glob("cabinet.before-pinyin-*.sqlite3")))
            with closing(database.connect(db)) as conn, conn:
                self.assertEqual(conn.execute("SELECT name FROM accounts WHERE id='a'").fetchone()[0],"林清")
                conn.execute("UPDATE accounts SET id='manualextra' WHERE id='chensiyu'")
            self.assertFalse(initialize(state))
            backup, = state.glob("cabinet.before-pinyin-*.sqlite3")
            self.assertEqual(backup.stat().st_mode & 0o777,0o600)
            with closing(database.connect(backup)) as previous:
                self.assertEqual(tuple(previous.execute("SELECT initiator_id,by_name FROM orders").fetchone()),
                                 ("a","林清"))
            with closing(database.connect(db)) as conn:
                self.assertEqual(tuple(conn.execute("SELECT initiator_id,by_name,approver_name,handler_id,status FROM orders").fetchone()),
                                 ("chensiyu","陈思雨","留存签名","xujianhua","returned"))
                self.assertEqual(tuple(conn.execute("SELECT operator_id,operator_name FROM return_receipts").fetchone()),
                                 ("xujianhua","徐建华"))
                self.assertEqual(tuple(conn.execute("SELECT actor_id,old_name,new_name FROM assignment_changes").fetchone()),
                                 ("chensiyu","孙晓梅","徐建华"))
                self.assertEqual(tuple(conn.execute("SELECT id,name,dept FROM accounts WHERE id='manualextra'").fetchone()),
                                 ("manualextra","人工同名账号","保留"))
                self.assertEqual(tuple(conn.execute("SELECT actor_id,signature FROM request_keys").fetchone()),
                                 ("chensiyu","signature"))
                self.assertEqual(tuple(conn.execute("SELECT * FROM login_limits").fetchone()),
                                 ("u:"+auth._key("chensiyu"),3,456))
                self.assertFalse(conn.execute("PRAGMA foreign_key_check").fetchall())
            self.assertFalse(initialize(state))
            self.assertEqual(list(state.glob("cabinet.before-pinyin-*.sqlite3")),[backup])

    def test_replace_pinyin_admin_revokes_only_departed_session(self):
        with TemporaryDirectory() as parent:
            state = Path(parent)
            password = secrets.token_urlsafe(24)
            key = state / "shared-password.txt"
            key.touch(mode=0o600)
            key.write_text(password)
            db = state / "cabinet.sqlite3"
            database.initialize(db)
            hashed = auth.credential(password)
            with closing(database.connect(db)) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(f"PRAGMA application_id={TRIAL_ID}")
                for legacy, (_, uid) in LEGACY_PEOPLE.items():
                    name = "沈嘉宁" if legacy == "s" else "刘明远" if legacy == "m" else uid
                    conn.execute("INSERT INTO accounts(id,name,dept,admin,password_hash) VALUES (?,?,?,?,?)",
                                 ("shenjianing" if legacy == "s" else uid,name,"系统配置组",legacy in ("s","m"),hashed))
                conn.execute("INSERT INTO accounts(id,name,dept) VALUES ('wangduo','自建账号','其他组')")
            app = create_app(db)
            departed, retained = Client(app), Client(app)
            for client, uid in ((departed,"shenjianing"),(retained,"liumingyuan")):
                self.assertEqual(client.request("POST","/api/v1/login",{"id":uid,"password":password}).status,200)
            with self.assertRaisesRegex(ValueError,"已占用"):
                initialize(state)
            self.assertEqual(departed.request("GET","/api/v1/session").status,200)
            with closing(database.connect(db)) as conn, conn:
                conn.execute("UPDATE accounts SET id='mycustomaccount' WHERE id='wangduo'")
            self.assertFalse(initialize(state))
            backup, = state.glob("cabinet.before-wangduo-*.sqlite3")
            self.assertEqual(backup.stat().st_mode & 0o777,0o600)
            self.assertEqual(departed.request("GET","/api/v1/session").status,401)
            other = retained.request("GET","/api/v1/session").json()["data"]["user"]
            self.assertEqual((other["name"], other["admin"]), ("刘明远", True))
            self.assertEqual(departed.request("POST","/api/v1/login",{"id":"shenjianing","password":password}).status,401)
            current = Client(app).request("POST","/api/v1/login",{"id":"wangduo","password":password})
            user = current.json()["data"]["user"]
            self.assertEqual((current.status,user["id"],user["name"],user["admin"]),(200,"wangduo","王铎",True))
            self.assertFalse(initialize(state))
            self.assertEqual(list(state.glob("cabinet.before-wangduo-*.sqlite3")), [backup])

    def test_refuses_existing_foreign_database_and_orphan_journal(self):
        with TemporaryDirectory() as parent:
            state = Path(parent)
            db = state / "cabinet.sqlite3"
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("CREATE TABLE existing(value TEXT)")
            original = db.read_bytes()
            with self.assertRaisesRegex(ValueError, "已有数据库"):
                initialize(state)
            self.assertEqual(original, db.read_bytes())
            self.assertFalse((state / "shared-password.txt").exists())
        with TemporaryDirectory() as parent:
            state = Path(parent)
            (state / "cabinet.sqlite3-wal").touch()
            with self.assertRaisesRegex(ValueError, "日志文件"):
                initialize(state)
            self.assertFalse((state / "cabinet.sqlite3").exists())

    def test_refuses_readable_credentials_and_symlinks(self):
        with TemporaryDirectory() as parent:
            state = Path(parent)
            key = state / "shared-password.txt"
            key.touch(mode=0o600)
            os.chmod(key, 0o640)
            with self.assertRaisesRegex(ValueError, "当前用户私有"):
                initialize(state)
            key.unlink()
            key.symlink_to(state / "absent")
            with self.assertRaises(OSError):
                initialize(state)
            self.assertFalse((state / "cabinet.sqlite3").exists())

    def test_bound_demo_seeder_idempotency_and_reconcile_kit(self):
        import base64
        from cabinet import reconcile
        from deploy.seed_bound_demo import apply_bound_demo, export_sample_kit

        with TemporaryDirectory() as parent:
            root = Path(parent)
            state = root / "state"
            self.assertTrue(initialize(state))
            db = state / "cabinet.sqlite3"

            first = apply_bound_demo(db)
            self.assertEqual(first["summary"]["totalActive"], 14)
            self.assertEqual(first["summary"]["mappedCount"], 12)
            self.assertEqual(first["summary"]["unmappedCount"], 2)
            self.assertEqual(first["summary"]["floors"], ["7", "8"])
            self.assertEqual(len(first["createdOrders"]), 9)
            self.assertTrue(Path(first["backup"]).is_file())

            # Second run must be 100% idempotent (0 duplicate orders added)
            second = apply_bound_demo(db, create_backup=False)
            self.assertEqual(second["createdOrders"], {})

            kit = export_sample_kit(root / "samples", order_map=first["createdOrders"])
            f7_bytes = Path(kit["floor7Xlsx"]).read_bytes()
            f8_bytes = Path(kit["floor8Xlsx"]).read_bytes()
            self.assertTrue(Path(kit["guide"]).is_file())

            with closing(database.connect(db)) as conn:
                res = reconcile.analyze(
                    conn,
                    "wangduo",
                    {
                        "files": [
                            {"name": "7楼.xlsx", "floor": "7", "contentBase64": base64.b64encode(f7_bytes).decode()},
                            {"name": "8楼.xlsx", "floor": "8", "contentBase64": base64.b64encode(f8_bytes).decode()},
                        ]
                    },
                )
            self.assertEqual(res["counts"], {"total": 10, "normal": 3, "covered": 4, "missing": 3})
            by_name = {it["userName"]: it for it in res["items"]}
            self.assertEqual((by_name["吴俊杰"]["verdict"], by_name["吴俊杰"]["boxDisplay"]), ("missing", "7-007"))
            self.assertEqual((by_name["陈思雨"]["verdict"], by_name["陈思雨"]["boxDisplay"]), ("covered", "7-001"))
            self.assertEqual((by_name["赵宇航"]["verdict"], by_name["赵宇航"]["boxDisplay"]), ("covered", "8-001"))
            self.assertEqual((by_name["周婉清"]["verdict"], by_name["周婉清"]["boxDisplay"]), ("missing", "8-002"))


if __name__ == "__main__":
    unittest.main()
