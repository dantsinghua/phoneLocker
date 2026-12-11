"""HTTP 接口、文件下载、状态持久化及可选真实 TCP 验收。"""
from contextlib import closing
from datetime import date, timedelta
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from io import BytesIO
import json
import os
from pathlib import Path
import base64
import subprocess
import sys
import sqlite3
from threading import Thread
import unittest
from urllib.parse import unquote
from uuid import uuid4
from wsgiref.simple_server import make_server
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from tests.test_business import APIHarness, Client
from cabinet.web import create_app
from cabinet.server import DepartmentServer, RequestHandler


PROJECT = Path(__file__).resolve().parents[1]
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
X = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
HEAD = ['申请日期','取设备时间','还设备时间','保管柜楼层','柜门号码',
        '申请原因','申请人','部门负责人','设备管理员']


def workbook(payload):
    """回读真实工作簿，支持 inlineStr 和共享字符串，不依赖应用自己的导出函数。"""
    with ZipFile(BytesIO(payload)) as z:
        if z.testzip():
            raise AssertionError('工作簿 ZIP CRC 不合格')
        ET.fromstring(z.read('xl/workbook.xml'))
        strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            strings = [''.join(t.text or '' for t in item.iter(X+'t'))
                       for item in ET.fromstring(z.read('xl/sharedStrings.xml'))]
        sheet=ET.fromstring(z.read('xl/worksheets/sheet1.xml')).find(X+'sheetData')
        result=[]
        for index,row in enumerate(sheet.findall(X+'row'),1):
            values=[]
            for pos,c in enumerate(row.findall(X+'c')):
                assert c.get('r') == chr(65+pos)+str(index), ('column order',index,pos)
                typ=c.get('t')
                v=c.findtext(X+'v','')
                val=''.join(t.text or '' for t in c.iter(X+'t')) if typ=='inlineStr' else strings[int(v)] if typ=='s' else v
                # Excel serial dates/times are acceptable when the cell uses a number format.
                if index>1 and typ in (None,'n') and c.get('s') and val:
                    if pos==0:
                        val=(date(1899,12,30)+timedelta(days=int(float(val)))).isoformat()
                    elif pos in (1,2):
                        mins=round(float(val)*24*60)
                        val=f'{mins//60:02d}:{mins%60:02d}'
                values.append(val)
            result.append(values)
        return result


def read_form(payload):
    with ZipFile(BytesIO(payload)) as z:
        assert z.testzip() is None
        xml=z.read('word/document.xml')
        root=ET.fromstring(xml)
        table=root.find('.//'+W+'tbl')
        grid=[col.get(W+'w') for col in table.find(W+'tblGrid')]
        rows=table.findall(W+'tr')
        spans=[]
        items=[]
        heights=[]
        for row in rows:
            cells=row.findall(W+'tc')
            def span(c):
                s=c.find(W+'tcPr/'+W+'gridSpan')
                return int(s.get(W+'val')) if s is not None else 1
            spans.append([span(c) for c in cells])
            heights.append(row.find(W+'trPr/'+W+'trHeight').get(W+'val'))
            items.append([''.join(t.text or '' for t in c.iter(W+'t')) for c in cells])
        names=z.namelist()
        xmlparts=[z.read(n) for n in names if n.startswith('word/') and n.endswith('.xml')]
        # A watermark must be a graphical part/shape, not a bare extra paragraph.
        water=any('已审批'.encode() in b and (b'drawing' in b or b'textpath' in b or b'pict' in b)
                  for b in xmlparts)
        has_image=any(n.startswith('word/media/') and len(z.read(n))>64 for n in names)
        if water and any(b'drawing' in b and '已审批'.encode() in b for b in xmlparts):
            assert has_image or any(b'textpath' in b for b in xmlparts), '缺少水印图片'
        return {'grid':grid,'spans':spans,'heights':heights,'rows':items,'water':water,
                'text':'\n'.join(''.join(t.text or '' for t in para.iter(W+'t')) for para in root.iter(W+'p'))}


class ExportsAndHTTP(APIHarness):
    def ledger(self,uid='m',**filters):
        res=self.req(uid,'POST','/exports/ledger',{'filters':filters})
        self.assertEqual(res.status,200,res.body[:300])
        self.assertIn('spreadsheetml',res.headers['content-type'])
        self.assertIn('.xlsx',unquote(res.headers['content-disposition']).lower())
        result=workbook(res.body)
        self.assertEqual(result[0],HEAD)
        self.assertTrue(all(len(row)==9 for row in result))
        return result[1:]

    def papers(self,ids,view='ledger',uid='m'):
        return self.req(uid,'POST','/exports/papers',{'ids':ids,'view':view})

    def sample(self):
        rows=[]
        for take,back,reason,handler,decision in [
            ('13:30','15:00','会议使用','f','approve'),('09:30','15:00','客户接待','h','approve'),
            ('09:30','11:30','同业来访','f','approve'),('10:00','11:00','外出办事','f','approve'),
            ('10:10','11:05','其他','f','reject'),('10:20','11:10','其他','f','withdraw')]:
            row=self.create(take=take,back=back,reason=reason,handler=handler)
            if decision=='withdraw':
                self.act('a',row,decision)
            elif decision=='reject':
                self.act('e',row,decision,note='退回')
            else:
                rows.append(self.act('e',row,decision))
        self.create(take='10:30',back='11:20')  # 对照待审件
        return rows

    def test_v17_v19_v20_approved_scope_nine_cells_and_sort(self):
        self.sample()
        got=self.ledger('m')
        expected=[
            ['09:30','11:30','同业来访','王岚'],['09:30','15:00','客户接待','韩越'],
            ['10:00','11:00','外出办事','王岚'],['13:30','15:00','会议使用','王岚']]
        self.assertEqual(got, [['2026-11-19',a,b,'7','7-018',c,'林清','周宁',d]
                              for a,b,c,d in expected])
        self.assertEqual(got,self.ledger('s'))
        self.assertEqual(len(self.ids('f','device',status='manual')),1)
        self.assertEqual(self.ids('h','device',status='manual'),[])

    def test_ledger_export_requires_active_admin_for_every_request(self):
        self.person('s','b',ledger=True)
        auto=self.act('e',self.create(),'approve')
        for uid in ('a','e'):
            with self.subTest(uid=uid):
                self.assertEqual(self.bad(self.req(uid,'GET','/exports/headers'),(403,))['code'],'FORBIDDEN')
                self.assertEqual(self.bad(self.req(uid,'POST','/exports/ledger',{}),(403,))['code'],'FORBIDDEN')
        for uid in ('b','f','m'):
            with self.subTest(authorized=uid):
                self.assertEqual(self.ok(self.req(uid,'GET','/exports/headers')),HEAD)
                self.assertEqual(self.req(uid,'POST','/exports/ledger',{}).status,200)
        self.assertEqual(self.ids('b','ledger'),[auto['id']])
        self.assertEqual(self.papers([auto['id']],uid='b').status,200)
        self.person('s','m',admin=False,ledger=False)
        self.assertEqual(self.req('m','POST','/exports/ledger',{}).status,403)
        self.assertEqual(self.req('m','GET','/exports/headers').status,403)

    def test_all_export_includes_every_page_and_granted_state(self):
        self.sample()
        row=self.act('e',self.create('b',take='10:15',back='11:05',door='returned'),'approve')
        self.act('f',row,'return')
        for i in range(200):
            self.act('e',self.create(door=f'B{i:03d}'),'approve')
        self.assertEqual(len(self.rows('m','ledger')),200)
        all_rows=workbook(self.req('m','POST','/exports/ledger',{}).body)
        self.assertEqual(all_rows[0],HEAD)
        self.assertEqual(len(all_rows)-1,205)
        self.assertEqual(len([r for r in all_rows[1:] if r[4].startswith('7-B')]),200)
        self.assertIn(['2026-11-19','10:15','11:05','7','7-returned','会议使用','方可','周宁','王岚'],all_rows)

    def test_v18_person_location_status_dates_pagination(self):
        datasets=[]
        for who,floor,door,day in [('a','7','018','19'),('b','7','019','19'),
                                  ('a','8','007','19'),('a','7','018','24'),('a','7','018','25')]:
            d='2026-11-'+day
            row=self.create(who,floor=floor,door=door,start=d,end=d,take='10:00',back='11:00')
            datasets.append(self.act('e',row,'approve')['id'])
        first=self.ids('m','ledger',person='a',floor='7',door='018',status='manual',**{'from':'2026-11-19','to':'2026-11-19'})
        self.assertEqual(first,[datasets[0]])
        self.assertEqual(len(self.ledger(person='b')),1)
        self.assertEqual(len(self.ledger()),5)
        self.assertEqual(len(self.ledger(**{'from':'2026-11-24','to':'2026-11-24'})),1)
        self.assertEqual(len(self.ledger(**{'from':'2026-11-24'})),2)
        self.assertEqual(len(self.ledger(**{'to':'2026-11-19'})),3)
        self.assertEqual(self.ledger(**{'from':'2027-01-01'}),[])
        self.assertEqual(self.req('m','POST','/exports/ledger',{'filters':{'from':'2026-11-25','to':'2026-11-19'}}).status,400)
        self.assertEqual(self.ids('m','ledger',floor='7',door='007'),[])
        page1=self.listing('m','ledger',page=1,size=2)
        page2=self.listing('m','ledger',page=2,size=2)
        self.assertEqual((page1['page'],page1['size'],page1['total'],len(page1['items'])), (1,2,5,2))
        self.assertFalse({r['id'] for r in page1['items']} & {r['id'] for r in page2['items']})

    def test_v21_single_and_batch_word_with_saved_names(self):
        sample=self.sample()
        auto,manual=sample[1],sample[3]
        pending_id=self.ids('a','mine',status='pending')[0]
        self.bad(self.papers([auto['id'],pending_id],view='mine',uid='a'),(409,))
        self.bad(self.papers([auto['id']],view='ledger',uid='b'),(403,404))
        # Approved manual order can already export paper before final return
        self.assertEqual(self.papers([auto['id'],manual['id']]).status,200)
        self.act('f',manual,'return')
        template=read_form((PROJECT/'原始资料'/'临时开柜审批表.docx').read_bytes())
        def check_sheet(payload,expected):
            form=read_form(payload)
            for key in ('grid','spans','heights'):
                self.assertEqual(form[key],template[key],key)
            self.assertTrue(form['water'],'Word缺少“已审批”图形水印')
            self.assertIn('临时开柜审批表',form['text'])
            self.assertEqual(form['rows'][5],['申请人签字：','林清','部门负责人签字：','周宁'])
            cells=form['rows']
            self.assertIn('2026/11/19',cells[0][1].replace('-','/'))
            self.assertEqual([cells[1][1],cells[2][3],cells[3][1],cells[3][3]],
                             ['林清','7-018',expected['take'],expected['back']])
            self.assertIn(expected['reason'],cells[4][0])
            self.assertEqual(cells[6][1], '韩越' if expected['handler']=='h' else '王岚')
        doc=self.papers([auto['id']])
        self.assertEqual(doc.status,200,doc.body[:250])
        self.assertIn('wordprocessingml',doc.headers['content-type'])
        check_sheet(doc.body,auto)
        pack=self.papers([auto['id'],manual['id']])
        self.assertEqual(pack.status,200,pack.body[:250])
        self.assertIn('zip',pack.headers['content-type'])
        with ZipFile(BytesIO(pack.body)) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(len(z.namelist()),2)
            for r in (auto,manual):
                paths=[n for n in z.namelist() if r['id'] in n and n.endswith('.docx')]
                self.assertEqual(len(paths),1)
                check_sheet(z.read(paths[0]),r)

    def test_login_cookie_csrf_logout_and_password_rotation(self):
        unknown=Client(self.app)
        self.bad(unknown.request('GET','/api/v1/session'),(401,))
        signed=unknown.request('POST','/api/v1/login',{'id':'a','password':self.password})
        self.ok(signed)
        self.assertIn('httponly',signed.headers['set-cookie'].lower())
        self.assertIn('samesite=',signed.headers['set-cookie'].lower())
        self.assertNotIn('password_hash',signed.body.decode())
        c=self.client('a')
        self.bad(c.request('POST','/api/v1/orders',self.payload(),csrf=False,key=uuid4().hex),(403,))
        self.assertEqual(self.ids('a','mine'),[])
        self.bad(c.request('POST','/api/v1/orders',self.payload(),key='invalid key with spaces!'),(400,))
        self.bad(self.req('a','POST','/people/b/password',{'newPassword':self.password+'2'}),(403,404))
        changed=self.password+'2'
        self.ok(self.req('a','POST','/password',{'currentPassword':self.password,'newPassword':changed}))
        self.bad(unknown.request('GET','/api/v1/session'),(401,))
        self.bad(c.request('GET','/api/v1/session'),(401,))
        self.bad(Client(self.app).request('POST','/api/v1/login',{'id':'a','password':self.password}),(401,))
        self.login('a',changed)
        self.ok(self.req('a','POST','/logout',{}))
        self.bad(self.req('a','GET','/session'),(401,))

    def test_cookie_secure_flag_disabled_session_and_option_redaction(self):
        secure=Client(create_app(self.db,secure_cookie=True))
        response=secure.request('POST','/api/v1/login',{'id':'c','password':self.password})
        self.ok(response)
        self.assertRegex(response.headers['set-cookie'].lower(),r'(?:^|;\s*)secure(?:;|$)')
        c=self.client('b');self.person('s','b',active=False)
        self.bad(c.request('GET','/api/v1/session'),(401,403))
        self.bad(Client(self.app).request('POST','/api/v1/login',{'id':'b','password':self.password}),(401,403))
        for person in self.ok(self.req('a','GET','/people')):
            self.assertNotIn('password_hash',person)
            self.assertNotIn('password',person)

    def test_sqlite_constraints_consistency_and_restart(self):
        row=self.act('e',self.create(take='10:00',back='11:00'),'approve')
        self.act('f',row,'return')
        with closing(sqlite3.connect(self.db)) as conn, conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone(),(4,))
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone(),('ok',))
            self.assertEqual(conn.execute('PRAGMA foreign_key_check').fetchall(),[])
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM return_receipts').fetchone(),(1,))
            cols={rec[1] for rec in conn.execute('PRAGMA table_info(orders)')}
            self.assertFalse(cols & {'created_at','submitted_at','createdAt','submission_date'})
            pwd=conn.execute('SELECT password_hash FROM accounts WHERE id=?',('a',)).fetchone()[0]
            self.assertNotEqual(pwd,self.password)
            self.assertTrue(pwd)
        self.app=create_app(self.db,secure_cookie=False)
        self.sessions.clear()
        d=self.ok(self.req('f','GET',f"/orders/{row['id']}?view=device"))
        self.assertEqual((d['closedBy'],d['status']),('f','returned'))

    def test_offline_api_doc_and_service_endpoints(self):
        client=Client(self.app)
        for route in ['/','/api-doc','/health','/ready']:
            with self.subTest(route=route):
                res=client.request('GET',route)
                self.assertEqual(res.status,200,(route,res.body[:200]))
                if route in ['/','/api-doc']:
                    self.assertIn('text/html',res.headers['content-type'])
        contract=client.request('GET','/api/v1/openapi.json')
        self.assertEqual(contract.status,200)
        spec=contract.json()
        self.assertTrue(spec['openapi'].startswith('3.'))
        paths={p.removeprefix('/api/v1'):value for p,value in spec['paths'].items()}
        for route,verb in [('/login','post'),('/session','get'),('/logout','post'),
                           ('/people','post'),('/orders','post'),('/orders','get'),
                           ('/messages','get'),('/exports/ledger','post'),('/exports/papers','post')]:
            self.assertIn(verb,paths[route],route)
        self.assertTrue(any(k.startswith('/people/{') and 'patch' in op for k,op in paths.items()))
        self.assertTrue(any(k.startswith('/orders/{') and k.endswith('/actions') and 'post' in op
                            for k,op in paths.items()))
        for method in ['post','get']:
            self.assertIn('responses',paths['/orders'][method])
        spec_text=json.dumps(spec,ensure_ascii=False)
        for field in ['Idempotency-Key','X-CSRF-Token','version','handler','users','approve','return','reassign']:
            self.assertIn(field,spec_text)
        self.assertTrue((PROJECT/'docs'/'数据库设计.md').is_file())

    def test_readiness_fails_closed_for_missing_schema_trigger(self):
        app=Client(self.app)
        self.assertEqual(app.request('GET','/ready').status,200)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('DROP TRIGGER receipt_complete')
        self.assertEqual(app.request('GET','/ready').status,503)
        self.assertEqual(app.request('GET','/health').status,200)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name=?",
                                           ('receipt_complete',)).fetchone())

    def test_backup_restores_data_and_wrong_schema_is_detected(self):
        from cabinet.database import backup, initialize
        created=self.act('e',self.create(take='10:00',back='11:00'),'approve')
        backup_path=Path(self.tmp.name)/'point-in-time.db'
        backup(self.db,backup_path)
        self.act('f',created,'return')
        working=self.db
        self.db=backup_path; self.app=create_app(backup_path,secure_cookie=False);self.sessions.clear()
        saved=self.rows('f','device')[0]
        self.assertEqual((saved['id'],saved['status']), (created['id'],'manual'))
        self.db=working; self.app=create_app(working,secure_cookie=False);self.sessions.clear()
        self.assertEqual(self.rows('f','device')[0]['status'],'returned')
        with self.assertRaises(FileExistsError): backup(working,backup_path)
        with closing(sqlite3.connect(backup_path)) as c, c:
            c.execute('PRAGMA user_version=99')
        with self.assertRaises(RuntimeError): initialize(backup_path)
        with closing(sqlite3.connect(backup_path)) as c, c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],99)

    def test_multiple_doors_names_exact_filter_and_snapshot_signatures(self):
        # 2 applicants -> 2 distinct doors on floor 7 -> formatted as 7-018、7-026
        payload=self.payload(users=['b','c'],doors=['018',' 026 '])
        created=self.ok(self.req('a','POST','/orders',payload,key=uuid4().hex))
        self.assertFalse(created['summaryOnly'])
        self.assertEqual(created['doors'],['7-018','7-026'])
        self.assertEqual(self.ids('a','mine',door='026'),[created['id']])
        self.assertEqual(self.ids('a','mine',door='7-026'),[created['id']])
        self.assertEqual(self.ids('d','mine',q='026'),[])
        row=self.ok(self.req('e','GET',f"/orders/{created['id']}?view=approval"))
        self.assertEqual(row['doors'],['7-018','7-026'])
        self.assertEqual(row['door'],'7-018、7-026')
        self.assertFalse(row['doorCountMismatch'])
        self.assertEqual(self.ids('e','approval',door='026'),[row['id']])
        self.assertEqual(self.ids('e','approval',q='7-026'),[row['id']])
        self.assertEqual(self.ids('e','approval',door='26'),[])
        self.person('s','e',name='周明')
        approved=self.act('e',row,'approve')
        self.person('s','e',name='后续新名')
        self.person('s','b',name='后来改名')
        row=self.ok(self.req('m','GET',f"/orders/{created['id']}?view=ledger"))
        self.assertEqual(row['approverName'],'周明')
        self.assertEqual(self.ledger()[0][4:8],['7-018、7-026','会议使用','方可、陈思','周明'])
        paper=read_form(self.papers([row['id']]).body)['rows']
        self.assertEqual(paper[2][3],'7-018、7-026')
        self.assertEqual(paper[5],['申请人签字：','方可、陈思','部门负责人签字：','周明'])
        self.assertEqual(paper[6][1],'王岚')
        # Strict 1-to-1 checks: duplicate doors, mismatched count (3 doors for 2 users, 1 door for 2 users, 2 doors for 1 user), or invalid types rejected!
        for data in [
            dict(payload,door='018'),
            dict(payload,doors=[]),
            dict(payload,doors=['']),
            dict(payload,doors=[18, 26]),
            dict(payload,doors=['018','018']),
            dict(payload,doors=['018','026','007']),
            self.payload(users=['a'],door='018、026'),
        ]:
            self.bad(self.req('a','POST','/orders',data,key=uuid4().hex),(400,))
        # Comma-separated multi-door string "1, 2" for 2 applicants on floor 8 -> normalized to 8-001、8-002!
        comma_multi=self.create('a',users=['b','c'],floor='8',door='1, 2',start='2026-11-20',end='2026-11-20')
        self.assertEqual(comma_multi['doors'],['8-001','8-002'])
        self.assertEqual(comma_multi['door'],'8-001、8-002')
        self.assertFalse(comma_multi['doorCountMismatch'])

    def test_paper_selection_across_pages_and_batches(self):
        from cabinet import database,domain
        from contextlib import closing
        with closing(database.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            booked=[]
            for i in range(202):
                row=domain.create(db,'a',self.payload(floor='12'))
                domain.action(db,'e',row['id'],{'action':'approve','version':row['version']})
                booked.append(row['id'])
        manual=self.act('e',self.create(take='10:00',back='11:00',floor='12'),'approve')
        self.create(floor='12')
        self.act('e',self.create(floor='12'),'reject',note='不适用')
        self.act('e',self.create(floor='7'),'approve')
        query={'view':'ledger','filters':{'floor':'12'}}
        path='/exports/paper-selection'
        self.bad(self.req('b','POST',path,query),(403,))
        self.bad(self.req('m','POST',path,dict(query,view='mine')),(403,))
        result=self.ok(self.req('f','POST',path,query))
        self.assertEqual(result,{'matched':203,'printable':203,'pendingReturn':1,'ids':[*booked,manual['id']]})
        self.assertIn(manual['id'],result['ids'])
        self.assertEqual(self.ok(self.req('m','POST',path,{'view':'ledger','filters':{'floor':'empty'}})),
                         {'matched':0,'printable':0,'pendingReturn':0,'ids':[]})
        self.bad(self.papers(booked),(400,))
        first=self.papers(booked[:200]);self.assertEqual(first.status,200)
        with ZipFile(BytesIO(first.body)) as pack:
            self.assertEqual(pack.namelist(), [f'临时开柜审批表-{id}.docx' for id in booked[:200]])
        tail=self.papers(booked[200:]);self.assertEqual(tail.status,200)
        with ZipFile(BytesIO(tail.body)) as pack:
            self.assertEqual(len(pack.namelist()),2)
        self.person('s','f',ledger=False)
        self.bad(self.papers(booked[200:],uid='f'),(403,))
        self.bad(self.req('f','POST',path,query),(403,))

    def test_history_names_survive_rename_and_inactive_members(self):
        o=self.act('e',self.create(),'approve')
        self.person('s','a',name='更名使用人',active=False)
        self.person('s','e',name='更名审批员',active=False)
        self.person('s','f',name='更名经办员',active=False)
        line=self.ledger()[0]
        self.assertEqual(line[6:],['林清','周宁','王岚'])
        form=read_form(self.papers([o['id']]).body)
        self.assertEqual(form['rows'][1][1],'林清')
        self.assertEqual(form['rows'][6][1],'王岚')

    def test_version_and_replay_do_not_repeat_decision_or_notifications(self):
        o=self.create();key=uuid4().hex
        completed=self.act('e',o,'approve',key=key)
        count=len(self.notices('a',o['id']))
        duplicate=self.act('e',o,'approve',key=key)
        self.assertEqual(duplicate['id'],completed['id'])
        self.assertEqual(len(self.notices('a',o['id'])),count)
        self.bad(self.attempt('e',o,'reject',note='重复决定',key=key),(409,))
        self.bad(self.attempt('e',o,'reject',note='旧版本提交'),(409,))
        self.assertEqual(self.rows('m','ledger')[0]['version'],completed['version'])

    @unittest.skipUnless(os.environ.get('CABINET_TEST_DOM')=='1',
                         '设置 CABINET_TEST_DOM=1 并提供 Node/happy-dom 以执行真实前端脚本联调')
    def test_final_client_dom_to_wsgi_sqlite(self):
        env={**os.environ,'CABINET_QA_PASSWORD':self.password,'PYTHONDONTWRITEBYTECODE':'1',
             'PYTHONPATH':str(PROJECT)+os.pathsep+os.environ.get('PYTHONPATH','')}
        proc=subprocess.run(['node',str(PROJECT/'tests'/'browser_flow.mjs'),
                             sys.executable,str(self.db)],
                            cwd=PROJECT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                            text=True,timeout=100)
        self.assertEqual(proc.returncode,0,proc.stdout)
        counts=json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual((counts['approved'],counts['returned'],counts['xlsx'],counts['docx']),(1,1,1,1))
        self.assertGreater(counts['requests'],20)
        self.assertEqual(self.rows('m','ledger')[0]['status'],'returned')

    @unittest.skipUnless(os.environ.get('CABINET_TEST_TCP')=='1',
                         '现场/允许本地监听的环境中设置 CABINET_TEST_TCP=1 执行真实 TCP')
    def test_v23_real_loopback_http(self):
        with make_server('127.0.0.1',0,self.app,server_class=DepartmentServer,
                         handler_class=RequestHandler) as server:
            th=Thread(target=server.serve_forever,daemon=True);th.start()
            cookies, tokens = {}, {}
            def call(uid, method, route, data=None, *, key=None):
                http=HTTPConnection('127.0.0.1',server.server_port,timeout=10)
                headers={'Content-Type':'application/json'}
                if uid in cookies:headers.update({'Cookie':cookies[uid], 'X-CSRF-Token':tokens[uid]})
                if key:headers['Idempotency-Key']=key
                try:
                    http.request(method,'/api/v1'+route,None if data is None else json.dumps(data).encode(),headers)
                    response=http.getresponse()
                    raw=response.read()
                    self.assertTrue(200<=response.status<300,(route,response.status,raw[:150]))
                    if route=='/login':
                        cookie=SimpleCookie();cookie.load(response.getheader('Set-Cookie'))
                        cookies[uid]='; '.join(v.OutputString(attrs=[]) for v in cookie.values())
                        tokens[uid]=json.loads(raw)['data']['csrf']
                    return json.loads(raw)['data'] if 'application/json' in response.getheader('Content-Type','') else raw
                finally:
                    http.close()
            try:
                for uid in ('a','e','f','m'):
                    call(uid,'POST','/login',{'id':uid,'password':self.password})
                    self.assertEqual(call(uid,'GET','/session')['user']['id'], uid)
                order=call('a','POST','/orders',self.payload(take='10:00',back='11:00'),key=uuid4().hex)
                route='/orders/'+order['id']+'/actions'
                approved=call('e','POST',route,{'action':'approve','version':order['version']},key=uuid4().hex)
                self.assertEqual(approved['status'],'manual')
                self.assertEqual(len(workbook(call('m','POST','/exports/ledger',{'filters':{}}))),2)
                done=call('f','POST',route,{'action':'return','version':approved['version']},key=uuid4().hex)
                self.assertEqual(done['status'],'returned')
                self.assertTrue(read_form(call('m','POST','/exports/papers',
                                               {'ids':[order['id']],'view':'ledger'}))['water'])
            finally:
                server.shutdown();th.join(5)


def browser_bridge(db_path):
    """测试专用：将 Node fetch 的消息交给正式 WSGI app，每窗口一份 cookie。"""
    app=create_app(db_path,secure_cookie=False)
    clients={}
    for line in sys.stdin:
        record=json.loads(line)
        browser_id=record['window']
        client=clients.setdefault(browser_id,Client(app))
        res=client.request(record['method'],record['path'],record.get('body'),csrf=False,
                           headers=record.get('headers',{}))
        print(json.dumps({'seq':record['seq'],'status':res.status,'headers':res.headers,
                          'base64':base64.b64encode(res.body).decode('ascii')}),flush=True)


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--browser-bridge':
        browser_bridge(sys.argv[2])
    else:
        unittest.main()
