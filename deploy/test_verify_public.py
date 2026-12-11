"""Verify the checker against the real mounted WSGI app without claiming TLS or public reachability."""
from contextlib import closing
from email.message import Message
from http.cookiejar import CookieJar
from io import BytesIO
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPCookieProcessor, HTTPSHandler, ProxyHandler
from urllib.response import addinfourl

from cabinet import database
from cabinet.web import create_app
from deploy import verify_public as probe
from e2e.fixture_service import populate_scenarios, seed_accounts


class LocalTransport(HTTPSHandler):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.requests = []

    def https_open(self, req):
        target = urlsplit(req.full_url)
        self.requests.append((req.get_method(), req.full_url))
        if target.hostname != "infra.greydan.xin" or target.scheme != "https":
            raise AssertionError("请求意外离开测试目标")
        env = {"PATH_INFO": target.path, "QUERY_STRING": target.query, "REQUEST_METHOD": req.get_method(),
               "REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": target.netloc, "wsgi.url_scheme": "https",
               "wsgi.input": BytesIO(req.data or b""), "CONTENT_LENGTH": str(len(req.data or b""))}
        for key, value in req.header_items():
            key = key.upper().replace("-", "_")
            env[key if key in ("CONTENT_TYPE", "CONTENT_LENGTH") else "HTTP_" + key] = value
        response = {}
        def start(status, headers):
            response.update(status=int(status.split()[0]), headers=Message())
            for key, val in headers:
                response["headers"][key] = val
        content = b"".join(self.app(env, start))
        result = addinfourl(BytesIO(content), response["headers"], req.full_url, response["status"])
        result.msg = "Local verification"
        return result


def client_for(app):
    transport = LocalTransport(app)
    client = probe.Client()
    client.opener = build_opener(ProxyHandler({}), probe.NoRedirect(), HTTPCookieProcessor(CookieJar()), transport)
    return client, transport


def records(path):
    tables = ("orders", "accounts", "order_users", "return_receipts", "assignment_changes",
              "notifications", "request_keys")
    with closing(database.connect(path)) as connection:
        return {table: [tuple(r) for r in connection.execute("SELECT * FROM " + table)] for table in tables}


class VerificationTests(unittest.TestCase):
    def test_complete_probe_preserves_records_and_revokes_its_sessions(self):
        with TemporaryDirectory() as temp:
            db = Path(temp) / "new.sqlite3"
            password = secrets.token_urlsafe(24)
            seed_accounts(db, password)
            populate_scenarios(db)
            before = records(db)
            app = create_app(db, secure_cookie=True, mount_path="/phonelocker")
            probe.check_public(client_for(app)[0])
            accounts = json.loads(probe.ACCOUNTS.read_text(encoding="utf-8"))["accounts"]
            for person in accounts:
                with self.subTest(uid=person["id"]):
                    probe.check_account(client_for(app)[0], person, password)
            self.assertEqual(before, records(db))
            with closing(database.connect(db)) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM sessions").fetchone()[0], 0)

    def test_redirects_never_forward_login_or_get_to_another_request(self):
        for method, target in (("GET", "https://example.invalid/"), ("GET", probe.SITE.replace("https:", "http:")),
                               ("POST", "https://example.invalid/"), ("POST", probe.SITE + "health")):
            with self.subTest(method=method, target=target):
                def redirect(env, start):
                    start("302 Found", [("Location", target), ("Content-Type", "text/plain")])
                    return [b""]
                client, transport = client_for(redirect)
                result = client.request("api/v1/login", {"id": "s", "password": "synthetic"}) if method == "POST" else client.request("")
                self.assertEqual(result.status, 302)
                self.assertEqual(len(transport.requests), 1)
        with self.assertRaises(probe.CheckFailed):
            client.request("https://example.invalid/other")
        with self.assertRaises(probe.CheckFailed):
            client.request("/api/v1/login", {"id": "s", "password": "synthetic"})
        self.assertEqual(len(transport.requests), 1)

    def test_same_connection_handles_separate_checks_and_never_replays_a_post(self):
        handler = probe.SiteHTTPS()
        wire = MagicMock()
        handler.connection = wire
        get = Request(probe.SITE + "ready")
        handler.https_open(get)
        handler.https_open(get)
        self.assertEqual(wire.request.call_count, 2)
        self.assertEqual(wire.close.call_count, 0)
        wire.reset_mock()
        wire.request.side_effect = [ConnectionResetError(), None]
        handler.https_open(get)
        self.assertEqual(wire.request.call_count, 2)
        wire.reset_mock()
        wire.request.side_effect = ConnectionResetError()
        with self.assertRaises(ConnectionResetError):
            handler.https_open(Request(probe.SITE + "api/v1/login", data=b"{}"))
        self.assertEqual(wire.request.call_count, 1)

    def test_cookie_must_be_host_and_path_scoped_and_secure(self):
        fields = "cabinet_session_phonelocker=value; Secure; HttpOnly; SameSite=Strict; Path=/phonelocker/"
        for broken in (fields.replace(" Secure;", ""), fields.replace(" HttpOnly;", ""), fields.replace("Strict", "Lax"),
                       fields.replace("Path=/phonelocker/", "Path=/"), fields + "; Domain=infra.greydan.xin"):
            headers = Message()
            headers.add_header("Set-Cookie", broken)
            with self.assertRaises(probe.CheckFailed):
                probe.check_cookie(probe.Response(200, headers, b""))


if __name__ == "__main__":
    unittest.main()
