"""1.1 业务验收：完整 WSGI → SQLite 调用链，不接触运行中的数据库。"""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from io import BytesIO
import json
from pathlib import Path
import secrets
import sqlite3
import tempfile
from threading import Barrier
import unittest
from urllib.parse import urlencode
from uuid import uuid4
from wsgiref.util import setup_testing_defaults

from cabinet.auth import bootstrap
from cabinet.database import initialize
from cabinet.web import create_app


class Reply:
    def __init__(self, status, headers, body):
        self.status = int(status.split()[0])
        self.headers = {name.lower(): value for name, value in headers}
        self.body = body

    def json(self):
        return json.loads(self.body)


class Client:
    """构造标准 WSGI environ。cookie 由各客户端独立管理。"""
    def __init__(self, app):
        self.app = app
        self.cookies = SimpleCookie()
        self.csrf = None

    def request(self, method, path, body=None, *, key=None, csrf=True, headers=None):
        env = {}
        setup_testing_defaults(env)
        uri, _, query = path.partition('?')
        data = b'' if body is None else json.dumps(body, ensure_ascii=False).encode()
        env.update({
            'REQUEST_METHOD': method, 'PATH_INFO': uri, 'QUERY_STRING': query,
            'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(data)),
            'wsgi.input': BytesIO(data), 'REMOTE_ADDR': '127.0.0.1',
            'HTTP_HOST': 'localhost', 'SERVER_NAME': 'localhost',
            'HTTP_COOKIE': '; '.join(v.OutputString(attrs=[]) for v in self.cookies.values()),
        })
        if csrf and self.csrf:
            env['HTTP_X_CSRF_TOKEN'] = self.csrf
        if key is not None:
            env['HTTP_IDEMPOTENCY_KEY'] = key
        for k, v in (headers or {}).items():
            env['HTTP_' + k.upper().replace('-', '_')] = v
        observed = []
        def start_response(status, response_headers, exc_info=None):
            observed.append((status, response_headers))
        stream = self.app(env, start_response)
        try:
            content = b''.join(stream)
        finally:
            if hasattr(stream, 'close'):
                stream.close()
        status, response_headers = observed[0]
        for name, val in response_headers:
            if name.lower() == 'set-cookie':
                self.cookies.load(val)
        return Reply(status, response_headers, content)


class APIHarness(unittest.TestCase):
    """每类一次创建密码样本，每例用 SQLite backup 建全新的文件型库。"""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.seed_dir = tempfile.TemporaryDirectory(prefix='cabinet-seed-')
        cls.addClassCleanup(cls.seed_dir.cleanup)
        cls.template = Path(cls.seed_dir.name) / 'seed.db'
        cls.password = 'Qa7!' + secrets.token_urlsafe(24)
        initialize(cls.template)
        bootstrap(cls.template, 's', '配置员', '测试部', cls.password)
        admin = Client(create_app(cls.template, secure_cookie=False))
        res = admin.request('POST', '/api/v1/login', {'id':'s', 'password':cls.password})
        if res.status != 200:
            raise AssertionError(('fixture admin login', res.status, res.body))
        admin.csrf = res.json()['data']['csrf']
        for uid, name, roles in [
            ('a','林清',{}), ('b','方可',{}), ('c','陈思',{}), ('d','丁一',{}),
            ('e','周宁',{'approve':True}), ('g','顾远',{'approve':True}),
            ('f','王岚',{'device':True,'roster':True,'ledger':True}),
            ('h','韩越',{'device':True,'roster':True,'ledger':True}),
            ('m','许佳',{'admin':True}),
        ]:
            res = admin.request('POST', '/api/v1/people', {'id':uid,'name':name,'dept':'测试部',**roles})
            if res.status not in (200,201):
                raise AssertionError(('fixture provision',uid,res.status,res.body))
            res = admin.request('POST',f'/api/v1/people/{uid}/password',{'newPassword':cls.password})
            if res.status not in (200,204):
                raise AssertionError(('fixture credential',uid,res.status,res.body))
        admin.request('POST','/api/v1/logout',{})

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='cabinet-check-')
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'test.db'
        a, b = sqlite3.connect(self.template), sqlite3.connect(self.db)
        try:
            a.backup(b)
        finally:
            a.close(); b.close()
        self.app = create_app(self.db, secure_cookie=False)
        self.sessions = {}

    def login(self, uid, password=None):
        c = Client(self.app)
        response = c.request('POST','/api/v1/login',{'id':uid,'password':password or self.password})
        session = self.ok(response)
        self.assertEqual(session['user']['id'], uid)
        c.csrf = session['csrf']
        self.sessions[uid] = c
        return c

    def client(self, uid):
        return self.sessions.get(uid) or self.login(uid)

    def ok(self,res):
        self.assertIn(res.status, (200,201,204), (res.status,res.body[:650]))
        return None if not res.body else res.json()['data']

    def bad(self,res,statuses=(400,403,404,409,422)):
        self.assertIn(res.status,statuses,(res.status,res.body[:350]))
        err = res.json()['error']
        self.assertTrue(err['code'])
        self.assertTrue(err['message'])
        return err

    def req(self,uid,method,path,payload=None,**kwargs):
        return self.client(uid).request(method,'/api/v1'+path,payload,**kwargs)

    def payload(self, uid='a', **changes):
        users = changes.get('users', [uid])
        base = {'users':users,'approver':'e','handler':'f','start':'2026-11-19',
                'end':'2026-11-19','take':'09:30','back':'11:30','floor':'7',
                'reason':'会议使用','note':''}
        if not ({'door', 'doors', 'doorItems'} & set(changes)):
            default_map = {'a': '018', 'b': '019', 'c': '020', 'd': '021', 'e': '022', 'f': '023', 'g': '024', 'h': '025'}
            if isinstance(users, list) and len(users) > 1:
                base['doors'] = [default_map.get(u, f'{30+i:03d}') for i, u in enumerate(users)]
            elif isinstance(users, list) and len(users) == 1 and isinstance(users[0], str):
                base['door'] = default_map.get(users[0], '018')
            else:
                base['door'] = '018'
        return {**base, **changes}

    def create(self,uid='a',**changes):
        return self.ok(self.req(uid,'POST','/orders',self.payload(uid,**changes),key=uuid4().hex))

    def attempt(self,uid,row,action,*,key=None,**extra):
        return self.req(uid,'POST',f'/orders/{row["id"]}/actions',
                        {'action':action,'version':row['version'],**extra},key=key or uuid4().hex)

    def act(self,uid,row,action,**extra):
        return self.ok(self.attempt(uid,row,action,**extra))

    def listing(self,uid,view,**filters):
        query = urlencode({'view':view,'page':1,'size':200,**filters})
        return self.ok(self.req(uid,'GET','/orders?'+query))

    def rows(self,uid,view,**filters):
        return self.listing(uid,view,**filters)['items']

    def ids(self,uid,view,**filters):
        return [r['id'] for r in self.rows(uid,view,**filters)]

    def notices(self,uid,order_id):
        return [m for m in self.ok(self.req(uid,'GET','/messages')) if m['orderId']==order_id]

    def person(self,uid,person,**flags):
        return self.ok(self.req(uid,'PATCH','/people/'+person,flags))


class BusinessAcceptance(APIHarness):
    def test_v01_v29_people_permissions_independent_from_equipment(self):
        people = self.ok(self.req('s','GET','/people'))
        self.assertEqual({p['id'] for p in people if p['device']},{'f','h'})
        new = self.ok(self.req('f','POST','/people',
                               {'id':'newperson','name':'新增申请人','dept':'测试部'}))
        self.assertFalse(new['admin'])
        self.bad(self.req('f','PATCH','/people/newperson',{'approve':True}))
        self.bad(self.req('f','PATCH','/people/s',{'active':False}))
        self.person('f','newperson',active=False)
        row = self.act('e',self.create(take='10:00',back='11:00'),'approve')
        self.person('s','f',ledger=False,roster=False)
        self.person('s','b',ledger=True,roster=True)
        self.assertIn(row['id'], self.ids('b','ledger'))
        self.bad(self.req('f','GET','/orders?view=ledger'))
        self.bad(self.attempt('b',row,'return'))
        self.assertEqual(self.rows('f','device')[0]['handler'],'f')
        self.assertEqual(self.act('f',row,'return')['closedBy'],'f')

    def test_v02_v03_v28_approval_isolation_and_other_approver(self):
        self.person('s','a',approve=True,device=True)
        self.bad(self.req('a','POST','/orders',self.payload(approver='a'),key=uuid4().hex))
        order_a=self.create(approver='e'); order_b=self.create('b',approver='a')
        order_c=self.create('c',approver='g',handler='a',take='10:00',back='11:00')
        self.assertEqual(self.ids('a','approval'),[order_b['id']])
        self.assertEqual(self.listing('e','approval')['total'],1)
        self.assertEqual(self.ids('g','approval'),[order_c['id']])
        for role, record in [('g',order_a),('e',order_b),('a',order_a)]:
            self.bad(self.req(role,'GET',f"/orders/{record['id']}?view=approval"),(403,404))
            self.bad(self.attempt(role,record,'approve'))
            self.assertNotIn(record['id'],self.ids(role,'approval',q=record['id']))
        self.assertFalse(self.notices('g',order_a['id']))
        self.act('e',order_a,'approve');self.act('a',order_b,'approve')
        manual=self.act('g',order_c,'approve')
        self.assertEqual(self.act('a',manual,'return')['closedBy'],'a')
        self.assertIn(order_a['id'],self.ids('e','approval'))
        self.assertNotIn(order_a['id'],self.ids('g','approval'))

    def test_v04_v26_cross_floor_explicit_reassignment_keeps_history(self):
        r1=self.act('e',self.create(take='10:00',back='11:00'),'approve')
        r2=self.act('e',self.create(floor='8',door='007',take='10:00',back='11:00'),'approve')
        r3=self.act('e',self.create(handler='h',take='10:00',back='11:00'),'approve')
        self.assertEqual(set(self.ids('f','device')),{r1['id'],r2['id']})
        self.assertEqual(self.ids('h','device'),[r3['id']])
        moved=self.act('a',r1,'reassign',handler='h')
        self.assertEqual((moved['status'],moved['handler']),('manual','h'))
        self.bad(self.attempt('f',moved,'return'))
        finished=self.act('h',moved,'return')
        self.assertEqual((finished['status'],finished['closedBy']),('returned','h'))
        changed=self.act('a',finished,'reassign',handler='f')
        self.assertEqual((changed['closedBy'],changed['handler']),('h','f'))
        self.assertIn(r1['id'],self.ids('h','device'))
        self.assertNotIn(r1['id'],self.ids('f','device'))

    def test_v05_v10_v11_one_proxy_form_one_period_one_decision(self):
        opts={'users':['b','c','d'],'reason':'其他','note':'访客协调 & 核对'}
        primary=self.create(**opts); another=self.create(**opts,take='13:30',back='15:00')
        self.assertNotEqual(primary['id'],another['id'])
        self.assertEqual(set(self.ids('e','approval')),{primary['id'],another['id']})
        self.assertEqual(set(self.ids('b','mine')),{primary['id'],another['id']})
        self.assertEqual(self.ids('m','mine'),[])
        mine_row=self.rows('a','mine')[0]
        self.assertFalse(mine_row['summaryOnly'])
        mine_detail=self.ok(self.req('a','GET',f"/orders/{primary['id']}?view=mine"))
        self.assertEqual((mine_detail['by'],mine_detail['users'],mine_detail['note']),('a',['b','c','d'],opts['note']))
        detail=self.ok(self.req('e','GET',f"/orders/{primary['id']}?view=approval"))
        self.assertEqual((detail['by'],detail['users'],detail['note']),('a',['b','c','d'],opts['note']))
        self.assertEqual(self.act('e',primary,'approve')['status'],'auto')
        self.assertEqual(self.act('e',another,'reject',note='安排变更')['status'],'rejected')

    def test_v06_v07_v08_v13_business_dates_and_automatic_multiday(self):
        for start,end,take,back in [
            ('2026-11-19','2026-11-19','09:30','11:30'),
            ('2026-11-25','2026-11-27','09:30','11:30'),
            ('2026-12-31','2027-01-02','09:30','15:00')]:
            row=self.create(start=start,end=end,take=take,back=back)
            approved=self.act('e',row,'approve')
            self.assertEqual((approved['start'],approved['end'],approved['status']), (start,end,'auto'))
            self.assertNotIn(row['id'],self.ids('f','device'))
            self.assertIn(row['id'],self.ids('m','ledger',**{'from':start,'to':start}))
            self.assertFalse(any(k in approved for k in ['created_at','createdAt','submittedAt','submissionDate']))
        self.assertEqual(self.ids('m','ledger',**{'from':'2026-11-24','to':'2026-11-24'}),[])

    def test_v09_v25_three_standard_pairs_and_manual_final_values(self):
        for begin,end in [('09:30','11:30'),('13:30','15:00'),('09:30','15:00')]:
            # Both form entry paths submit exactly the same business values.
            for source in ['手填','快捷']:
                with self.subTest(begin=begin,end=end,entry=source):
                    row=self.act('e',self.create(take=begin,back=end),'approve')
                    self.assertEqual(row['status'],'auto')
                    self.assertFalse(row.get('closedBy'))
                    self.bad(self.attempt('f',row,'return'))
        self.assertEqual(self.ids('f','device'),[])
        manual=self.act('e',self.create(take='10:00',back='11:00'),'approve')
        self.assertEqual(manual['status'],'manual')
        before=self.listing('a','mine')['total']
        for begin,end in [('09:29','11:30'),('13:30','15:01')]:
            self.bad(self.req('a','POST','/orders',self.payload(take=begin,back=end),key=uuid4().hex))
        self.assertEqual(self.listing('a','mine')['total'],before)

    def test_v12_v16_personal_messages_reject_and_delete(self):
        row=self.create()
        initial=self.notices('e',row['id'])
        self.assertEqual(len(initial),1)
        self.bad(self.req('g','POST',f"/messages/{initial[0]['id']}/read",{}),(403,404))
        read=self.ok(self.req('e','POST',f"/messages/{initial[0]['id']}/read",{}))
        self.assertTrue(read['read'])
        self.bad(self.attempt('e',row,'reject',note='   '))
        self.assertEqual(self.rows('e','approval')[0]['status'],'pending')
        rejected=self.act('e',row,'reject',note='用柜安排调整')
        self.assertEqual(rejected['reject'],'用柜安排调整')
        self.assertTrue(self.notices('a',row['id']))
        self.assertTrue(self.notices('f',row['id']))
        self.assertNotIn(row['id'],self.ids('f','ledger'))
        self.assertNotIn(row['id'],self.ids('f','device'))
        self.act('a',rejected,'delete')
        self.assertNotIn(row['id'],self.ids('a','mine'))
        self.assertEqual(self.notices('e',row['id']),[])
        manual=self.act('e',self.create(take='10:00',back='11:00'),'approve')
        self.assertTrue(self.notices('a',manual['id']))
        self.assertTrue(self.notices('f',manual['id']))

    def test_v15_withdraw_removes_work_and_unrelated_pending_survives_restart(self):
        row=self.create(); keep=self.create()
        self.bad(self.attempt('b',row,'withdraw'))
        self.act('a',row,'withdraw')
        self.assertEqual(self.notices('e',row['id']),[])
        self.assertNotIn(row['id'],self.ids('e','approval'))
        self.bad(self.attempt('e',row,'approve'))
        self.app=create_app(self.db,secure_cookie=False)
        self.sessions.clear()
        self.assertEqual(self.ids('e','approval'),[keep['id']])
        self.assertEqual(self.act('e',keep,'approve')['status'],'auto')

    def test_v24_approval_cardinality_and_input_validation_have_no_side_effects(self):
        for changes in [{'approver':''},{'approver':['e','g']},{'approver':'b'},
                        {'users':[]},{'users':['not_a_person']},{'handler':'b'},
                        {'start':'2026-02-30'},{'start':'2026-12-31','end':'2026-11-01'}]:
            with self.subTest(changes=changes):
                self.bad(self.req('a','POST','/orders',self.payload(**changes),key=uuid4().hex))
        self.assertEqual(self.ids('a','mine'),[])
        self.assertEqual(self.ok(self.req('e','GET','/messages')),[])

    def test_v14_v27_multiday_manual_one_final_return_and_authorization(self):
        row=self.create(start='2026-11-25',end='2026-11-27',take='10:00',back='11:00')
        manual=self.act('e',row,'approve')
        self.assertEqual((manual['status'],manual['start'],manual['end']),('manual','2026-11-25','2026-11-27'))
        self.assertEqual(self.ids('f','device'),[row['id']])
        self.bad(self.attempt('m',manual,'return'))
        self.assertIn(row['id'],self.ids('f','ledger'))
        # Approved manual order IS eligible for approval sheet export; pending order is not.
        self.assertEqual(self.req('m','POST','/exports/papers',{'view':'ledger','ids':[row['id']]}).status, 200)
        pending_row = self.create(take='10:00', back='11:00')
        self.bad(self.req('a','POST','/exports/papers',{'view':'mine','ids':[pending_row['id']]}), (409,))
        key=uuid4().hex
        first=self.act('f',manual,'return',key=key)
        self.act('f',manual,'return',key=key)
        result=self.rows('f','device')[0]
        self.assertEqual(result['version'],first['version'])
        self.assertEqual((result['closedBy'],result['status']),('f','returned'))
        self.assertEqual(self.ids('f','device',status='manual'),[])

    def test_v30_proxy_results_limited_to_authorized_management(self):
        passed=self.act('e',self.create(users=['b','c']),'approve')
        row=self.create(users=['b','c'])
        rejected=self.act('e',row,'reject',note='代填调整')
        self.assertEqual(set(self.ids('m','proxy')),{row['id'],passed['id']})
        self.assertTrue(self.notices('m',row['id']))
        self.assertTrue(self.notices('m',passed['id']))
        for uid in ('a','b','c','f'):
            self.bad(self.req(uid,'GET',f"/orders/{row['id']}?view=proxy"),(403,404))
        for uid in ('b','c','f'):
            self.bad(self.attempt(uid,rejected,'delete'))
        self.assertNotIn(row['id'],self.ids('m','ledger'))
        self.act('m',rejected,'delete')
        self.assertEqual(self.ids('m','proxy'),[passed['id']])

    def test_v22_concurrent_withdraw_vs_approve_and_idempotent_creation(self):
        key=uuid4().hex
        one=self.ok(self.req('a','POST','/orders',self.payload(),key=key))
        two=self.ok(self.req('a','POST','/orders',self.payload(),key=key))
        self.assertEqual(one['id'],two['id'])
        self.bad(self.req('a','POST','/orders',self.payload(door='007'),key=key),(409,))
        self.assertEqual(self.ids('e','approval'),[one['id']])
        self.assertEqual(len(self.notices('e',one['id'])),1)
        clients=[self.client('a'),self.client('e')]
        sync=Barrier(2)
        def run(args):
            c,action=args
            sync.wait(timeout=6)
            return c.request('POST',f"/api/v1/orders/{one['id']}/actions",
                             {'action':action,'version':one['version']},key=uuid4().hex)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(run,zip(clients,['withdraw','approve'])))
        self.assertEqual(sum(200<=r.status<300 for r in responses),1,[r.status for r in responses])
        self.assertTrue(all(r.status in (200,201,204,403,404,409) for r in responses))
        rows=self.rows('e','approval')
        self.assertTrue(not rows or len(rows)==1 and rows[0]['status']=='auto')
        self.assertEqual(len(self.rows('m','ledger')),len(rows))

    def test_multimember_manual_only_one_receipt_after_final_return(self):
        row=self.act('e',self.create(users=['b','c'],take='10:00',back='11:00'),'approve')
        self.assertEqual(len(self.rows('f','device',status='manual')),1)
        self.assertEqual(self.rows('m','proxy')[0]['users'],['b','c'])
        pending_proxy=self.create(users=['b','c'],take='10:00',back='11:00')
        self.bad(self.req('m','POST','/exports/papers',{'view':'proxy','ids':[pending_proxy['id']]}),(409,))
        self.assertEqual(self.req('m','POST','/exports/papers',{'view':'proxy','ids':[row['id']]}).status,200)
        # 设备全部实际归还后的两次终端操作使用相同版本、不同请求号。
        f1=self.client('f');f2=self.login('f'); barrier=Barrier(2)
        def finish(client):
            barrier.wait(timeout=6)
            return client.request('POST',f"/api/v1/orders/{row['id']}/actions",
                                  {'action':'return','version':row['version']},key=uuid4().hex)
        with ThreadPoolExecutor(max_workers=2) as pool:
            out=list(pool.map(finish,[f1,f2]))
        self.assertTrue(any(r.status==200 for r in out))
        self.assertTrue(all(r.status in (200,409) for r in out))
        result=next(r for r in self.rows('m','proxy') if r['id']==row['id'])
        self.assertEqual((result['status'],result['closedBy']),('returned','f'))
        with closing(sqlite3.connect(self.db)) as conn, conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM return_receipts').fetchone()[0],1)

    def test_approved_input_cannot_be_reused_for_other_actions(self):
        row=self.create();approved=self.act('e',row,'approve')
        self.bad(self.attempt('a',approved,'withdraw'))
        self.bad(self.attempt('a',approved,'delete'))
        self.bad(self.attempt('f',approved,'return'))
        self.bad(self.attempt('g',approved,'reassign',handler='h'))
        self.assertEqual(self.rows('e','approval')[0]['status'],'auto')

    def test_last_admin_and_deactivated_person_restrictions(self):
        self.person('s','m',admin=False)
        self.bad(self.req('s','PATCH','/people/s',{'active':False}),(409,))
        self.bad(self.req('s','PATCH','/people/s',{'admin':False}),(409,))
        self.person('s','c',active=False)
        self.bad(self.req('a','POST','/orders',self.payload(users=['b','c']),key=uuid4().hex))
        self.assertEqual(self.listing('a','mine')['total'],0)
