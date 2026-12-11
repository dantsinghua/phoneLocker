"""Subpath contract for the TLS reverse proxy and the original standalone service."""
import json
import re
import secrets
import tempfile
import unittest
from contextlib import closing
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from cabinet import auth, database
from cabinet.web import create_app
from tests.test_business import Client


class MountedSite(unittest.TestCase):
    mount = '/phonelocker'
    origin = {'Host': 'infra.greydan.xin', 'Origin': 'https://infra.greydan.xin'}

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db = Path(work.name) / 'test.sqlite3'
        database.initialize(self.db)
        self.password = secrets.token_urlsafe(24)
        auth.bootstrap(self.db, 'sample', '测试', '测试部', self.password)
        self.client = Client(create_app(self.db, secure_cookie=True, mount_path=self.mount,
                                       trust_loopback_proxy=True))

    def test_prefix_redirect_links_contract_and_download(self):
        self.assertEqual(self.client.request('GET', self.mount).headers['location'], self.mount+'/')
        for outside in ('/', '/health', '/phonelocker2/', '/api/v1/login'):
            self.assertEqual(self.client.request('GET', outside).status, 404)
        get = lambda path: self.client.request('GET', self.mount+path)
        page = get('/').body.decode()
        for url in re.findall(r'(?:src|href)="(/[^"]+)"', page):
            self.assertTrue(url.startswith(self.mount+'/static/'), url)
            self.assertEqual(self.client.request('GET', url).status, 200)
        self.assertIn('data-mount-path="/phonelocker"', page)
        for suffix in ('/api-doc', '/api-doc/'):
            docs = get(suffix).body.decode()
            self.assertIn('POST /phonelocker/api/v1/login', docs)
            for url in re.findall(r'href="(/[^"]*)"', docs):
                self.assertTrue(url.startswith(self.mount+'/'), url)
                self.assertEqual(self.client.request('GET', url).status, 200)
        self.assertIn(b'href="/phonelocker/api-doc"', get('/db-doc/').body)
        spec = get('/api/v1/openapi.json').json()
        self.assertEqual(spec['servers'], [{'url': self.mount}])
        self.assertEqual(spec['components']['securitySchemes']['sessionCookie']['name'],
                         'cabinet_session_phonelocker')
        for endpoint in ('/health', '/ready'):
            self.assertEqual(get(endpoint).status, 200)
        with ZipFile(BytesIO(get('/client/install.zip').body)) as bundle:
            installer = bundle.read('Install.vbs').decode('ascii')
            pattern = re.search(r'match.Pattern = "([^"]+)"', installer)[1]
            for address in ('https://infra.greydan.xin/phonelocker',
                            'https://infra.greydan.xin/phonelocker/', 'http://localhost:18769/'):
                self.assertRegex(address, pattern)
            for invalid in ('https://infra.greydan.xin//host/', 'https://infra.greydan.xin/../',
                            'https://infra.greydan.xin/phonelocker/extra', 'https://host/path?q=1'):
                self.assertNotRegex(invalid, pattern)

    def test_cookie_origin_csrf_and_root_isolation(self):
        login = {'id': 'sample', 'password': self.password}
        base = self.mount+'/api/v1'
        wrong = dict(self.origin, Origin='http://infra.greydan.xin')
        self.assertEqual(self.client.request('POST', base+'/login', login, headers=wrong).status, 403)
        res = self.client.request('POST', base+'/login', login, headers=self.origin)
        self.assertEqual(res.status, 200)
        cookie = self.client.cookies['cabinet_session_phonelocker']
        self.assertEqual(cookie['path'], self.mount+'/')
        self.assertTrue(cookie['secure'] and cookie['httponly'])
        self.assertEqual(cookie['samesite'], 'Strict')
        root = Client(create_app(self.db))
        root.cookies = self.client.cookies.copy()
        self.assertEqual(root.request('GET', '/api/v1/session').status, 401)
        self.assertEqual(self.client.request('GET', base+'/session').status, 200)
        self.assertEqual(self.client.request('POST', base+'/logout', {}, headers=self.origin).status, 403)
        self.client.csrf = res.json()['data']['csrf']
        exported = self.client.request('POST', base+'/exports/ledger', {}, headers=self.origin)
        self.assertEqual(exported.status, 200)
        with ZipFile(BytesIO(exported.body)) as bundle:
            self.assertIn('xl/worksheets/sheet1.xml', bundle.namelist())
        out = self.client.request('POST', base+'/logout', {}, headers=self.origin)
        self.assertEqual(out.status, 200)
        self.assertIn('Path=/phonelocker/', out.headers['set-cookie'])
        self.assertEqual(self.client.request('GET', base+'/session').status, 401)

    def test_proxy_rate_limit_peer_is_trusted_only_when_opted_in(self):
        headers = {**self.origin, 'X-Real-IP': '192.0.2.4'}
        for client, base in [(self.client, self.mount), (Client(create_app(self.db)), '')]:
            res = client.request('POST', base+'/api/v1/login', {'id': 'absent', 'password': ''},
                                 headers={k: v for k,v in headers.items() if k!='Origin'})
            self.assertEqual(res.status, 401)
        with closing(database.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM login_limits WHERE bucket LIKE 'u:%'").fetchone()[0], 1)

    def test_mount_path_validation(self):
        for path in ('//host', '/x/', '/a/b', '/..', '/app?name', '/app"'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                create_app(self.db, mount_path=path)
