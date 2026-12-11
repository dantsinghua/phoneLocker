"""Build the small Linux payload or deploy it via the configured, pinned SSH host."""
import argparse
from contextlib import ExitStack
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
APP = HERE.parent
ARCHIVE = HERE / "phonelocker-linux.tar.gz"
LOCAL_SEED = Path("/tmp/anlin-phonelocker-9bwpG0V5/shared-password.txt")
PERSIST = Path.home() / ".local/state/phonelocker-publish"
SSH = ["ssh","-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","ConnectTimeout=10","china"]


def build(destination):
    files = [p for pattern in ("cabinet/*.py","cabinet/*.sql","cabinet/assets/*.docx",
             "cabinet/static/*.js","cabinet/static/*.css","cabinet/static/*.html",
             "client/*.vbs","client/*.txt") for p in APP.glob(pattern)]
    files += [APP / p for p in (
        "docs/api-doc.html","docs/database.html","docs/openapi.json",
        "e2e/__init__.py","e2e/fixture_service.py","e2e/fixtures/accounts.json","e2e/fixtures/scenarios.json",
        "deploy/install_cloud.py","deploy/schema_cutover.py","deploy/phonelocker.service","deploy/nginx_route.py","deploy/seed_demo.py",
        "deploy/seed_bound_demo.py","deploy/verify_public.py")]
    contents = {p.relative_to(APP).as_posix(): p.read_bytes() for p in sorted(files)}
    contents["files.json"] = json.dumps({n: hashlib.sha256(v).hexdigest() for n,v in contents.items()},
                                        sort_keys=True, indent=2).encode()
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temp:
        try:
            with gzip.GzipFile(filename="",mode="wb",fileobj=temp,mtime=0) as compressed:
                with tarfile.open(fileobj=compressed,mode="w",format=tarfile.PAX_FORMAT) as tar:
                    for name, value in contents.items():
                        info = tarfile.TarInfo("app/" + name)
                        info.size = len(value)
                        info.mode = 0o644
                        tar.addfile(info,io.BytesIO(value))
            temp.flush()
            os.replace(temp.name,destination)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def remote(command, *, data=None, capture=False, timeout=180):
    return subprocess.run(SSH + [command], input=data, stdout=subprocess.PIPE if capture else None,
                          check=True, timeout=timeout).stdout


def choose_secret(password_file):
    from seed_demo import private_file
    PERSIST.mkdir(parents=True,mode=0o700,exist_ok=True)
    info = PERSIST.lstat()
    if PERSIST.is_symlink() or not PERSIST.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("WSL 用户凭据目录权限应为 0700。")
    saved = PERSIST / "shared-password.txt"
    if saved.exists():
        if password_file and private_file(saved) != private_file(password_file):
            raise ValueError("传入口令与已有本机凭据不同，已保留原状。")
        return saved
    if not password_file and LOCAL_SEED.is_file():
        password_file = LOCAL_SEED
    if password_file:
        value = private_file(password_file)
    else:
        # If this is a later run from a new machine, reuse the existing demo's key.
        old = remote("if test -f /var/lib/phonelocker/shared-password.txt; then "
                     "test -f /opt/phonelocker/.managed-by && "
                     "cat /var/lib/phonelocker/shared-password.txt; fi", capture=True)
        value = old.decode().rstrip("\r\n") if old else secrets.token_urlsafe(24)
    if not 10 <= len(value) <= 128 or any(ord(c)<32 for c in value):
        raise ValueError("口令文件应仅包含一行 10–128 字符的密码。")
    with tempfile.NamedTemporaryFile(dir=PERSIST, mode="w",encoding="utf-8",delete=False) as stage:
        try:
            stage.write(value+"\n")
            stage.flush()
            os.fsync(stage.fileno())
            os.link(stage.name,saved)
        finally:
            Path(stage.name).unlink(missing_ok=True)
    return saved


def publish(args):
    payload = ARCHIVE.read_bytes()
    checksum = hashlib.sha256(payload).hexdigest()
    if checksum != (HERE / "phonelocker-linux.sha256").read_text().split()[0]:
        raise ValueError("Linux 发布文件摘要不符。")
    config = subprocess.check_output(["ssh","-G","china"],stderr=subprocess.DEVNULL,text=True)
    entries = {line.split(" ",1)[0]:line.split(" ",1)[1] for line in config.splitlines() if " " in line}
    if (entries.get("hostname"), entries.get("user")) != ("infra.greydan.xin","root"):
        raise ValueError("本机 SSH 别名 china 必须指向 root@infra.greydan.xin。")
    remote("set -eu; test \"$(id -u)\" = 0; "
           "/usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3,9))'; "
           "systemctl is-active --quiet nginx; command -v runuser nginx curl tar sha256sum >/dev/null")
    secret = choose_secret(args.password_file)
    print("本机私有口令文件",secret,flush=True)
    stage = remote("umask 077; mktemp -d /var/tmp/phonelocker-release-XXXXXXXXXXXX",capture=True).decode().strip()
    if not re.fullmatch("/var/tmp/phonelocker-release-[A-Za-z0-9]{12}",stage):
        raise RuntimeError("远端专用暂存路径与预期不符。")
    with ExitStack() as cleanup:
        # Delete just the generated transfer directory; no service data lives there.
        cleanup.callback(remote, "python3 -c \"import shutil; shutil.rmtree('"+stage+"')\"")
        remote("umask 077; cat > "+stage+"/app.tar.gz",data=payload)
        remote("cd "+stage+" && echo '"+checksum+"  app.tar.gz' | sha256sum -c - && tar -xzf app.tar.gz")
        remote("umask 077; cat > "+stage+"/initial-password",data=secret.read_bytes())
        remote("cd "+stage+" && /usr/bin/python3 -B app/deploy/install_cloud.py "
               + checksum + " initial-password"
               + (" --migrate-schema" if args.migrate_schema else "")
               + (" --seed-bound-demo" if args.seed_bound_demo else ""))
    evidence = APP / "验收结果" / "阿里云公网"
    evidence.mkdir(exist_ok=True, parents=True)
    # Use the same acceptance program and role definitions as the verified tarball.
    with tempfile.TemporaryDirectory() as scratch, tarfile.open(fileobj=io.BytesIO(payload),mode="r:gz") as release:
        root = Path(scratch)
        for name in ("deploy/verify_public.py","e2e/fixtures/accounts.json"):
            dst = root/name
            dst.parent.mkdir(parents=True,exist_ok=True)
            dst.write_bytes(release.extractfile("app/"+name).read())
        run = subprocess.run([sys.executable,"-B",str(root/"deploy/verify_public.py"),"--password-file",str(secret),
                              "--report",str(evidence/"公网验收.json")])
        return run.returncode


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--build",action="store_true")
    parser.add_argument("--password-file",type=Path)
    parser.add_argument("--migrate-schema",action="store_true",help="备份后显式迁移旧版云端数据库")
    parser.add_argument("--seed-bound-demo",action="store_true",help="写入预绑柜门名单与配套审批测试单据")
    parser.add_argument("--via-vps",action="store_true",help="通过已有 SSH 管理跳板 vps 连接 china")
    args = parser.parse_args()
    if args.build:
        build(ARCHIVE)
        value = hashlib.sha256(ARCHIVE.read_bytes()).hexdigest()
        (HERE / "phonelocker-linux.sha256").write_text(value + "  " + ARCHIVE.name + "\n")
        print(ARCHIVE.name,value)
        return 0
    sys.path.insert(0,str(APP))
    if args.via_vps:
        SSH[-1:-1] = ["-J", "vps"]
    return publish(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
