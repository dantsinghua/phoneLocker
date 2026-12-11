"""Build a deterministic, data-free offline server/client delivery from this source."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT=Path(__file__).resolve().parents[1]


def files():
    result={}
    for folder,extensions in [("cabinet",{".py",".sql",".css",".js",".html",".docx"}),
                              ("client",{".vbs",".txt"}),("docs",{".md",".html",".json"}),
                              ("tests",{".py",".mjs"}),("tools",{".py"})]:
        for f in sorted((ROOT/folder).rglob("*")):
            if f.is_file() and f.suffix in extensions and "__pycache__" not in f.parts:
                result[f.relative_to(ROOT).as_posix()]=f.read_bytes()
    for name in ("start-server.cmd","start-trial.cmd","start-lan-silent.cmd","stop-lan-silent.cmd","verify-local.cmd","migrate-database.cmd","开发准备/test_source_contract.py","开发准备/原文约定.json",
                 "原始资料/临时开柜审批表.docx","原始资料/手机柜线上审批.docx"):
        result[name]=(ROOT/name).read_bytes()
    result["README.md"]=result["docs/部署与运行.md"].replace(b"](",b"](docs/")
    return result


def add_runtime(parts,runtime,vc_license):
    runtime=Path(runtime)
    required=("python.exe","python312.dll","python3.dll","python312.zip","_socket.pyd","select.pyd",
              "_ssl.pyd","_hashlib.pyd","_sqlite3.pyd","sqlite3.dll","libssl-3.dll","libcrypto-3.dll",
              "pyexpat.pyd","_elementtree.pyd","unicodedata.pyd","vcruntime140.dll","vcruntime140_1.dll","LICENSE.txt")
    optional=("_asyncio.pyd","_bz2.pyd","_ctypes.pyd","_decimal.pyd","_lzma.pyd","_multiprocessing.pyd",
              "_overlapped.pyd","_queue.pyd","_uuid.pyd","_wmi.pyd","_zoneinfo.pyd","libffi-8.dll","winsound.pyd")
    for name in (*required,*(n for n in optional if (runtime/n).is_file())):
        binary=(runtime/name).read_bytes()
        if name.lower().endswith((".dll",".exe",".pyd")):
            offset=struct.unpack_from("<I",binary,0x3c)[0]
            if binary[:2]!=b"MZ" or binary[offset:offset+6]!=b"PE\x00\x00\x64\x86":
                raise ValueError("Expected Windows x64 PE: "+name)
        parts["python/"+name]=binary
    # Isolated interpreter discovers stdlib, extension modules and this application only.
    parts["python/python312._pth"]=b"python312.zip\r\n.\r\n..\r\n"
    parts["python/Microsoft-VC-runtime-license.rtf"]=Path(vc_license).read_bytes()
    with ZipFile(runtime/"python312.zip") as z:
        for mod in ("encodings/__init__.pyc","sqlite3/__init__.pyc","wsgiref/simple_server.pyc","ssl.pyc"):
            if mod not in z.namelist():raise ValueError("Missing standard library module: "+mod)


def build(output,runtime=None,vc_license=None):
    parts=files()
    if runtime:
        if not vc_license:raise ValueError("Provide --vc-license with the Windows runtime")
        add_runtime(parts,runtime,vc_license)
    manifest={n:{"bytes":len(b),"sha256":sha256(b).hexdigest()} for n,b in sorted(parts.items())}
    parts["MANIFEST.json"]=(json.dumps({"release":"1.4.0","schema":3,"windows_x64_runtime":bool(runtime),
                                        "files":manifest},ensure_ascii=False,indent=2)+"\n").encode()
    output=Path(output).resolve();output.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent,prefix=".cabinet-package-") as tmp:
        draft=Path(tmp)/"app.zip"
        with ZipFile(draft,"w") as z:
            for name,content in sorted(parts.items()):
                info=ZipInfo("CabinetApp/"+name,date_time=(2026,11,24,0,0,0))
                info.compress_type=ZIP_DEFLATED
                info.external_attr=0o100644<<16
                z.writestr(info,content)
        with ZipFile(draft) as z:
            if z.testzip() is not None:raise ValueError("Bad delivery CRC")
            for n,meta in manifest.items():
                if sha256(z.read("CabinetApp/"+n)).hexdigest()!=meta["sha256"]:raise ValueError("Bad delivery hash "+n)
        if output.exists() and sha256(output.read_bytes()).digest()!=sha256(draft.read_bytes()).digest():
            raise FileExistsError(f"Existing different artifact at {output}; choose a new output path")
        if not output.exists():draft.replace(output)
    return sha256(output.read_bytes()).hexdigest()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True);parser.add_argument("--runtime",type=Path);parser.add_argument("--vc-license",type=Path)
    a=parser.parse_args()
    print(build(a.output,a.runtime,a.vc_license),a.output)
