"""Independent checks of synthetic test accounts and fixed scenario oracles."""
from contextlib import closing
import io
import json
from pathlib import Path
import os
import secrets
import subprocess
import sys
import tempfile
import unittest

from cabinet import auth, database, domain
from cabinet.errors import APIError
from e2e.fixture_service import CASES, FixtureController, training


class FixtureDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(prefix="fixture-acceptance-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root=Path(cls.tmp.name)
        cls.password=secrets.token_urlsafe(24)
        cls.info=training(cls.root/"manual",cls.password)
        cls.db=cls.root/"manual"/"training.sqlite3"

    def test_counts_and_all_login_states(self):
        self.assertEqual((self.info["seedCheck"]["accounts"],self.info["seedCheck"]["loginEnabled"],
                          self.info["seedCheck"]["orders"],len(self.info["scenarioIds"])),(15,14,16,17))
        with closing(database.connect(self.db)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            people=domain.people(conn,"liumingyuan")
            self.assertEqual(len({person["name"] for person in people}),15)
            passwords = list(conn.execute("SELECT password_hash FROM accounts"))
            self.assertEqual(len({row[0] for row in passwords}), 15)
            self.assertTrue(all(auth.matches(self.password, row[0]) for row in passwords))
            for person in people:
                uid=person["id"]
                self.assertRegex(uid,r"^[a-z]{2,}$")
                self.assertRegex(person["name"],r"^[\u4e00-\u9fff]{2,4}$")
                if uid == "mahaiyan":
                    with self.assertRaises(APIError) as failure:
                        auth.login(conn,uid,self.password,"127.0.0.1")
                    self.assertEqual(failure.exception.status,401)
                else:
                    token,session=auth.login(conn,uid,self.password,"127.0.0.1")
                    self.assertEqual(session["user"]["id"],uid)
                    self.assertEqual(session["user"]["name"],person["name"])
                    auth.logout(conn,token)
            for previous in ("s","m","a","b","c","d","e","g","f","h","r","l","t","x","u"):
                with self.assertRaises(APIError) as failure:
                    auth.login(conn,previous,self.password,"127.0.0.1")
                self.assertEqual(failure.exception.status,401)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],0)
            conn.rollback()

    def test_proxy_closedby_and_exact_filter(self):
        ids=self.info["scenarioIds"]
        with closing(database.connect(self.db)) as conn:
            for who,view in [("chensiyu","ledger"),("hejiayi","proxy"),("wujunjie","device"),("huyue","device")]:
                with self.assertRaises(APIError) as failure:domain.orders(conn,who,view)
                self.assertEqual(failure.exception.status,403)
            for who in ("liumingyuan","sunxiaomei","xujianhua","wujunjie"):
                found=domain.orders(conn,who,"ledger",{"from":"2026-12-08","to":"2026-12-08",
                                                      "person":"chensiyu","floor":"7","door":"018"})
                self.assertEqual([r["id"] for r in found],[ids["X1"]])
            self.assertEqual(domain.detail(conn,"liumingyuan","ledger",ids["M2"])["closedBy"],"xujianhua")
            n=conn.execute("SELECT COUNT(*) FROM return_receipts").fetchone()[0]
            self.assertEqual(n,1)
            for who in ("chensiyu","zhangzihan","liwenjing"):
                self.assertEqual(domain.detail(conn,who,"mine",ids["P1"])["door"],"8-007、8-008、8-009")
            with self.assertRaises(APIError):
                domain.detail(conn,"zhaoyuhang","mine",ids["P2"])
            self.assertEqual(domain.detail(conn,"liumingyuan","proxy",ids["P2"])["status"],"rejected")

    def test_refuses_reuse_and_clear_separation(self):
        self.assertEqual([s for s in ["V01","V30","V40","V41","V42","X01","X06","X07","X../","V00"] if CASES.fullmatch(s)],
                         ["V01","V30","V40","V41","X01","X06"])
        with self.assertRaises(FileExistsError):training(self.root/"manual",self.password)
        rpc=self.root/"rpc"
        supervisor=FixtureController(rpc,self.password)
        incoming=io.StringIO('{"seq":1,"op":"seedCheck"}\n{"seq":2,"op":"start","caseId":"../../existing"}\n'
                             '{"seq":3,"op":"receiptCount","orderId":"KG-0001"}\n{"seq":4,"op":"shutdown"}\n')
        outgoing=io.StringIO()
        supervisor.run(incoming,outgoing)
        self.assertNotIn(self.password,outgoing.getvalue())
        seed,invalid,inactive,closed=map(json.loads,outgoing.getvalue().splitlines())
        self.assertEqual((seed["orders"],seed["accounts"]),(0,15))
        self.assertFalse(invalid["ok"]);self.assertFalse(inactive["ok"]);self.assertTrue(closed["ok"])
        self.assertFalse(list((rpc/"fixture-data").iterdir()))
        with self.assertRaises(FileExistsError):FixtureController(rpc,self.password)

    def test_training_cli_reads_shared_password_from_file(self):
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory)
            credentials=folder/"operator-password.txt"
            target=folder/"manual"
            env={**os.environ,"CABINET_E2E_PASSWORD_FILE":str(credentials),
                 "CABINET_E2E_PASSWORD":secrets.token_urlsafe(20),"PYTHONIOENCODING":"utf-8"}
            command=[sys.executable,"-B","-m","e2e.fixture_service","--make-training",str(target)]
            def launch():
                return subprocess.run(command,cwd=Path(__file__).resolve().parents[1],env=env,
                                      capture_output=True,text=True,encoding="utf-8",stdin=subprocess.DEVNULL)
            self.assertNotEqual(launch().returncode,0)
            self.assertFalse(target.exists())
            password=secrets.token_urlsafe(23)
            credentials.write_bytes((password+"\r\nsecond-line").encode())
            bad=launch()
            self.assertNotEqual(bad.returncode,0)
            self.assertNotIn(password,bad.stdout+bad.stderr)
            credentials.write_bytes((password+"\r\n").encode())
            good=launch()
            self.assertEqual(good.returncode,0,good.stderr)
            self.assertNotIn(password,good.stdout+good.stderr)
            with closing(database.connect(target/"training.sqlite3")) as conn:
                token,session=auth.login(conn,"wangduo",password,"127.0.0.1")
                self.assertEqual(session["user"]["name"],"王铎")
                auth.logout(conn,token)


if __name__=="__main__":unittest.main()
