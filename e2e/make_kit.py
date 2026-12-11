"""Add the test tooling to the frozen Windows delivery, preserving original bytes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

ROOT=Path(__file__).resolve().parents[1]
APP_HASH='18368d1fd29a9085f5c82932f8e6759e025ab65473ad989fed2fb7a263e13827'
def digest(data):return sha256(data).hexdigest()
def add(z,name,b):
    i=ZipInfo('CabinetApp/'+name,(2026,11,24,0,0,0))
    i.compress_type=ZIP_DEFLATED;i.external_attr=0o100644<<16
    z.writestr(i,b)

def build(app,node,pw,output):
    if digest(app.read_bytes())!=APP_HASH:raise ValueError('正式软件包哈希不符')
    if json.loads((pw/'package.json').read_text(encoding='utf-8'))['version']!='1.63.0':
        raise ValueError('本验收包固定 Playwright Core 1.63.0')
    addenda={}
    for f in sorted((ROOT/'e2e').rglob('*')):
        if f.is_file() and '__pycache__' not in f.parts and f.suffix in {'.py','.mjs','.json','.md','.cmd','.xlsx'}:
            addenda[f.relative_to(ROOT).as_posix()]=f.read_bytes()
    for script in ('run-playwright.cmd','start-role-training.cmd'):
        b=addenda['e2e/'+script]
        if not b.isascii() or b'\r\n' not in b or b'\x0b' in b or b'\t' in b:raise ValueError(script+' 格式有误')
        addenda[script]=b
    for f in sorted(pw.rglob('*')):
        if f.is_symlink():raise ValueError('不打包符号链接')
        if f.is_file():addenda['e2e-support/playwright-core/'+f.relative_to(pw).as_posix()]=f.read_bytes()
    for f in sorted(node.iterdir()):
        if f.is_file() and (f.name in ('node.exe','LICENSE') or f.suffix.lower()=='.dll'):
            addenda['e2e-support/node/'+f.name]=f.read_bytes()
    executable=addenda['e2e-support/node/node.exe']
    if executable[:2]!=b'MZ' or struct.unpack_from('<H',executable,struct.unpack_from('<I',executable,0x3c)[0]+4)[0]!=0x8664:
        raise ValueError('需要 Windows AMD64 Node')
    for key in ('e2e-support/node/LICENSE','e2e-support/playwright-core/LICENSE','e2e-support/playwright-core/index.js','e2e/fixtures/accounts.json','e2e/测试人员权限与场景.xlsx'):
        if key not in addenda:raise ValueError('缺少 '+key)
    addenda['验收入口.txt']=('自动浏览器截图验收：双击 run-playwright.cmd。\r\n人工使用测试账号和预置单据：双击 start-role-training.cmd。\r\n'
                          '人员与权限矩阵：e2e/测试人员权限与场景.xlsx。操作说明：e2e/README.md。\r\n'
                          '自动执行的每个用例均使用独立测试数据库。结果在 e2e-results 目录。\r\n').encode('utf-8-sig')
    manifest={k:{'bytes':len(v),'sha256':digest(v)} for k,v in sorted(addenda.items())}
    addenda['E2E-MANIFEST.json']=(json.dumps({'sourceAppArchiveSha256':APP_HASH,'playwright':'1.63.0','files':manifest},ensure_ascii=False,indent=2)+'\n').encode()
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent,prefix='.cabinet-e2e-kit-') as td:
        draft=Path(td)/'kit.zip'
        with ZipFile(app) as original,ZipFile(draft,'w') as out:
            for src in original.infolist():
                assert src.filename.startswith('CabinetApp/') and '..' not in Path(src.filename).parts
                assert src.filename.removeprefix('CabinetApp/') not in addenda
                add(out,src.filename.removeprefix('CabinetApp/'),original.read(src))
            for n,b in sorted(addenda.items()):add(out,n,b)
        with ZipFile(draft) as z:
            assert z.testzip() is None and len(set(z.namelist()))==len(z.namelist())
            appmeta=json.loads(z.read('CabinetApp/MANIFEST.json'))
            for n,meta in dict(appmeta['files'],**manifest).items():assert digest(z.read('CabinetApp/'+n))==meta['sha256'],n
        if output.exists() and digest(output.read_bytes())!=digest(draft.read_bytes()):
            raise FileExistsError('已有同名的不同验收包')
        if not output.exists():draft.replace(output)
    return {'file':output.name,'bytes':output.stat().st_size,'sha256':digest(output.read_bytes()),'testAndToolFiles':len(manifest)}

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for flag in ('app','node','pw','output'):p.add_argument('--'+flag,type=Path,required=True)
    args=p.parse_args();print(json.dumps(build(args.app,args.node,args.pw,args.output),ensure_ascii=False))
