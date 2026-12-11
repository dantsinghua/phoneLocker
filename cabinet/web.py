"""Same-origin WSGI application. Every request uses its own SQLite transaction."""

from contextlib import closing
import hashlib
import hmac
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from ipaddress import ip_address
import json
import logging
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qsl, quote, urlsplit

from . import auth, database, domain, exports, push, reconcile
from .errors import APIError

BASE = "/api/v1"
ROOT = Path(__file__).resolve().parent
DOCS = ROOT.parent / "docs"
LOGGER = logging.getLogger("cabinet")
MAX_BODY = 2 * 1024 * 1024
MAX_UPLOAD_BODY = 24 * 1024 * 1024
VIEW_NAMES = {"mine", "approval", "device", "ledger", "proxy"}
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".svg": "image/svg+xml",
    ".webmanifest": "application/manifest+json",
}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def ok(data, status=200, headers=()):
    return status, "application/json; charset=utf-8", encoded({"data": data}), list(headers)


def check_fields(obj, allowed=None, required=()):
    if not isinstance(obj, dict):
        raise APIError(400, "INVALID_BODY", "请求正文必须是 JSON 对象。")
    for field in required:
        if field not in obj:
            raise APIError(400, "INVALID_FIELD", "缺少必要字段。", field)


def json_body(env, max_bytes=MAX_BODY):
    ctype = env.get("CONTENT_TYPE", "").split(";")[0].strip().lower()
    if ctype and ctype != "application/json":
        raise APIError(415, "UNSUPPORTED_MEDIA_TYPE", "请使用 application/json。")
    try:
        n = int(env.get("CONTENT_LENGTH") or 0)
    except ValueError:
        raise APIError(400, "INVALID_BODY", "正文长度无效。") from None
    if n < 0 or n > max_bytes:
        raise APIError(413, "BODY_TOO_LARGE", "请求正文超过大小限制。")
    if n == 0:
        return {}
    try:
        raw = env["wsgi.input"].read(n)
        if len(raw) != n:
            raise ValueError("incomplete")
        obj = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise APIError(400, "INVALID_JSON", "正文不是有效的 UTF-8 JSON。") from None
    if not isinstance(obj, dict):
        raise APIError(400, "INVALID_BODY", "请求正文必须是 JSON 对象。")
    return obj


def query_params(env):
    try:
        q = parse_qsl(env.get("QUERY_STRING", ""), keep_blank_values=True, max_num_fields=40, errors="strict")
    except (ValueError, UnicodeError):
        raise APIError(400, "INVALID_QUERY", "查询参数无效。") from None
    return dict(q)


def cookie_name(mount):
    return auth.COOKIE + ("_" + mount[1:] if mount else "")


def token_from(env, mount):
    cookie = SimpleCookie()
    try:
        cookie.load(env.get("HTTP_COOKIE", ""))
    except CookieError:
        return ""
    item = cookie.get(cookie_name(mount))
    return item.value if item else ""


def session_cookie(token, secure, mount):
    age = auth.SESSION_SECONDS if token else 0
    return (
        "Set-Cookie",
        f"{cookie_name(mount)}={token}; Path={mount}/; HttpOnly; SameSite=Strict; Max-Age={age}"
        + ("; Secure" if secure else ""),
    )


def view_of(value):
    if not isinstance(value, str) or value not in VIEW_NAMES:
        raise APIError(400, "INVALID_FIELD", "请指定有效的工作区。", "view")
    return value


def bounded_int(value, field, maximum):
    if (
        not isinstance(value, str)
        or not value.isascii()
        or not value.isdigit()
        or len(value) > 8
        or not 1 <= int(value) <= maximum
    ):
        raise APIError(400, "INVALID_FIELD", "分页值超出允许范围。", field)
    return int(value)


def download(result):
    name, mime, body = result
    ext = name.rsplit(".", 1)[-1]
    return (
        200,
        mime,
        body,
        [("Content-Disposition", f"attachment; filename=cabinet.{ext}; filename*=UTF-8''{quote(name, safe='')}")],
    )


def with_key(conn, actor, env, path, body, view, perform, status):
    key = (env.get("HTTP_IDEMPOTENCY_KEY") or "").strip()
    if not key:
        return ok(perform(), status)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key):
        raise APIError(400, "IDEMPOTENCY_KEY_INVALID", "Idempotency-Key 格式无效。")
    sig = hashlib.sha256(
        (path + "\n" + json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))).encode()
    ).hexdigest()
    prior = conn.execute("SELECT signature,result FROM request_keys WHERE actor_id=? AND token=?", (actor, key)).fetchone()
    if prior:
        if prior["signature"] != sig:
            raise APIError(409, "KEY_CONFLICT", "同一请求号已用于其他内容，请刷新。")
        receipt = json.loads(prior["result"])
        result = None
        if receipt:
            try:
                if view == "mine":
                    result = domain.mine_receipt(conn, actor, receipt)
                else:
                    result = domain.detail(conn, actor, view, receipt)
            except APIError as exc:
                if exc.status not in (403, 404):
                    raise
        return ok(result, status, [("Idempotent-Replay", "true")])
    result = perform()
    conn.execute(
        "INSERT INTO request_keys(actor_id,token,signature,result) VALUES(?,?,?,?)",
        (actor, key, sig, json.dumps(result["id"] if result else None)),
    )
    return ok(result, status)


def login_address(env, trust_loopback_proxy):
    peer = env.get("REMOTE_ADDR", "")
    if trust_loopback_proxy and env.get("HTTP_X_REAL_IP"):
        try:
            if ip_address(peer).is_loopback:
                return str(ip_address(env["HTTP_X_REAL_IP"]))
        except ValueError:
            pass
    return peer


def api(conn, env, path, method, secure, body, mount, trust_loopback_proxy):
    q = query_params(env)
    write = method in ("POST", "PATCH")
    origin = env.get("HTTP_ORIGIN")
    if write and origin:
        try:
            source = urlsplit(origin)
        except ValueError:
            raise APIError(403, "ORIGIN_REJECTED", "无效的浏览器来源。") from None
        host_header = (env.get("HTTP_HOST") or "").split(":", 1)[0].strip().lower()
        origin_host = (source.hostname or "").lower()
        if not origin_host or (host_header and origin_host != host_header):
            raise APIError(403, "ORIGIN_REJECTED", "请求来源与当前服务不一致。")
        if secure and source.scheme != "https":
            raise APIError(403, "ORIGIN_REJECTED", "HTTPS 服务不接受非加密来源请求。")

    token = token_from(env, mount)
    if path == "/login" and method == "POST":
        check_fields(body, required=("id", "password"))
        new_token, data = auth.login(conn, body["id"], body["password"], login_address(env, trust_loopback_proxy))
        auth.logout(conn, token)
        return ok(data, headers=[session_cookie(new_token, secure, mount)])

    user, csrf = auth.session(conn, token)
    actor = user["id"]
    sent = env.get("HTTP_X_CSRF_TOKEN", "")
    if (write or sent) and not hmac.compare_digest(csrf.encode(), sent.encode()):
        raise APIError(403, "CSRF_FAILED", "页面凭据已失效，请重新载入。")

    if path == "/session" and method == "GET":
        return ok({"user": user, "csrf": csrf})
    if path == "/logout" and method == "POST":
        auth.logout(conn, token)
        return ok(None, headers=[session_cookie("", secure, mount)])
    if path == "/password" and method == "POST":
        check_fields(body, required=("currentPassword", "newPassword"))
        auth.set_password(conn, actor, body["newPassword"], body["currentPassword"], verify_current=True)
        return ok(None, headers=[session_cookie("", secure, mount)])
    if path == "/people" and method == "GET":
        return ok(domain.people(conn, actor))
    if path == "/cabinets" and method == "GET":
        return ok(domain.list_cabinets(conn, actor))
    if path == "/cabinets" and method == "POST":
        return ok(domain.save_cabinets(conn, actor, body))
    if path == "/people" and method == "POST":
        return ok(domain.save_person(conn, actor, None, body), 201)
    person = re.fullmatch(r"/people/([^/]+)(/password)?", path)
    if person:
        target, suffix = person.groups()
        if suffix and method == "POST":
            if not user["admin"]:
                raise APIError(403, "FORBIDDEN", "仅系统管理员可设置账号密码。")
            check_fields(body, required=("newPassword",))
            auth.set_password(conn, target, body["newPassword"])
            return ok(None, headers=[session_cookie("", secure, mount)] if target == actor else [])
        if not suffix and method == "PATCH":
            return ok(domain.save_person(conn, actor, target, body))
    if path == "/orders" and method == "GET":
        view = view_of(q.pop("view", None))
        page = bounded_int(q.pop("page", "1"), "page", 99999999)
        size = bounded_int(q.pop("size", "50"), "size", 200)
        rows, total = domain.list_page(conn, actor, view, q, page, size)
        return ok({"items": rows, "total": total, "page": page, "size": size})
    if path == "/orders" and method == "POST":
        return with_key(conn, actor, env, path, body, "mine", lambda: domain.create(conn, actor, body), 201)
    order = re.fullmatch(r"/orders/([^/]+)(/actions)?", path)
    if order:
        identifier, suffix = order.groups()
        if not suffix and method == "GET":
            return ok(domain.detail(conn, actor, view_of(q.get("view")), identifier))
        if suffix and method == "POST":
            name = body.get("action")
            view = "approval" if name in ("approve", "reject") else "device" if name == "return" else "mine"
            return with_key(conn, actor, env, path, body, view, lambda: domain.action(conn, actor, identifier, body), 200)
    if path.startswith("/push/"):
        if not user["approve"]:
            raise APIError(403, "FORBIDDEN", "仅审批人可以使用审批通知设置。")
        sess = auth._key(token)
        if path == "/push/config" and method == "GET":
            return ok(push.config(conn, sess))
        if method == "POST" and path == "/push/subscribe":
            check_fields(body, required=("endpoint",))
            return ok(push.subscribe(conn, sess, body["endpoint"], body.get("renew", False)))
        if method == "POST" and path == "/push/unsubscribe":
            conn.execute("DELETE FROM push_subscriptions WHERE session_hash=?", (sess,))
            return ok(None)
        if method == "POST" and path == "/push/pending":
            return ok(push.pending(conn, sess, actor))
        if method == "POST" and path == "/push/ack":
            check_fields(body, required=("ids",))
            push.acknowledge(conn, sess, body["ids"])
            return ok(None)
    if path == "/messages" and method == "GET":
        return ok(domain.messages(conn, actor))
    msg = re.fullmatch(r"/messages/([^/]+)/read", path)
    if msg and method == "POST":
        return ok(domain.read_message(conn, actor, msg[1]))
    if path == "/exports/headers" and method == "GET":
        domain.require_ledger_access(conn, actor)
        return ok(exports.HEADERS)
    if path == "/exports/ledger" and method == "POST":
        return download(exports.ledger(conn, actor, body.get("filters", {})))
    if path == "/exports/paper-selection" and method == "POST":
        check_fields(body, required=("view",))
        filters = body.get("filters", {})
        return ok(domain.paper_selection(conn, actor, view_of(body["view"]), filters))
    if path == "/exports/papers" and method == "POST":
        check_fields(body, required=("view", "ids"))
        return download(exports.papers(conn, actor, view_of(body["view"]), body["ids"], body.get("format", "docx")))
    if path == "/reconcile/analyze" and method == "POST":
        return ok(reconcile.analyze(conn, actor, body))
    if path == "/reconcile/export" and method == "POST":
        return download(reconcile.export_report(conn, actor, body))
    raise APIError(404, "NOT_FOUND", "接口或方法不存在。")


def public(path, method, db, mount):
    if method not in ("GET", "HEAD"):
        return None
    if path == "/health":
        return ok({"status": "ok"})
    if path == "/ready":
        with closing(database.connect(db)) as conn:
            database.verify_schema(conn)
        return ok({"status": "ready", "schemaVersion": database.SCHEMA_VERSION})
    if path in ("/api-doc", "/api-doc/", "/api-docs"):
        page = (DOCS / "api-doc.html").read_text(encoding="utf-8")
        page = page.replace('href="openapi.json"', f'href="{mount}/api/v1/openapi.json"')
        page = page.replace("<!--WORKSPACE_LINK-->", f'<a href="{mount}/">业务工作台</a>')
        page = page.replace('href="database.html"', f'href="{mount}/db-doc"')
        if mount:
            page = re.sub(r"(<code>(?:GET|POST|PATCH) )/", rf"\g<1>{mount}/", page)
        return 200, "text/html; charset=utf-8", page.encode("utf-8"), []
    if path in ("/db-doc", "/db-doc/"):
        page = (DOCS / "database.html").read_text(encoding="utf-8").replace('href="api-doc.html"', f'href="{mount}/api-doc"')
        return 200, "text/html; charset=utf-8", page.encode("utf-8"), []
    if path == BASE + "/openapi.json":
        spec = (DOCS / "openapi.json").read_bytes()
        if mount:
            schema = json.loads(spec)
            schema["servers"] = [{"url": mount}]
            schema["components"]["securitySchemes"]["sessionCookie"]["name"] = cookie_name(mount)
            spec = encoded(schema)
        return 200, "application/json; charset=utf-8", spec, []
    if path == "/client/install.zip":
        folder = ROOT.parent / "client"
        return download(
            (
                "开柜审批客户端安装.zip",
                "application/zip",
                exports.packed((f.name, f.read_bytes()) for f in sorted(folder.iterdir()) if f.is_file()),
            )
        )
    if path == "/notify-sw.js":
        filename = "notify-sw.js"
    elif path == "/":
        filename = "index.html"
    elif path.startswith("/static/"):
        filename = path[len("/static/") :]
    else:
        return None
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", filename):
        raise APIError(404, "NOT_FOUND", "文件不存在。")
    file = ROOT / "static" / filename
    if file.suffix not in STATIC_TYPES or not file.is_file():
        raise APIError(404, "NOT_FOUND", "文件不存在。")
    data = file.read_bytes()
    if filename == "index.html":
        data = data.replace(b"{{mount}}", mount.encode("ascii"))
    return 200, STATIC_TYPES[file.suffix], data, []


def create_app(db_path, secure_cookie=False, mount_path="", trust_loopback_proxy=False):
    if mount_path and not re.fullmatch(r"/[A-Za-z0-9][A-Za-z0-9_-]*", mount_path):
        raise ValueError("挂载目录必须是单级路径，例如 /phonelocker。")
    db = Path(db_path).resolve()
    with closing(database.connect(db)) as conn:
        ver = conn.execute("PRAGMA user_version").fetchone()[0]
    if ver in (1, 2):
        database.migrate(db)
    with closing(database.connect(db)) as conn:
        database.verify_schema(conn)

    def application(env, start_response):
        method = env.get("REQUEST_METHOD", "GET").upper()
        path = env.get("PATH_INFO", "/")
        try:
            if mount_path and path == mount_path:
                response = (308, "text/plain; charset=utf-8", b"", [("Location", mount_path + "/")])
            else:
                if mount_path and not path.startswith(mount_path + "/"):
                    raise APIError(404, "NOT_FOUND", "页面或接口不存在。")
                path = path[len(mount_path) :]
                response = public(path, method, db, mount_path)
            if response is None:
                if not path.startswith(BASE + "/") or method not in ("GET", "POST", "PATCH"):
                    raise APIError(404, "NOT_FOUND", "页面或接口不存在。")
                endpoint = path[len(BASE) :]
                limit = MAX_UPLOAD_BODY if endpoint.startswith("/reconcile/") else MAX_BODY
                body = json_body(env, max_bytes=limit) if method in ("POST", "PATCH") else {}
                with closing(database.connect(db)) as conn:
                    read_only = (method == "GET" and endpoint != "/push/config") or endpoint in (
                        "/exports/ledger",
                        "/exports/papers",
                        "/exports/paper-selection",
                        "/reconcile/analyze",
                        "/reconcile/export",
                        "/push/pending",
                    )
                    conn.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
                    try:
                        response = api(conn, env, endpoint, method, secure_cookie, body, mount_path, trust_loopback_proxy)
                        conn.commit()
                    except APIError as exc:
                        if endpoint == "/login" and exc.code == "LOGIN_FAILED":
                            conn.commit()
                        else:
                            conn.rollback()
                        raise
            status, mime, data, extra = response
        except APIError as exc:
            status, mime, data, extra = exc.status, "application/json; charset=utf-8", encoded(exc.payload()), []
        except (sqlite3.OperationalError, RuntimeError):
            LOGGER.exception("Database/service unavailable")
            status, mime, data, extra = (
                503,
                "application/json; charset=utf-8",
                encoded({"error": {"code": "SERVICE_UNAVAILABLE", "message": "服务暂不可用，请稍后重试。"}}),
                [],
            )
        except Exception:
            LOGGER.exception("Unhandled service error")
            status, mime, data, extra = (
                500,
                "application/json; charset=utf-8",
                encoded({"error": {"code": "INTERNAL_ERROR", "message": "服务处理失败。"}}),
                [],
            )
        headers = [
            ("Content-Type", mime),
            ("Content-Length", str(len(data))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "same-origin"),
            ("X-Frame-Options", "DENY"),
            (
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; worker-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; connect-src 'self'; font-src 'self' data:; frame-ancestors 'none'; "
                "base-uri 'self'; form-action 'self'",
            ),
        ]
        start_response(f"{status} {HTTPStatus(status).phrase}", headers + extra)
        return [b"" if method == "HEAD" else data]

    return application
