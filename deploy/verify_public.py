"""Check the deployed HTTPS demo without creating or changing any business records."""
import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.client import HTTPException, HTTPSConnection
from http.cookiejar import CookieJar
from http.cookies import SimpleCookie
from io import BytesIO
import json
from pathlib import Path
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request
from zipfile import BadZipFile, ZipFile


SITE = "https://infra.greydan.xin/phonelocker/"
ORIGIN = "https://infra.greydan.xin"
ASSETS = {"static/styles.css", "static/api.js", "static/app.js", "static/forms.js", "static/approval-notify.js"}
ROLES = ("approve", "device", "admin", "roster", "ledger")
MAX_BYTES = 8 * 1024 * 1024
ACCOUNTS = Path(__file__).resolve().parents[1] / "e2e/fixtures/accounts.json"


class CheckFailed(Exception):
    """All messages are locally authored, so output never includes server-supplied secrets."""


def require(ok, message):
    if not ok:
        raise CheckFailed(message)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # The sole allowed canonical redirect is inspected, never followed automatically.
        return None


@dataclass
class Response:
    status: int
    headers: object
    body: bytes

    def expect(self, status, mime):
        require(self.status == status, f"HTTP 状态应为 {status}，实际为 {self.status}")
        require(self.headers.get_content_type() == mime, "响应媒体类型不符")
        return self.body

    def data(self):
        payload = json.loads(self.expect(200, "application/json"))
        require("data" in payload, "JSON 响应缺少 data")
        return payload["data"]

    def error(self, status, code):
        payload = json.loads(self.expect(status, "application/json"))
        require(payload.get("error", {}).get("code") == code, "错误码不符")


class SiteHTTPS(HTTPSHandler):
    """Reuse the site's TLS connection across checks; cookies belong to each Client."""
    def __init__(self):
        context = ssl.create_default_context()
        super().__init__(context=context)
        self.connection = HTTPSConnection(urlsplit(SITE).hostname, timeout=20, context=context)

    def https_open(self, req):
        require(urlsplit(req.full_url).netloc == urlsplit(SITE).netloc, "请求越出指定 HTTPS 域名")
        if getattr(req, "_tunnel_host", None) or req.has_proxy():
            return super().https_open(req)
        for attempt in range(2):
            try:
                self.connection.request(req.get_method(), req.selector, req.data, dict(req.header_items()))
                reply = self.connection.getresponse()
            except (OSError, HTTPException):
                self.connection.close()
                if attempt or req.get_method() != "GET":
                    raise
                continue
            reply.url = req.full_url
            reply.msg = reply.reason
            return reply


class Client:
    def __init__(self, transport=None):
        self.opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor(CookieJar()),
                                   transport if transport is not None else SiteHTTPS())

    def request(self, route, body=None, csrf=None):
        # Callers pass only application-relative routes; the empty case is the slashless URL.
        url = SITE.rstrip("/") if route is None else urljoin(SITE, route)
        require(url == SITE.rstrip("/") or url.startswith(SITE), "请求越出指定 HTTPS 应用路径")
        require(body is None or url in (SITE + "api/v1/login", SITE + "api/v1/logout",
                                        SITE + "api/v1/exports/ledger", SITE + "api/v1/reconcile/analyze"),
                "仅登录、退出、只读 Excel 导出及只读手机柜核对接受 POST")
        headers = {"User-Agent": "PhoneLocker-Deployment-Check/1", "Accept-Encoding": "identity"}
        data = None
        if body is not None:
            headers.update({"Content-Type": "application/json", "Origin": ORIGIN})
            data = json.dumps(body).encode()
        if csrf:
            headers["X-CSRF-Token"] = csrf
        try:
            response = self.opener.open(Request(url, data=data, headers=headers), timeout=20)
        except HTTPError as exc:
            response = exc
        with response:
            content = response.read(MAX_BYTES + 1)
            require(len(content) <= MAX_BYTES, "验收响应超出读取上限")
            return Response(response.status, response.headers, content)


class AssetLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        target = (attrs.get("src") if tag == "script" else
                  attrs.get("href") if tag == "link" and attrs.get("rel") == "stylesheet" else None)
        if target:
            self.urls.add(urljoin(SITE, target))


def check_public(client):
    redirect = client.request(None)
    require(redirect.status in (301, 302, 307, 308) and
            urljoin(SITE.rstrip("/"), redirect.headers.get("Location", "")) == SITE,
            "无尾斜线地址未重定向到指定 HTTPS 入口")
    home = client.request("").expect(200, "text/html").decode()
    require("手机开柜审批" in home and 'id="login-form"' in home, "响应不是手机开柜审批登录页")
    links = AssetLinks()
    links.feed(home)
    require(links.urls == {SITE + path for path in ASSETS}, "首页资源集合或子路径不符")
    for path in sorted(ASSETS):
        reply = client.request(path)
        expected = {"text/css"} if path.endswith(".css") else {"text/javascript", "application/javascript"}
        require(reply.status == 200 and reply.body and reply.headers.get_content_type() in expected,
                f"{path} 未返回所需静态资源")
    sw = client.request("notify-sw.js")
    require(sw.status == 200 and sw.headers.get_content_type() in ("application/javascript", "text/javascript")
            and b"showNotification" in sw.body and b"notificationclick" in sw.body,
            "通知 Service Worker 的内容或入口不符")
    require(client.request("health").data()["status"] == "ok", "健康检查不通过")
    ready = client.request("ready").data()
    require(ready["status"] == "ready" and ready["schemaVersion"] == 4, "就绪状态或数据库版本不符")
    for path, title in (("api-doc", "API 对接规范"), ("db-doc", "手机开柜审批数据库设计")):
        require(title in client.request(path).expect(200, "text/html").decode(), f"{path} 标题不符")
    spec = json.loads(client.request("api/v1/openapi.json").expect(200, "application/json"))
    require(spec["info"]["title"] == "工银理财手机开柜审批 API" and
            spec["info"]["version"] == "1.4.0" and "/api/v1/login" in spec["paths"] and
            "/api/v1/cabinets" in spec["paths"] and
            "/api/v1/reconcile/analyze" in spec["paths"] and "/api/v1/reconcile/export" in spec["paths"],
            "OpenAPI 项目、版本或柜门映射/核对接口契约不符")
    servers = [urljoin(SITE + "api/v1/openapi.json", s["url"]).rstrip("/") for s in spec["servers"]]
    require(servers == [SITE.rstrip("/")], "OpenAPI 服务器地址未指向该子路径")
    download = client.request("client/install.zip")
    require("attachment" in download.headers.get("Content-Disposition", ""), "客户端附件响应不符")
    with ZipFile(BytesIO(download.expect(200, "application/zip"))) as z:
        require({"Install.vbs", "Uninstall.vbs", "使用说明.txt"} <= set(z.namelist()) and
                sum(entry.file_size for entry in z.infolist()) <= MAX_BYTES and z.testzip() is None,
                "客户端附件缺失或损坏")
    client.request("api/v1/session").error(401, "UNAUTHENTICATED")


def check_cookie(reply):
    cookies = SimpleCookie()
    for header in reply.headers.get_all("Set-Cookie") or []:
        cookies.load(header)
    session = cookies.get("cabinet_session_phonelocker")
    require(session is not None and session.value and session["path"] in ("/phonelocker", "/phonelocker/")
            and session["httponly"] and session["secure"] and session["samesite"].lower() == "strict"
            and not session["domain"], "登录 Cookie 的名称、子路径、HTTPS、HttpOnly、SameSite 或主机范围不符")


def check_account(client, person, password):
    uid = person["id"]
    login = client.request("api/v1/login", {"id": uid, "password": password})
    if not person.get("active", True) or not person.get("passwordEnabled", True):
        login.error(401, "LOGIN_FAILED")
        client.request("api/v1/session").error(401, "UNAUTHENTICATED")
        return
    result = login.data()
    roles = set(person["roles"])
    csrf = result["csrf"]
    try:
        check_cookie(login)
        session = client.request("api/v1/session").data()
        user = session["user"]
        require(session == result and bool(csrf) and user["id"] == uid and user["active"] is True
                and user["name"] == person["name"] and user["dept"] == person["dept"]
                and {"floor", "door", "cabinetDoor", "cabinetCode"} <= set(user)
                and all(user[r] is (r in roles) for r in ROLES), "登录身份或角色与测试人员数据不符")
        cab_reply = client.request("api/v1/cabinets")
        if roles & {"admin", "device", "roster"}:
            cab_data = cab_reply.data()
            require(isinstance(cab_data.get("items"), list) and cab_data.get("summary", {}).get("totalActive") == 14,
                    "设备柜门映射查询结果不符")
        else:
            cab_reply.error(403, "FORBIDDEN")
        notifications = client.request("api/v1/push/config")
        if "approve" in roles:
            device = notifications.data()
            require(len(device["publicKey"]) == 87 and isinstance(device["enabled"], bool)
                    and isinstance(device["background"], bool), "审批人通知配置不符")
        else:
            notifications.error(403, "FORBIDDEN")
        schema = client.request("api/v1/exports/headers")
        probe_csv = "记录id,操作时间,用户编号,用户姓名,操作类型,开箱类型,打开箱柜\n1,2026-11-19 09:20:00,001,陈思雨,存,人脸验证,18\n"
        import base64
        rec_payload = {"files": [{"name": "7楼探针.csv", "floor": "7", "contentBase64": base64.b64encode(probe_csv.encode("utf-8")).decode("ascii")}]}
        if roles & {"admin", "ledger"}:
            require(schema.data() == ["申请日期","取设备时间","还设备时间","保管柜楼层","柜门号码","申请原因","申请人","部门负责人","设备管理员"], "导出表头不符")
            rec_data = client.request("api/v1/reconcile/analyze", rec_payload, csrf).data()
            require(rec_data["counts"]["total"] == 1 and rec_data["parsedEvents"] == 1, "手机柜核对只读探针返回不符")
        else:
            schema.error(403, "FORBIDDEN")
            client.request("api/v1/exports/ledger", {"filters":{}}, csrf).error(403, "FORBIDDEN")
            client.request("api/v1/reconcile/analyze", rec_payload, csrf).error(403, "FORBIDDEN")
        for scope, allowed in (("mine", True), ("approval", "approve" in roles), ("device", "device" in roles),
                               ("ledger", bool(roles & {"ledger", "admin"})), ("proxy", "admin" in roles)):
            reply = client.request("api/v1/orders?view=" + scope + "&size=1")
            if not allowed:
                reply.error(403, "FORBIDDEN")
                continue
            page = reply.data()
            require(page["size"] == 1 and isinstance(page["items"], list) and 0 <= len(page["items"]) <= 1
                    and isinstance(page["total"], int) and page["total"] >= len(page["items"]),
                    f"{scope} 入口的分页响应不符")
            if scope == "approval":
                require(all(row["approver"] == uid for row in page["items"]), "审批列表出现非本人审批单")
    except Exception:
        try:
            client.request("api/v1/logout", {}, csrf)
        except (OSError, URLError, CheckFailed):
            pass
        raise
    client.request("api/v1/logout", {}, csrf).data()
    client.request("api/v1/session").error(401, "UNAUTHENTICATED")


def main():
    parser = argparse.ArgumentParser(description="固定 HTTPS 公网入口验收。退出码 0 全部通过，1 校验失败，2 无法执行，3 仅匿名检查通过。")
    parser.add_argument("--password-file", type=Path, help="私有 UTF-8 纯文本文件，只含一行共享密码")
    parser.add_argument("--report", type=Path, help="写入脱敏 JSON 结果")
    args = parser.parse_args()
    report = {"target": SITE, "started": datetime.now(timezone.utc).isoformat(), "public": "未验证",
              "accounts": {}, "scope": "公网及账号" if args.password_file else "仅公网匿名检查"}
    code = 0
    stage = "公网匿名入口"
    transport = SiteHTTPS()
    try:
        check_public(Client(transport))
        report["public"] = "通过"
        if args.password_file:
            stage = "本地测试数据"
            accounts = json.loads(ACCOUNTS.read_text(encoding="utf-8"))["accounts"]
            expected = {p["id"]: "可登录" if p.get("active", True) and p.get("passwordEnabled", True) else "拒绝登录"
                        for p in accounts}
            require(len(accounts) == len(expected) == 15
                    and all(p.get("passwordEnabled", True) for p in accounts)
                    and {uid for uid, state in expected.items() if state == "拒绝登录"} == {"mahaiyan"},
                    "15 人清单应全部设密，14 人可登录，仅马海燕停用")
            rows = args.password_file.read_text(encoding="utf-8").splitlines()
            require(len(rows) == 1 and 8 <= len(rows[0]) <= 128, "私有密码文件格式不符")
            report["accounts"] = dict.fromkeys(expected, "未验证")
            for person in accounts:
                uid = person["id"]
                stage = f"测试账号 {uid}"
                check_account(Client(transport), person, rows[0])
                report["accounts"][uid] = expected[uid] + " · 通过"
        else:
            code = 3
    except (CheckFailed, AttributeError, KeyError, TypeError, ValueError, BadZipFile) as exc:
        report["error"] = str(exc) if isinstance(exc, CheckFailed) else "返回结构或文件格式不符"
        code = 1
    except (OSError, URLError, HTTPException) as exc:
        report["error"] = "无法建立请求、读取文件或完成 TLS 校验 (%s)" % type(exc).__name__
        code = 2
    finally:
        transport.connection.close()
    if code in (1, 2):
        report["stage"] = stage
    report["exitCode"] = code
    report["finished"] = datetime.now(timezone.utc).isoformat()
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        args.report.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
