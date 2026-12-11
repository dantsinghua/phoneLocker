"""Prepare isolated real SQLite fixtures and host the production loopback WSGI app."""
import argparse
from contextlib import closing
import getpass
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import threading
from wsgiref.simple_server import make_server

from cabinet import auth, database, domain
from cabinet.__main__ import TRIAL_ID
from cabinet.errors import APIError
from cabinet.server import DepartmentServer, RequestHandler
from cabinet.web import create_app


FIXTURES = Path(__file__).resolve().with_name("fixtures")
CASES = re.compile(r"(?:V(?:0[1-9]|[1-3][0-9]|4[01])|X0[1-6])")
ORDER = re.compile(r"KG-([0-9]{4,18})")


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def seed_accounts(path, password):
    if path.exists():
        raise FileExistsError("测试人员库已存在，请选择新的运行目录。")
    accounts = load_fixture("accounts.json")["accounts"]
    ids = [p["id"] for p in accounts]
    if len(ids) != len(set(ids)) or not accounts or "admin" not in accounts[0]["roles"]:
        raise ValueError("测试账号定义重复或缺少初始系统管理员。")
    first = accounts[0]
    database.initialize(path)
    auth.bootstrap(path, first["id"], first["name"], first["dept"], password)
    with closing(database.connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"PRAGMA application_id={TRIAL_ID}")
        for person in accounts[1:]:
            fields = {k: person[k] for k in ("id", "name", "dept")}
            fields.update({role: True for role in person["roles"]})
            fields["active"] = person.get("active", True)
            domain.save_person(conn, first["id"], None, fields)
            if person.get("passwordEnabled", True):
                auth.set_password(conn, person["id"], password)
    return check_accounts(path)


def check_accounts(path):
    expected = load_fixture("accounts.json")["accounts"]
    with closing(database.connect(path)) as conn:
        database.verify_schema(conn)
        current = {p["id"]: p for p in domain.people(conn, expected[0]["id"])}
        if len(current) != len(expected):
            raise ValueError("测试账号数量与数据定义不符。")
        for p in expected:
            actual = current[p["id"]]
            expected_flags = {k: k in p["roles"] for k in domain.ROLES}
            if (actual["name"] != p["name"] or actual["dept"] != p["dept"] or
                    actual["active"] != p.get("active", True) or
                    any(actual[k] != value for k, value in expected_flags.items())):
                raise ValueError("测试账号属性与数据定义不符：" + p["id"])
        hashes = dict(conn.execute("SELECT id,password_hash<>'' FROM accounts"))
        if any(bool(hashes[p["id"]]) != p.get("passwordEnabled", True) for p in expected):
            raise ValueError("测试账号的登录开通状态与数据定义不符。")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("测试人员库外键检查失败。")
        return {"accounts": len(current), "activeAccounts": sum(p["active"] for p in current.values()),
                "loginEnabled": sum(p["active"] and bool(hashes[uid]) for uid, p in current.items()),
                "orders": conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
                "roles": {role: [uid for uid, p in current.items() if p["active"] and p[role]]
                          for role in domain.ROLES}}


def populate_scenarios(path):
    spec = load_fixture("scenarios.json")
    tags = {}
    with closing(database.connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM orders LIMIT 1").fetchone():
            raise ValueError("手工场景只允许导入本次新建的空测试库。")
        for scenario in spec["scenarios"]:
            tag = scenario["tag"]
            if tag in tags:
                raise ValueError("场景编号重复：" + tag)
            fields = {**spec["defaults"], **{k:v for k,v in scenario.items() if k not in ("tag","steps","expected")}}
            if "doors" in scenario or "doorItems" in scenario:
                fields.pop("door", None)
            by = fields.pop("by")
            fields.setdefault("users", [by])
            row = domain.create(conn, by, fields)
            tags[tag] = row["id"]
            for actor, verb, *args in scenario["steps"]:
                row = domain.action(conn, actor, row["id"], {
                    "action":verb, "version":row["version"], **(args[0] if args else {})
                })
            state = row["status"] if row else "withdrawn"
            if state != scenario["expected"]:
                raise ValueError(f"{tag} 预期 {scenario['expected']}，得到 {state}")
        checks = {}
        for label, expected in spec["expectedLists"].items():
            actor, view = label.split("/")
            actual = [r["id"] for r in domain.orders(conn, actor, view)]
            if actual != [tags[t] for t in expected]:
                raise ValueError(f"{label} 与预期可见顺序不符：{actual}")
            checks[label] = len(actual)
        # Reassignment after M2 closes preserves the name of the person who confirmed its return.
        completed = domain.detail(conn, "liumingyuan", "ledger", tags["M2"])
        if (completed["handler"], completed["closedBy"]) != ("sunxiaomei", "xujianhua"):
            raise ValueError("M2 当前指派或实际归还人错误。")
        if not any(r["id"]==tags["P1"] for r in domain.orders(conn,"zhangzihan","mine")):
            raise ValueError("名单中的张子涵未能在我的申请中看到包含本人的代填记录。")
        if next(r for r in domain.orders(conn,"chensiyu","mine") if r["id"]==tags["P1"])["summaryOnly"]:
            raise ValueError("代填发起人不应再被遮蔽整单详情。")
        return {"scenarioIds": tags, "verifiedViewCounts": checks}


class FixtureController:
    def __init__(self, destination, password):
        root = destination.resolve()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.owned_dir = root / "fixture-data"
        self.owned_dir.mkdir(mode=0o700, exist_ok=False)
        self.temp = tempfile.TemporaryDirectory(prefix="isolated-", dir=self.owned_dir)
        self.scope = Path(self.temp.name)
        self.seed = self.scope / "roles.sqlite3"
        self.server = self.thread = self.current_db = None
        self.run_number = 0
        try:
            self.seed_info = seed_accounts(self.seed, password)
        except BaseException:
            self.temp.cleanup()
            raise

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.server = self.thread = None
        self.current_db = None

    def start(self, case_id):
        if not isinstance(case_id,str) or not CASES.fullmatch(case_id):
            raise ValueError("caseId 仅允许 V01–V40 和 X01–X06。")
        self.stop()
        self.run_number += 1
        db = self.scope / f"{self.run_number:03d}-{case_id}.sqlite3"
        database.backup(self.seed, db)
        server = make_server("127.0.0.1", 0, create_app(db, secure_cookie=False),
                             server_class=DepartmentServer, handler_class=RequestHandler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval":0.05},
                                  name=f"cabinet-e2e-{case_id}", daemon=True)
        try:
            thread.start()
        except BaseException:
            server.server_close()
            raise
        self.server, self.thread, self.current_db = server, thread, db
        return {"baseURL":f"http://127.0.0.1:{server.server_address[1]}/"}

    def receipt_count(self, identifier):
        matched = ORDER.fullmatch(identifier) if isinstance(identifier,str) else None
        if not self.current_db or not matched:
            raise ValueError("需先启动用例并提供有效单号。")
        with closing(database.connect(self.current_db)) as conn:
            count=conn.execute("SELECT COUNT(*) FROM return_receipts WHERE order_seq=?",
                               (int(matched[1]),)).fetchone()[0]
        return {"count":count}

    def run(self, source=sys.stdin, sink=sys.stdout):
        try:
            for line in source:
                seq=None
                try:
                    req=json.loads(line); seq=req["seq"]; op=req["op"]
                    if op=="start": result=self.start(req.get("caseId"))
                    elif op=="stop":
                        self.stop(); result={}
                    elif op=="receiptCount": result=self.receipt_count(req.get("orderId"))
                    elif op=="seedCheck": result=self.seed_info
                    elif op=="shutdown":
                        self.stop()
                        print(json.dumps({"seq":seq,"ok":True}), file=sink,flush=True)
                        break
                    else:raise ValueError("未知测试控制命令。")
                    reply={"seq":seq,"ok":True,**result}
                except (ValueError,KeyError,TypeError,OSError,RuntimeError,sqlite3.Error,APIError) as exc:
                    reply={"seq":seq,"ok":False,"error":str(exc)}
                print(json.dumps(reply,ensure_ascii=True),file=sink,flush=True)
        finally:
            self.stop()
            self.temp.cleanup()


def training(destination,password):
    if not isinstance(password,str) or not 10 <= len(password) <= 128:
        raise ValueError("测试口令长度须为 10 至 128 个字符。")
    target=destination.resolve()
    target.mkdir(mode=0o700,parents=True,exist_ok=False)
    # A complete, verified database is published only after all synthetic actions succeed.
    with tempfile.TemporaryDirectory(prefix=".preparing-",dir=target) as directory:
        seed=Path(directory)/"fixture.sqlite3"
        seed_accounts(seed,password)
        result=populate_scenarios(seed)
        result["seedCheck"]=check_accounts(seed)
        database.backup(seed,target/"training.sqlite3")
    (target/"样本索引.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return result


def main():
    parser=argparse.ArgumentParser(description="手机开柜审批 Playwright 隔离数据及现场测试库")
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run-dir",type=Path)
    group.add_argument("--make-training",type=Path,metavar="NEW_DIRECTORY")
    opts=parser.parse_args()
    password=os.environ.get("CABINET_E2E_PASSWORD")
    try:
        source=os.environ.get("CABINET_E2E_PASSWORD_FILE") if opts.make_training else None
        if source:
            source_path=Path(source)
            if not source_path.is_file():
                raise ValueError("未找到指定的人工测试口令文件。")
            with source_path.open("r",encoding="utf-8-sig") as handle:
                raw=handle.read(131)
            password=raw.removesuffix("\n")
            if not 10 <= len(password) <= 128 or not password.isprintable():
                raise ValueError("人工测试口令文件应只含一行 10 至 128 个可打印字符。")
        if not password and opts.make_training:
            if not sys.stdin.isatty():
                raise ValueError("非交互运行请设置 CABINET_E2E_PASSWORD。")
            password=getpass.getpass("请设置本次虚构测试账号口令（10–128 字符）：")
            if password!=getpass.getpass("请再输入一次："):raise ValueError("两次口令不同。")
        if not password:raise ValueError("请通过环境变量 CABINET_E2E_PASSWORD 提供本次随机测试口令。")
        if opts.make_training:
            result=training(opts.make_training,password)
            print(f"已生成 {result['seedCheck']['accounts']} 人的测试库和 {len(result['scenarioIds'])} 个场景索引。")
            print(opts.make_training.resolve()/"training.sqlite3")
        else:
            FixtureController(opts.run_dir,password).run()
    except (ValueError, OSError, RuntimeError, sqlite3.Error, APIError) as exc:
        parser.exit(1,str(exc)+"\n")


if __name__=="__main__":
    main()
