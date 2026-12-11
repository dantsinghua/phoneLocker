"""Initialize the Linux-hosted synthetic phone-locker database once."""
import argparse
from contextlib import closing
import fcntl
import hashlib
import os
from pathlib import Path
import secrets
import sqlite3
import stat
from tempfile import TemporaryDirectory

from cabinet import database
from cabinet.__main__ import TRIAL_ID
from cabinet.errors import APIError
from e2e.fixture_service import load_fixture, training


# Recognise only the original public demo's issued identities.
LEGACY_PEOPLE = {
    "s": ("苏禾", "wangduo"), "m": ("许佳", "liumingyuan"),
    "a": ("林清", "chensiyu"), "b": ("方可", "zhangzihan"),
    "c": ("陈思", "liwenjing"), "d": ("丁一", "zhaoyuhang"),
    "e": ("周宁", "wangzhipeng"), "g": ("顾远", "zhouwanqing"),
    "f": ("王岚", "sunxiaomei"), "h": ("韩越", "xujianhua"),
    "r": ("任安", "hejiayi"), "l": ("陆衡", "wujunjie"),
    "t": ("唐仪", "huyue"), "x": ("徐止", "mahaiyan"),
    "u": ("俞新", "zhuchenyu"),
}

# Each snapshot is changed only if it still contains the issued demo name.
IDENTITY_COLUMNS = (
    ("orders", "initiator_id", "by_name"), ("orders", "approver_id", "approver_name"),
    ("orders", "handler_id", "handler_name"), ("order_users", "account_id", "name_snapshot"),
    ("return_receipts", "operator_id", "operator_name"), ("assignment_changes", "actor_id", None),
    ("assignment_changes", "old_id", "old_name"), ("assignment_changes", "new_id", "new_name"),
    ("sessions", "account_id", None), ("request_keys", "actor_id", None),
    ("notifications", "recipient_id", None), ("accounts", "id", "name"),
)


def private_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError(f"文件必须由当前用户私有：{path}")
        raw = handle.read(1025)
    value = raw.decode("utf-8").removesuffix("\n").removesuffix("\r")
    if not 10 <= len(value) <= 128 or any(ord(c) < 32 for c in value):
        raise ValueError("口令文件须为一行 10–128 个字符的 UTF-8 文本。")
    return value


def publish_file(source, destination, directory_fd):
    with source.open("rb") as handle:
        os.fsync(handle.fileno())
    os.link(source, destination)
    os.fsync(directory_fd)


def upgrade_demo_people(db, directory_fd):
    with closing(database.connect(db)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        database.verify_schema(conn)
        if conn.execute("PRAGMA application_id").fetchone()[0] != TRIAL_ID:
            raise ValueError("已有数据库缺少测试库标识，请核对数据目录。")
        actual = dict(conn.execute("SELECT id,name FROM accounts"))
        new_names = {p["id"]: p["name"] for p in load_fixture("accounts.json")["accounts"]}
        targets = {uid for old_name, uid in LEGACY_PEOPLE.values()}
        if targets <= actual.keys() and "shenjianing" not in actual:
            return
        replacements = LEGACY_PEOPLE
        backup_tag = "before-pinyin"
        if "shenjianing" in actual:
            if not (targets - {"wangduo"}) <= actual.keys():
                raise ValueError("全拼测试名册不完整，请核对后迁移。")
            replacements = {"shenjianing": ("沈嘉宁", "wangduo")}
            backup_tag = "before-wangduo"
        if (not targets <= new_names.keys() or
                any(actual.get(uid) != name or target in actual
                    for uid, (name, target) in replacements.items())):
            raise ValueError("已有名册与初始测试人员不符或新账号已占用，请核对后迁移。")

        # Another SQLite connection may read while this transaction excludes later writes.
        backup = db.with_name(f"cabinet.{backup_tag}-{secrets.token_hex(8)}.sqlite3")
        with TemporaryDirectory(prefix=".people-backup-", dir=db.parent) as work:
            staged = Path(work) / "snapshot.sqlite3"
            database.backup(db, staged)
            publish_file(staged, backup, directory_fd)

        conn.execute("PRAGMA defer_foreign_keys=ON")
        for old_id, (old_name, new_id) in replacements.items():
            if new_id == "wangduo":
                conn.execute("DELETE FROM sessions WHERE account_id=?", (old_id,))
            for table, column, name_column in IDENTITY_COLUMNS:
                if name_column:
                    conn.execute(f"UPDATE {table} SET {column}=?, {name_column}="
                                 f"CASE WHEN {name_column}=? THEN ? ELSE {name_column} END WHERE {column}=?",
                                 (new_id, old_name, new_names[new_id], old_id))
                else:
                    conn.execute(f"UPDATE {table} SET {column}=? WHERE {column}=?", (new_id, old_id))
            old_bucket, new_bucket = ("u:" + hashlib.sha256(key.encode()).hexdigest() for key in (old_id, new_id))
            conn.execute("""INSERT INTO login_limits(bucket,failures,window_start)
                            SELECT ?,failures,window_start FROM login_limits WHERE bucket=?
                            ON CONFLICT(bucket) DO UPDATE SET failures=max(failures,excluded.failures),
                            window_start=max(window_start,excluded.window_start)""", (new_bucket, old_bucket))
            conn.execute("DELETE FROM login_limits WHERE bucket=?", (old_bucket,))
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("换名后的账号引用不完整，已撤销操作。")


def initialize(state, password_file=None):
    state = Path(state).absolute()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory_fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory_fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("数据目录必须由当前用户私有，权限为 0700。")
        fcntl.flock(directory_fd, fcntl.LOCK_EX)
        db = state / "cabinet.sqlite3"
        key = state / "shared-password.txt"
        supplied = None if password_file is None else private_file(password_file)
        if os.path.lexists(key):
            password = private_file(key)
            if supplied is not None and supplied != password:
                raise ValueError("传入口令与已保存口令不一致，保留现有数据。")
        else:
            password = supplied or secrets.token_urlsafe(24)

        if os.path.lexists(db):
            if not stat.S_ISREG(db.lstat().st_mode) or not key.exists():
                raise ValueError("已有数据库或未配套的口令文件，请核对数据目录。")
            upgrade_demo_people(db, directory_fd)
            return False
        for suffix in ("-wal", "-shm", "-journal"):
            if os.path.lexists(str(db) + suffix):
                raise ValueError("发现已有数据库的日志文件，请先核对数据目录。")

        with TemporaryDirectory(prefix=".phonelocker-seed-", dir=state) as work:
            stage = Path(work)
            training(stage / "training", password)
            # Publish the secret first, so an interrupted first boot can reuse it.
            if not key.exists():
                source = stage / "password"
                fd = os.open(source, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(password + "\n")
                publish_file(source, key, directory_fd)
            publish_file(stage / "training" / "training.sqlite3", db, directory_fd)
        return True
    finally:
        os.close(directory_fd)


def main():
    parser = argparse.ArgumentParser(description="初始化手机开柜审批的 15 个共用口令测试账号和 17 个手工场景")
    parser.add_argument("--state-dir", type=Path, required=True, help="专用 Linux 私有数据目录")
    parser.add_argument("--password-file", type=Path, help="可选，当前用户私有的单行口令文件")
    args = parser.parse_args()
    try:
        created = initialize(args.state_dir, args.password_file)
    except (OSError, ValueError, RuntimeError, sqlite3.Error, APIError) as exc:
        parser.exit(1, f"{exc}\n")
    print("测试库已初始化。" if created else "已使用原测试库及原口令。")


if __name__ == "__main__":
    main()
