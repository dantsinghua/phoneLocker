"""Verify a delivered archive after extraction and exercise its own application."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--tcp",action="store_true",help="Require the real loopback HTTP acceptance test")
    parser.add_argument("--dom",action="store_true",help="Require Node and the happy-dom test dependency")
    args=parser.parse_args()
    manifest=ROOT/"MANIFEST.json"
    if manifest.exists():
        items=json.loads(manifest.read_text(encoding="utf-8"))["files"]
        for name,metadata in items.items():
            path=(ROOT/name).resolve()
            if not path.is_relative_to(ROOT) or not path.is_file():
                raise SystemExit("Missing or invalid manifest member: "+name)
            data=path.read_bytes()
            if len(data)!=metadata["bytes"] or sha256(data).hexdigest()!=metadata["sha256"]:
                raise SystemExit("File checksum mismatch: "+name)
        print(f"Manifest verified: {len(items)} files",flush=True)
    env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1"}
    if args.tcp:env["CABINET_TEST_TCP"]="1"
    if args.dom:env["CABINET_TEST_DOM"]="1"
    checks=[["tools/generate_api_docs.py","--check"],["开发准备/test_source_contract.py","-v"],
            ["-m","unittest","discover","-s","tests","-p","test_*.py","-v"]]
    failed=False
    for command in checks:
        code=subprocess.run([sys.executable,"-B","-X","utf8",*command],cwd=ROOT,env=env).returncode
        failed=failed or code!=0
    raise SystemExit(1 if failed else 0)


if __name__=="__main__":main()
