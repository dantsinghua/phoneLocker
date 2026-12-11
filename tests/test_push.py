import base64
from contextlib import closing
import json

from cabinet import database, push, vapid
from cabinet.errors import APIError
from tests.test_business import APIHarness


class ApprovalAlerts(APIHarness):
    def enable(self, actor, endpoint=None):
        return self.ok(self.req(actor,'POST','/push/subscribe',{'endpoint':endpoint}))

    def notices(self, actor):
        return self.ok(self.req(actor,'POST','/push/pending',{}))['items']

    def test_ownership_badges_read_and_retract(self):
        self.bad(self.req('a','GET','/push/config'),(403,))
        self.bad(self.req('a','POST','/push/subscribe',{'endpoint':None}),(403,))
        config=self.ok(self.req('e','GET','/push/config'))
        self.assertFalse(config['enabled'])
        public=base64.urlsafe_b64decode(config['publicKey']+'=')
        self.assertEqual((len(public),public[0]),(65,4))
        self.enable('e');self.enable('g')
        r=self.create(); self.assertEqual(self.notices('g'),[])
        entries=self.notices('e')
        self.assertEqual([x['orderId'] for x in entries],[r['id']])
        nid=entries[0]['id']
        msg=self.ok(self.req('e','GET','/messages'))[0]
        self.assertTrue(msg['pendingApproval']);self.assertFalse(msg['read'])
        self.ok(self.req('g','POST','/push/ack',{'ids':[nid]}))
        self.assertEqual(self.notices('e'),entries)
        self.ok(self.req('e','POST','/push/ack',{'ids':[nid]}))
        self.assertEqual(self.notices('e'),[])
        self.assertFalse(self.ok(self.req('e','GET','/messages'))[0]['read'])
        self.ok(self.req('e','POST',f'/messages/{nid}/read',{}))
        self.assertTrue(self.ok(self.req('e','GET','/messages'))[0]['pendingApproval'])
        self.act('e',r,'approve')
        self.assertFalse(self.ok(self.req('e','GET','/messages'))[0]['pendingApproval'])
        r2=self.create();entry=self.notices('e')[0];self.act('a',r2,'withdraw')
        self.assertFalse(self.notices('e'))
        self.bad(self.req('e','POST',f'/messages/{entry["id"]}/read',{}),(404,))
        self.bad(self.req('e','GET','/orders/'+r2['id']+'?view=approval'),(404,))

    def test_queue_survives_failure_and_ends_on_logout_and_role_change(self):
        endpoint='https://fcm.googleapis.com/fcm/send/test-capability'
        self.ok(self.req('e','GET','/push/config'))
        self.enable('e',endpoint)
        self.bad(self.req('g','POST','/push/subscribe',{'endpoint':endpoint}),(409,))
        self.create()
        calls=[]
        def offline(ep,der,key):
            calls.append(ep)
            raise TimeoutError()
        with self.assertLogs('cabinet.push',level='WARNING') as log:
            self.assertTrue(push.dispatch_one(self.db,offline))
        self.assertNotIn('test-capability',str(log.output))
        self.assertFalse(push.dispatch_one(self.db,offline))
        self.assertEqual(calls,[endpoint])
        # An interrupted dispatch keeps a finite lease. Next retry can recover.
        with closing(database.connect(self.db)) as db:
            db.execute('UPDATE push_deliveries SET next_attempt=0')
        def gone(ep,der,key):return 410,''
        with self.assertLogs('cabinet.push',level='WARNING'):
            self.assertTrue(push.dispatch_one(self.db,gone))
        config=self.ok(self.req('e','GET','/push/config'))
        self.assertTrue(config['enabled']);self.assertFalse(config['background'])
        self.assertEqual(len(self.notices('e')),1)
        self.ok(self.req('e','POST','/logout',{}))
        self.login('e')
        self.assertFalse(self.ok(self.req('e','GET','/push/config'))['enabled'])
        self.assertEqual(self.notices('e'),[])
        self.enable('e',endpoint)
        self.ok(self.req('s','PATCH','/people/e',{'approve':False}))
        with closing(database.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0],0)

    def test_endpoint_limits_signatures_and_mount(self):
        for uri in ('https://fcm.googleapis.com/fcm/send/actual',
                    'https://wns2-bl2p.notify.windows.com/w/?token=test'):
            self.assertEqual(push.validated_endpoint(uri),uri)
        for uri in ('http://fcm.googleapis.com/path','https://fcm.googleapis.com.invalid/path',
                    'https://user@fcm.googleapis.com/path','https://127.0.0.1/path','https://fcm.googleapis.com:443/path'):
            with self.assertRaises(APIError):push.validated_endpoint(uri)
        der,pub=vapid.generate()
        authz=vapid.authorization(der,pub,'https://fcm.googleapis.com',push.CONTACT)
        token=authz.split('t=',1)[1].split(',')[0]; header,claims,sig=token.split('.')
        decode=lambda part:base64.urlsafe_b64decode(part+'='*(-len(part)%4))
        self.assertEqual(json.loads(decode(header))['alg'],'ES256')
        self.assertEqual(json.loads(decode(claims))['aud'],'https://fcm.googleapis.com')
        self.assertEqual(len(decode(sig)),64)
        worker=self.client('e').request('GET','/notify-sw.js')
        self.assertEqual(worker.status,200);self.assertIn(b'showNotification',worker.body)

    def test_publisher_ack_is_device_scoped_and_limits_retries(self):
        self.enable('e','https://fcm.googleapis.com/send/example')
        self.ok(self.req('e','GET','/push/config'))
        self.create()
        with closing(database.connect(self.db)) as db:
            db.execute('UPDATE push_deliveries SET attempts=?',(push.MAX_ATTEMPTS-1,))
        def accepted(ep,der,key):return 201,''
        self.assertTrue(push.dispatch_one(self.db,accepted))
        with closing(database.connect(self.db)) as db:
            db.execute('UPDATE push_deliveries SET next_attempt=0')
        self.assertFalse(push.dispatch_one(self.db,accepted))
        self.assertTrue(self.notices('e'))
        self.ok(self.req('e','POST','/push/unsubscribe',{}))
        self.assertFalse(self.notices('e'))
        late=self.ok(self.req('e','POST','/push/subscribe',{'endpoint':None,'renew':True}))
        self.assertFalse(late['enabled'])
