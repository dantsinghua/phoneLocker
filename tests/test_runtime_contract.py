"""Runtime gates independent of a network listener: real HTTP parser, CLI, DB and docs."""
from contextlib import closing, redirect_stdout
import hashlib
from http.client import HTTPResponse
from http.cookies import SimpleCookie
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from cabinet import auth, database
from cabinet.__main__ import setup, trial
from cabinet.server import RequestHandler
from cabinet.web import create_app

ROOT=Path(__file__).resolve().parents[1]


class MemoryConnection:
    """A byte stream for the production HTTP handler; no TCP transport is claimed."""
    def __init__(self,data):
        self.reader=BytesIO(data);self.written=bytearray()
    def makefile(self,*args):return self.reader
    def sendall(self,buffer):self.written.extend(buffer)


class RuntimeContract(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.db=Path(self.temp.name)/"dept.sqlite3"
        database.initialize(self.db)

    def test_openapi_documented_operations_and_resolved_schemas(self):
        subprocess.run([sys.executable,str(ROOT/'tools/generate_api_docs.py'),'--check'],check=True)
        spec=json.loads((ROOT/'docs/openapi.json').read_text(encoding='utf-8'))
        self.assertEqual(spec['info']['version'],'1.4.0')
        nodes=spec['components']['schemas']
        for name, props in [('CreateOrder', ['users','approver','handler','start','end','take','back','floor','door','doors','doorItems','reason','note']),
                            ('Person',['id','name','dept','floor','door','cabinetDoor','cabinetCode','active','approve','device','admin','roster','ledger'])]:
            self.assertEqual(set(nodes[name]['properties']),set(props))
        self.assertEqual({s['properties']['action']['const'] for s in nodes['Action']['oneOf']},
                         {'approve','reject','withdraw','delete','reassign','return'})
        self.assertEqual({x['required'][-1] for x in nodes['Action']['oneOf'] if x['properties']['action']['const']=='reject'},{'note'})
        self.assertEqual(len({o['operationId'] for p in spec['paths'].values() for o in p.values()}),sum(map(len,spec['paths'].values())))
        for ref in re.findall(r'"\$ref":\s*"([^"]+)"',json.dumps(spec)):
            self.assertIn(ref.split('/')[-1],nodes)
        for route in ('/api/v1/cabinets','/api/v1/reconcile/analyze','/api/v1/reconcile/export'):
            self.assertIn(route, spec['paths'])

    def test_explicit_schema_migration_preserves_opaque_old_doors_and_backup(self):
        old = self.db.with_name('legacy.sqlite3')
        with closing(sqlite3.connect(old)) as db, db:
            db.executescript(database.schema_sql(1))
            for uid in ['member', 'manager', 'handler']:
                db.execute('INSERT INTO accounts(id,name,dept) VALUES(?,?,?)', (uid,uid,'业务部'))
            db.execute("""INSERT INTO orders(initiator_id,by_name,approver_id,approver_name,handler_id,
                       handler_name,start_date,end_date,take_time,back_time,floor,door,reason,is_proxy)
                       VALUES ('member','申请人','manager','审批人','handler','经办人',
                       '2026-11-19','2026-11-19','09:30','11:30','7','018、026','会议使用',0)""")
            db.execute('INSERT INTO order_users VALUES (1,0,?,?)', ('member','申请人'))
        pre = old.with_name('protected-copy.sqlite3')
        pre.write_bytes(b'keep me')
        with self.assertRaises(FileExistsError):
            database.migrate(old, pre)
        self.assertEqual(pre.read_bytes(), b'keep me')
        saved = database.migrate(old)
        self.assertIsNone(database.migrate(old))
        with closing(database.connect(saved)) as prior, closing(database.connect(old)) as now:
            database.verify_schema(prior, 1)
            database.verify_schema(now)
            for table in ('orders','order_users'):
                self.assertEqual(prior.execute('SELECT * FROM '+table).fetchall(),now.execute('SELECT * FROM '+table).fetchall())
            self.assertEqual([tuple(x) for x in now.execute('SELECT * FROM order_doors')], [(1,0,'7','018、026')])
            self.assertEqual(now.execute('PRAGMA foreign_key_check').fetchall(),[])
        # Verify automatic v2 -> v3 migration on initialize()
        v2_db = old.with_name('v2_legacy.sqlite3')
        with closing(sqlite3.connect(v2_db)) as db, db:
            db.executescript(database.schema_sql(2))
            for uid in ['member', 'manager', 'handler']:
                db.execute('INSERT INTO accounts(id,name,dept) VALUES(?,?,?)', (uid,uid,'业务部'))
            db.execute("""INSERT INTO orders(initiator_id,by_name,approver_id,approver_name,handler_id,
                       handler_name,start_date,end_date,take_time,back_time,floor,door,reason,is_proxy)
                       VALUES ('member','申请人','manager','审批人','handler','经办人',
                       '2026-11-20','2026-11-20','09:30','11:30','8','005','会议使用',0)""")
            db.execute('INSERT INTO order_users VALUES (1,0,?,?)', ('member','申请人'))
        database.initialize(v2_db)
        with closing(database.connect(v2_db)) as now2:
            database.verify_schema(now2)
            self.assertEqual([tuple(x) for x in now2.execute('SELECT * FROM order_doors')], [(1,0,'8','005')])

    def test_damaged_runtime_schema_does_not_report_ready_or_write_backup(self):
        app=create_app(self.db)
        with closing(database.connect(self.db)) as db:db.execute("DROP TRIGGER receipt_complete")
        with self.assertRaises(RuntimeError):create_app(self.db)
        backup=self.db.with_name('copy.sqlite3')
        with self.assertRaises(RuntimeError):database.backup(self.db,backup)
        self.assertFalse(backup.exists())
        with self.assertRaises(RuntimeError):database.initialize(self.db)
        with self.assertLogs('cabinet',level='ERROR'):
            response=self.http(app,'GET','/ready')
        self.assertEqual(response.status,503)

    def test_repeated_setup_after_interruption_and_trial_isolation(self):
        args=SimpleNamespace(id='manager',name='管理员',dept='管理部',device=None,if_needed=True)
        with patch('cabinet.__main__.ask_password',side_effect=ValueError('interrupted')),self.assertRaises(ValueError):setup(self.db,args)
        with patch('cabinet.__main__.ask_password',return_value='TemporarySetupPass77'),redirect_stdout(StringIO()):setup(self.db,args)
        with patch('cabinet.__main__.ask_password',side_effect=AssertionError('unexpected prompt')):setup(self.db,args)
        with closing(database.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM accounts WHERE active AND device AND roster AND ledger').fetchone()[0],2)
        with self.assertRaises(ValueError):trial(self.db,True)
        isolated=self.db.with_name('trial.sqlite3')
        with patch('cabinet.__main__.ask_password',return_value='TemporaryTrialPass77'),redirect_stdout(StringIO()):trial(isolated,True)
        with patch('cabinet.__main__.ask_password',side_effect=AssertionError('unexpected prompt')):trial(isolated,True)
        with self.assertRaises(ValueError):setup(isolated,args)
        with closing(database.connect(isolated)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM accounts').fetchone()[0],8)
        discarded=self.db.with_name('cancelled.sqlite3')
        with patch('cabinet.__main__.ask_password',side_effect=ValueError('cancelled')),self.assertRaises(ValueError):trial(discarded)
        self.assertFalse(discarded.exists())

    def http(self,app,method,url,body=None,headers=None):
        body=b'' if body is None else json.dumps(body,ensure_ascii=False).encode()
        fields={'Host':'localhost','Content-Type':'application/json','Content-Length':str(len(body)),**(headers or {})}
        packet=(f'{method} {url} HTTP/1.1\r\n'+''.join(f'{k}: {v}\r\n' for k,v in fields.items())+'\r\n').encode()+body
        stream=MemoryConnection(packet)
        server=SimpleNamespace(base_environ={'SERVER_NAME':'localhost','GATEWAY_INTERFACE':'CGI/1.1',
                                             'SERVER_PORT':'18769','SCRIPT_NAME':'','CONTENT_LENGTH':'',
                                             'REMOTE_HOST':''},get_app=lambda:app)
        RequestHandler(stream,('127.0.0.1',12500),server)
        response=HTTPResponse(MemoryConnection(bytes(stream.written)),method=method)
        response.begin()
        return response

    def test_wire_handler_login_cookie_headers_head_and_form_download(self):
        pwd='TemporaryProtocolPass77'
        auth.bootstrap(self.db,'s','系统管理员','测试',pwd)
        app=create_app(self.db)
        response=self.http(app,'GET','/');front=response.read()
        self.assertEqual(response.status,200);self.assertIn(b'/static/api.js',front)
        self.assertEqual(self.http(app,'HEAD','/').read(),b'')
        denied=self.http(app,'POST','/api/v1/login',{'id':'s','password':pwd},{'Origin':'https://example.invalid'})
        self.assertEqual(denied.status,403)
        response=self.http(app,'POST','/api/v1/login',{'id':'s','password':pwd},{'Origin':'http://localhost'})
        self.assertEqual(response.status,200)
        c=SimpleCookie();c.load(response.getheader('Set-Cookie'))
        session=json.loads(response.read())['data']
        headers={'Cookie':f"{auth.COOKIE}={c[auth.COOKIE].value}",'X-CSRF-Token':session['csrf']}
        res=self.http(app,'POST','/api/v1/exports/ledger',{'filters':{}},headers)
        self.assertEqual(res.status,200)
        with ZipFile(BytesIO(res.read())) as z:self.assertIn('xl/worksheets/sheet1.xml',z.namelist())
        self.assertEqual(self.http(app,'POST','/api/v1/logout',{},headers).status,200)
        self.assertEqual(self.http(app,'GET','/api/v1/session',headers=headers).status,401)
        with ZipFile(BytesIO(self.http(app,'GET','/client/install.zip').read())) as z:
            self.assertEqual(set(z.namelist()),{'Install.vbs','Uninstall.vbs','使用说明.txt'})
            self.assertEqual(z.read('Install.vbs'),(ROOT/'client/Install.vbs').read_bytes())

    def test_windows_launch_assets_are_ascii_crlf_and_reference_real_paths(self):
        for p in [*ROOT.glob('*.cmd'),*(ROOT/'client').glob('*.vbs')]:
            b=p.read_bytes()
            self.assertTrue(b.isascii());self.assertIn(b'\r\n',b)
            self.assertFalse(set(b)-set(range(32,127))-{10,13},p.name)
            self.assertNotIn(b'\n',b.replace(b'\r\n',b''))
        for n,db,port in [('start-server.cmd','cabinet',18769),('start-trial.cmd','trial',18770)]:
            script=(ROOT/n).read_text()
            self.assertIn('python\\python.exe',script)
            self.assertIn(f'var\\{db}.sqlite3',script)
            self.assertIn(f'--port {port}',script)
            self.assertIn('--if-needed',script)
        installer=(ROOT/'client/Install.vbs').read_text()
        self.assertIn('Microsoft\\Edge\\Application\\msedge.exe',installer)
        self.assertIn('System32\\wscript.exe',installer)
        self.assertIn('fs.BuildPath(folder, "ICBC Phone Cabinet.lnk")',installer)

    def test_login_limiter_persists_failures(self):
        app=create_app(self.db)
        for i in range(20):
            response=self.http(app,'POST','/api/v1/login',{'id':'noaccount','password':''})
            self.assertEqual(response.status,401,i)
        limited=self.http(create_app(self.db),'POST','/api/v1/login',{'id':'noaccount','password':''})
        self.assertEqual(limited.status,429)
        self.assertEqual(json.loads(limited.read())['error']['code'],'LOGIN_LIMIT')
