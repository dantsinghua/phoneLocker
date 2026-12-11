import argparse
from contextlib import closing
import getpass
import logging
import os
from pathlib import Path
import socket
import sqlite3
import sys
from tempfile import TemporaryDirectory

from . import auth, database, domain
from .errors import APIError
from .server import serve

TRIAL_ID = 0x43425452


def detect_lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"


def ask_password(prompt):
    password = getpass.getpass(prompt)
    if password != getpass.getpass("再输入一次："):
        raise ValueError("两次输入的密码不同。")
    return password


def setup(path, args):
    database.initialize(path)
    with closing(database.connect(path)) as db:
        if db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            if args.if_needed:
                if db.execute("PRAGMA application_id").fetchone()[0] == TRIAL_ID:
                    raise ValueError("这是试用库，请使用正式业务库路径。")
                if not db.execute("SELECT 1 FROM accounts WHERE active=1 AND admin=1 AND password_hash<>''").fetchone():
                    raise ValueError("缺少可登录的有效管理员，请由运维恢复账号后启动。")
                return
            raise ValueError("已有账号，初始化不会覆盖它。")
    devices = args.device or [("device01", "设备管理员一", args.dept), ("device02", "设备管理员二", args.dept)]
    if len(devices) != 2:
        raise ValueError("首次配置需要两名设备管理员；日后可在页面调整。")
    password = ask_password(f"后台管理员 {args.id} 的初始密码（8–128 位，含字母与数字/符号）：")
    profiles = [(*v, ask_password(f"{v[1]} ({v[0]}) 的初始密码：")) for v in devices]
    auth.bootstrap(path, args.id, args.name, args.dept, password, profiles)
    print("已创建后台管理员及两名可维护人员柜号、查询导出台账和办理设备的账号。登录后请配置审批人。")


def trial(path, if_needed=False):
    if path.exists():
        if if_needed:
            database.initialize(path)
            with closing(database.connect(path)) as conn:
                database.verify_schema(conn)
                if conn.execute("PRAGMA application_id").fetchone()[0] == TRIAL_ID:
                    return
        raise ValueError("试用库路径已存在，请选择新的试用库路径。")
    password = ask_password("请为本次虚构试用账号设置密码（8–128 位，含字母与数字/符号）：")
    hashed = auth.credential(password)
    users = [
        ("a", "林清", {"approve": True, "floor": "7", "door": "012"}),
        ("b", "方可", {"floor": "7", "door": "018"}),
        ("c", "陈思", {"floor": "8", "door": "005"}),
        ("e", "周宁", {"approve": True}),
        ("g", "顾远", {"approve": True}),
        ("f", "王岚", {"device": True, "ledger": True, "roster": True}),
        ("h", "韩越", {"device": True, "ledger": True, "roster": True}),
    ]
    path.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=path.parent, prefix=".cabinet-trial-") as scratch:
        staging = Path(scratch) / "trial.sqlite3"
        database.initialize(staging)
        auth.bootstrap(staging, "m", "许佳", "测试管理部", password)
        with closing(database.connect(staging)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for uid, name, roles in users:
                domain.save_person(conn, "m", None, {"id": uid, "name": name, "dept": "验收部", **roles})
                conn.execute("UPDATE accounts SET password_hash=? WHERE id=?", (hashed, uid))
            conn.execute(f"PRAGMA application_id={TRIAL_ID}")
        database.backup(staging, path)
    print("已建隔离试用库。发起人 a、审批 e/g、设备经办 f/h、后台 m；使用刚才设置的试用密码。")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m cabinet", description="手机开柜审批内网应用")
    sub = parser.add_subparsers(dest="command", required=True)
    for action, help_text in [
        ("setup", "首次设置真实账号"),
        ("trial", "创建全新虚构试用库"),
        ("serve", "启动部门内网服务"),
        ("lan-info", "输出本机办公局域网访问地址"),
        ("check", "检查版本、外键和数据库完整性"),
        ("backup", "在线一致性备份"),
        ("migrate", "备份并升级现有业务库"),
        ("set-password", "服务器端设置账号口令"),
    ]:
        p = sub.add_parser(action, help=help_text)
        p.add_argument("--db", type=Path, default=Path("var") / ("trial.sqlite3" if action == "trial" else "cabinet.sqlite3"))
        if action in ("serve", "lan-info"):
            p.add_argument("--host", default="127.0.0.1")
            p.add_argument("--port", type=int, default=18769)
            p.add_argument("--mount-path", default="", help="应用挂载目录，例如 /phonelocker；默认使用根路径")
        if action == "serve":
            p.add_argument("--cert")
            p.add_argument("--key")
            p.add_argument("--secure-cookie", action="store_true", help="用于部门 HTTPS 反向代理")
            p.add_argument("--trust-loopback-proxy", action="store_true", help="信任直连回环代理覆盖的 X-Real-IP")
            p.add_argument("--open-browser", action="store_true", help="服务开始监听后在本机打开工作台")
            p.add_argument("--pid-file", type=Path, help="后台静默运行时的 PID 文件路径")
            p.add_argument("--log-file", type=Path, help="后台静默运行时的日志文件路径")
        if action == "setup":
            p.add_argument("--id", default="admin")
            p.add_argument("--name", default="系统管理员")
            p.add_argument("--dept", default="管理部")
            p.add_argument("--device", nargs=3, action="append", metavar=("ID", "NAME", "DEPT"))
        if action in ("trial", "setup"):
            p.add_argument("--if-needed", action="store_true", help="供启动器重复运行，仅复用兼容且已完成设置的库。")
        if action == "migrate":
            p.add_argument("--backup", type=Path, help="迁移前备份到指定的新文件")
        if action == "backup":
            p.add_argument("destination", type=Path)
        if action == "set-password":
            p.add_argument("id")

    args = parser.parse_args(argv)
    log_handlers = None
    if getattr(args, "log_file", None):
        args.log_file.parent.mkdir(parents=True, exist_ok=True)
        log_handlers = [logging.FileHandler(args.log_file, encoding="utf-8")]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=log_handlers)

    try:
        if args.command == "lan-info":
            ip = detect_lan_ip()
            print(f"http://{ip}:{args.port}{args.mount_path}/")
        elif args.command == "serve":
            pid_file = getattr(args, "pid_file", None)
            if pid_file:
                pid_file.parent.mkdir(parents=True, exist_ok=True)
                pid_file.write_text(str(os.getpid()), encoding="ascii")
            try:
                if args.host == "0.0.0.0":
                    ip = detect_lan_ip()
                    scheme = "https" if args.cert else "http"
                    logging.getLogger("cabinet").info("LAN access URL: %s://%s:%d%s/", scheme, ip, args.port, args.mount_path)
                serve(
                    args.db,
                    args.host,
                    args.port,
                    args.cert,
                    args.key,
                    args.secure_cookie,
                    args.open_browser,
                    args.mount_path,
                    args.trust_loopback_proxy,
                )
            finally:
                if pid_file:
                    pid_file.unlink(missing_ok=True)
        elif args.command == "setup":
            setup(args.db, args)
        elif args.command == "trial":
            trial(args.db, args.if_needed)
        elif args.command == "migrate":
            saved = database.migrate(args.db, args.backup)
            print(f"数据库已升级；迁移前备份：{saved}" if saved else "数据库结构已是当前版本。")
        elif args.command == "backup":
            database.backup(args.db, args.destination)
            print(f"备份已校验：{args.destination}")
        elif args.command == "check":
            with closing(database.connect(args.db)) as db:
                database.verify_schema(db)
                integrity = [r[0] for r in db.execute("PRAGMA integrity_check")]
                if integrity != ["ok"] or db.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("数据库完整性或外键检查失败。")
                print("数据库结构、完整性与外键检查通过。")
        else:
            password = ask_password(f"账号 {args.id} 的新密码：")
            with closing(database.connect(args.db)) as db, db:
                database.verify_schema(db)
                db.execute("BEGIN IMMEDIATE")
                auth.set_password(db, args.id, password)
            print("新密码已保存，旧会话已失效。")
    except (APIError, ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
