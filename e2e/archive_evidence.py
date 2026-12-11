"""Bundle only reported evidence; temporary databases, cookies and passwords stay out."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED


def pack(folder):
    folder=folder.resolve()
    report=json.loads((folder/"results.json").read_text(encoding="utf-8"))
    files=["index.html","results.json"]
    for case in report["cases"]:
        for item in [*case["screenshots"],*case["files"]]:
            path=(folder/item["file"]).resolve()
            if not path.is_relative_to(folder/case["id"]) or sha256(path.read_bytes()).hexdigest()!=item["sha256"]:
                raise ValueError("Evidence checksum or relative path mismatch")
            files.append(path.relative_to(folder).as_posix())
    dest=folder.parent/(folder.name+".zip")
    with ZipFile(dest,"x",ZIP_DEFLATED) as archive:
        for name in files:archive.write(folder/name,name)
    with ZipFile(dest) as archive:
        if archive.testzip() is not None:raise ValueError("Evidence ZIP CRC failed")
    return dest


if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("folder",type=Path)
    print(pack(parser.parse_args().folder))
