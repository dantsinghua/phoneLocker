"""Install the uploaded release on the existing Aliyun Nginx/systemd host."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time

if __package__:
    from .nginx_route import HOST, MOUNT, plan_route
    from .schema_cutover import schema_cutover
else:
    from nginx_route import HOST, MOUNT, plan_route
    from schema_cutover import schema_cutover

BASE = Path("/opt/phonelocker")
DATA = Path("/var/lib/phonelocker")
UNIT = Path("/etc/systemd/system/phonelocker.service")
SOURCE = Path(__file__).resolve().parents[1]
USER = "phonelocker"
OWNER = "phone-locker-cloud-test/1\n"


def run(*args, capture=False, cwd=None):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE if capture else None,
                          text=True, cwd=cwd).stdout


def write_atomic(path, data, mode, uid=0, gid=0):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".phonelocker-", delete=False) as temp:
        try:
            os.fchown(temp.fileno(), uid, gid)
            os.fchmod(temp.fileno(), mode)
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def switch(target):
    with tempfile.TemporaryDirectory(dir=BASE, prefix=".switch-") as tmp:
        link = Path(tmp) / "current"
        link.symlink_to(target, target_is_directory=True)
        os.replace(link, BASE / "current")


def check_ready(tls=False):
    origin = "https://" + HOST if tls else "http://127.0.0.1:18772"
    args = ["curl", "--noproxy", "*", "--fail", "--silent", "--max-time", "3"]
    if tls:
        args += ["--resolve", HOST + ":443:127.0.0.1"]
    for _ in range(12):
        res = subprocess.run(args + [origin + MOUNT + "/ready"], capture_output=True)
        if res.returncode == 0:
            try:
                if json.loads(res.stdout)["data"]["status"] == "ready":
                    return
            except (KeyError, ValueError, TypeError):
                pass
        time.sleep(0.5)
    raise RuntimeError(("站点 HTTPS" if tls else "应用回环") + "就绪检查失败。")


def install(release_id, initial, migrate_schema=False, seed_bound_demo=False):
    if os.geteuid() != 0 or not re.fullmatch("[a-f0-9]{64}", release_id):
        raise ValueError("需 root 运行，并提供已校验的发布摘要。")
    os.umask(0o022)
    unit_bytes = (SOURCE / "deploy/phonelocker.service").read_bytes()
    has_base = BASE.exists()
    if BASE.is_symlink() or has_base and (BASE / ".managed-by").read_text() != OWNER:
        raise ValueError("/opt/phonelocker 已占用。")
    unit_known = UNIT.exists()
    if UNIT.is_symlink() or unit_known and (not has_base or UNIT.read_bytes() != unit_bytes):
        raise ValueError("已有服务单元不属于本次发布。")
    current = BASE / "current"
    old = current.resolve(strict=True) if current.is_symlink() else None
    if old and old.parent != BASE / "releases" or not old and current.exists():
        raise ValueError("原发布目录无法验证。")
    if not has_base and (DATA.exists() or DATA.is_symlink()):
        raise ValueError("已有同名数据目录，保留原状。")
    if not has_base and subprocess.run(["getent","passwd",USER],stdout=subprocess.DEVNULL).returncode == 0:
        raise ValueError("已有同名服务账号，保留原状。")
    if not unit_known and subprocess.run(["systemctl","cat","phonelocker.service"],
                                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode == 0:
        raise ValueError("其他位置存在同名系统服务。")
    run("systemctl", "is-active", "--quiet", "nginx")
    dump = run("nginx", "-T", capture=True)
    site, before, after = plan_route(dump)
    if not site.is_relative_to("/etc/nginx") or not stat.S_ISREG(site.stat().st_mode):
        raise ValueError("目标配置不在 /etc/nginx 的常规文件内。")
    if not old or subprocess.run(["systemctl","is-active","--quiet","phonelocker.service"]).returncode != 0:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 18772))
    if not has_base:
        BASE.mkdir(mode=0o755)
        (BASE / ".managed-by").write_text(OWNER)
    if not (BASE / "releases").exists():
        (BASE / "releases").mkdir(mode=0o755)
    release = BASE / "releases" / release_id
    expected = json.loads((SOURCE / "files.json").read_text())
    if not release.exists():
        with tempfile.TemporaryDirectory(dir=release.parent, prefix=".install-") as tmp:
            staged = Path(tmp) / "app"
            shutil.copytree(SOURCE, staged, ignore=shutil.ignore_patterns("__pycache__"))
            # Uploaded files arrive inside a root-private staging parent.
            for p in staged.rglob("*"):
                os.chmod(p, 0o755 if p.is_dir() else 0o644)
            os.chmod(staged, 0o755)
            staged.rename(release)
    for name, digest in expected.items():
        if hashlib.sha256((release/name).read_bytes()).hexdigest() != digest:
            raise ValueError("发布文件校验失败：" + name)
    try:
        account = pwd.getpwnam(USER)
    except KeyError:
        run("useradd","--system","--user-group","--home-dir",str(DATA),"--no-create-home","--shell","/usr/sbin/nologin",USER)
        account = pwd.getpwnam(USER)
    if not DATA.exists():
        DATA.mkdir(mode=0o700)
        os.chown(DATA,account.pw_uid,account.pw_gid)
    info = DATA.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != account.pw_uid or info.st_mode & 0o077:
        raise ValueError("状态目录权限或所属用户不符。")
    descriptor, supplied = tempfile.mkstemp(prefix=".seed-input-",dir=DATA)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(initial.read_bytes())
            os.fchown(stream.fileno(), account.pw_uid, account.pw_gid)
        with schema_cutover(DATA,old,release,migrate_schema,run,switch):
            run("runuser","-u",USER,"--","/usr/bin/python3","-B","-m","deploy.seed_demo",
                "--state-dir",str(DATA),"--password-file",supplied,cwd=release)
            if seed_bound_demo:
                run("runuser","-u",USER,"--","/usr/bin/python3","-B","-m","deploy.seed_bound_demo",
                    "--db",str(DATA/"cabinet.sqlite3"),cwd=release)
            activate(release, old, site, before, after, unit_known, unit_bytes)
    finally:
        Path(supplied).unlink(missing_ok=True)
    print("阿里云本机 HTTPS 就绪：", release_id)


def activate(release, old, site, before, after, unit_known, unit_bytes):
    current = BASE / "current"
    was_active = subprocess.run(["systemctl","is-active","--quiet","phonelocker.service"]).returncode == 0
    changed_route = switched = wrote_unit = False
    try:
        if not unit_known:
            write_atomic(UNIT,unit_bytes,0o644)
            wrote_unit = True
            run("systemctl","daemon-reload")
        if old != release:
            switch(release)
            switched = True
        if switched or not was_active:
            run("systemctl","restart","phonelocker.service")
        check_ready()
        if before != after:
            if site.read_bytes() != before.encode():
                raise RuntimeError("站点已被其他人更新，请重新执行。")
            metadata = site.stat()
            backup = BASE / "backups"
            backup.mkdir(mode=0o700, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=backup, prefix="nginx-", delete=False) as out:
                out.write(before.encode())
                out.flush()
                os.fsync(out.fileno())
            write_atomic(site,after.encode(),stat.S_IMODE(metadata.st_mode),metadata.st_uid,metadata.st_gid)
            changed_route = True
            run("nginx","-t")
            run("systemctl","reload","nginx")
        check_ready(tls=True)
        run("systemctl","enable","phonelocker.service")
    except BaseException as original_error:
        recovery_errors = []

        def recover(label, action, *args):
            try:
                action(*args)
            except Exception as exc:
                recovery_errors.append(f"{label}: {exc}")

        def restore_route():
            if site.read_bytes() != after.encode():
                raise RuntimeError("站点有并发变更；原站点备份位于 /opt/phonelocker/backups。")
            write_atomic(site,before.encode(),stat.S_IMODE(metadata.st_mode),metadata.st_uid,metadata.st_gid)
            run("nginx","-t")
            run("systemctl","reload","nginx")

        if changed_route:
            recover("Nginx", restore_route)
        if switched and old:
            recover("上一版本", switch, old)
        if was_active and switched:
            recover("恢复原服务", run,"systemctl","restart","phonelocker.service")
        elif not was_active:
            recover("停止本次服务", run,"systemctl","stop","phonelocker.service")
        if switched and not old:
            recover("撤回当前版本", current.unlink)
        if wrote_unit:
            recover("撤回本次单元", UNIT.unlink)
            recover("重读服务注册", run,"systemctl","daemon-reload")
        if recovery_errors:
            raise RuntimeError(f"发布失败（{original_error}），回滚需检查：" + "；".join(recovery_errors)) from original_error
        raise


if __name__ == "__main__":
    flags = set(sys.argv[3:])
    if len(sys.argv) < 3 or not (flags <= {"--migrate-schema", "--seed-bound-demo"}):
        sys.exit("Usage: install_cloud.py ARCHIVE_SHA PRIVATE_PASSWORD_FILE [--migrate-schema] [--seed-bound-demo]")
    with open("/run/lock/phonelocker-deploy.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        install(sys.argv[1], Path(sys.argv[2]), "--migrate-schema" in flags, "--seed-bound-demo" in flags)
