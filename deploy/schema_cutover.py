"""Coordinate the explicit schema upgrade (v1/v2/v3 -> v4) of the owned cloud service."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
from tempfile import NamedTemporaryFile

TARGET_VERSION = 4


def version(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as c:
        return c.execute("PRAGMA user_version").fetchone()[0]


def restore_snapshot(snapshot, db, expected_version=None):
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as source:
        src_ver = source.execute("PRAGMA user_version").fetchone()[0]
        if (src_ver not in (1, 2, 3) or
                (expected_version is not None and src_ver != expected_version) or
                source.execute("PRAGMA integrity_check").fetchone() != ("ok",)):
            raise RuntimeError("迁移前备份核对失败，已保留原文件。")
        with closing(sqlite3.connect(db.as_uri() + "?mode=rw", uri=True)) as dest:
            source.backup(dest)
            if dest.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("回退库外键校验失败。")


@contextmanager
def schema_cutover(data, old, release, explicit, run, switch):
    db = data / "cabinet.sqlite3"
    marker = data / ".schema-cutover.json"

    def current_version(path):
        if os.geteuid():
            return version(path)
        return int(run("runuser", "-u", "phonelocker", "--", "/usr/bin/python3", "-B",
                       str(release / "deploy/schema_cutover.py"), "version", str(path), capture=True, cwd=release))

    if not db.exists() or (current_version(db) == TARGET_VERSION and not marker.exists()):
        yield
        return
    if not explicit:
        raise RuntimeError("请使用 --migrate-schema 显式升级或续接，数据库未改动。")
    if marker.exists():
        tx = json.loads(marker.read_text())
        if (tx.get("target") != release.name or
                not re.fullmatch("[a-f0-9]{64}", tx.get("previous", "")) or
                tx.get("from_version") not in (1, 2, 3) or
                not re.fullmatch(r"before-schema4-[0-9a-f]{16}\.sqlite3", tx.get("backup", ""))):
            raise RuntimeError("未完成窗口与本次目标不一致，请核对版本和备份。")
        old = release.parent / tx["previous"]
        if not old.is_dir():
            raise RuntimeError("迁移原版本目录不可用。")
    else:
        cur = current_version(db)
        if cur not in (1, 2, 3) or not old or not re.fullmatch("[a-f0-9]{64}", old.name):
            raise RuntimeError("只支持从已管理的 schema 1/2/3 版本显式迁移。")
        was_active = subprocess.run(["systemctl", "is-active", "--quiet", "phonelocker.service"]).returncode == 0
        tx = {
            "previous": old.name,
            "target": release.name,
            "from_version": cur,
            "backup": "before-schema4-" + secrets.token_hex(8) + ".sqlite3",
            "was_active": was_active,
        }
        with NamedTemporaryFile(dir=data, mode="w", encoding="utf-8", delete=False) as f:
            json.dump(tx, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, marker)
    snapshot = data / tx["backup"]
    from_ver = tx["from_version"]
    run("systemctl", "stop", "phonelocker.service")
    try:
        if current_version(db) in (1, 2, 3):
            new_backup = data / ("before-schema4-" + secrets.token_hex(8) + ".sqlite3") if snapshot.exists() else snapshot
            run("runuser", "-u", "phonelocker", "--", "/usr/bin/python3", "-B", "-m", "cabinet", "migrate",
                "--db", str(db), "--backup", str(new_backup), cwd=release)
        if not snapshot.is_file() or current_version(snapshot) != from_ver or current_version(db) != TARGET_VERSION:
            raise RuntimeError("迁移前备份或新表版本核对失败。")
        yield
    except BaseException:
        run("systemctl", "stop", "phonelocker.service")
        if snapshot.exists():
            if os.geteuid():
                restore_snapshot(snapshot, db, from_ver)
            else:
                run("runuser", "-u", "phonelocker", "--", "/usr/bin/python3", "-B",
                    str(release / "deploy/schema_cutover.py"), "restore", str(snapshot), str(db), cwd=release)
        if current_version(db) != from_ver:
            raise RuntimeError(f"未能还原 schema {from_ver}，请保留维护窗口并检查备份。")
        switch(old)
        if tx["was_active"]:
            run("systemctl", "start", "phonelocker.service")
        marker.unlink()
        raise
    marker.unlink()
    print(f"数据库已迁移至 schema {TARGET_VERSION}；备份：", snapshot)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "version":
        print(version(Path(sys.argv[2])))
    elif len(sys.argv) == 4 and sys.argv[1] == "restore":
        restore_snapshot(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        sys.exit("Usage: schema_cutover.py version DB | restore BACKUP DB")
