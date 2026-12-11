"""Add just the two owned locations to the active TLS vhost, preserving its text."""
from pathlib import Path
import glob
import re

HOST = "infra.greydan.xin"
MOUNT = "/phonelocker"
MARKER_V1 = "# managed: phonelocker / v1"
ROUTE_V1 = '''
    # managed: phonelocker / v1
    location = /phonelocker {
        if ($host != infra.greydan.xin) { return 404; }
        return 308 https://infra.greydan.xin/phonelocker/$is_args$args;
    }
    location ^~ /phonelocker/ {
        if ($host != infra.greydan.xin) { return 404; }
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_pass http://127.0.0.1:18772;
    }
'''
MARKER = "# managed: phonelocker / v2"
ROUTE = '''
    # managed: phonelocker / v2
    location = /phonelocker {
        if ($host != infra.greydan.xin) { return 404; }
        return 308 https://infra.greydan.xin/phonelocker/$is_args$args;
    }
    location ^~ /phonelocker/ {
        if ($host != infra.greydan.xin) { return 404; }
        client_max_body_size 25m;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_pass http://127.0.0.1:18772;
    }
'''
# Keep strings, escapes and variable braces intact even inside unrelated locations.
TOKENS = re.compile(r"""\s+|\#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{};]|(?:\\.|\$\{[^}]+\}|[^\s"'{};\#\\])+""")
CONFIG_FILE = re.compile(r"^# configuration file (/.+):$", re.M)


def vhosts(source):
    stack, args = [], []
    for token in TOKENS.finditer(source):
        word = token.group()
        if word.isspace() or word.startswith("#"):
            continue
        if word == "{":
            stack.append((tuple(args), token.end(), []))
            args = []
        elif word == "}":
            if not stack:
                raise ValueError("无法识别 Nginx 配置层级。")
            header, start, direct = stack.pop()
            if header == ("server",):
                names = [i for cmd in direct if cmd[:1] == ("server_name",) for i in cmd[1:]]
                tls = any(cmd[:1] == ("listen",) and "ssl" in cmd and
                          re.search(r"(?:^|:)443$", cmd[1]) for cmd in direct)
                if HOST in names and tls:
                    yield start, token.start(), names
            args = []
        elif word == ";":
            if stack:
                stack[-1][2].append(tuple(args))
            args = []
        else:
            args.append(word.strip("\"'"))
    if stack:
        raise ValueError("Nginx 配置块未闭合。")


def plan_route(dump):
    active_names = CONFIG_FILE.findall(dump)
    if not active_names:
        raise ValueError("nginx -T 没有输出活动配置文件名。")
    paths = {Path(s).resolve() for s in active_names}
    conf_dir = Path(active_names[0]).parent
    matched = []
    for path in sorted(paths):
        source = path.read_bytes().decode("utf-8")
        # Read-only examination of active config; never print its contents.
        for start, end, names in vhosts(source):
            matched.append((path, source, start, end, names))
    if len(matched) != 1:
        raise ValueError(f"活动配置中找到 {len(matched)} 个明确包含 infra.greydan.xin 且监听 443 ssl 的虚拟主机，无法唯一定位。")
    path, source, start, end, names = matched[0]
    if set(names) != {HOST}:
        raise ValueError("目标 HTTPS 虚拟主机还服务其他域名，请先核对独立虚拟主机配置。")
    body = source[start:end]
    managed_v2 = ROUTE in body
    managed_v1 = (not managed_v2) and (ROUTE_V1 in body)
    seen = set()

    def check_scope(content):
        args = []
        for token in TOKENS.finditer(content):
            word = token.group()
            if word.isspace() or word.startswith("#"):
                continue
            if word not in ("{", "}", ";"):
                args.append(word.strip("\"'"))
                continue
            if args[:1] == ["location"] and any(MOUNT in arg for arg in args[1:]):
                raise ValueError("目标站点已有同名路由，请核对现有配置。")
            if args[:1] == ["include"] and len(args) == 2:
                for name in glob.glob(str(conf_dir / args[1])):
                    include = Path(name).resolve()
                    if include not in paths:
                        raise ValueError("活动站点包含文件与 nginx -T 不符，请重新执行。")
                    if include not in seen:
                        seen.add(include)
                        check_scope(include.read_text())
            args = []

    stripped = body.replace(ROUTE, "", 1) if managed_v2 else (body.replace(ROUTE_V1, "", 1) if managed_v1 else body)
    check_scope(stripped)
    if managed_v2 and body.count(MARKER) == 1 and MARKER_V1 not in body:
        return path, source, source
    if managed_v1 and body.count(MARKER_V1) == 1 and MARKER not in body:
        upgraded = source[:start] + body.replace(ROUTE_V1, ROUTE, 1) + source[end:]
        return path, source, upgraded
    if MARKER in body or MARKER_V1 in body:
        raise ValueError("目标站点内标记与交付配置不一致，请核对现有站点。")
    return path, source, source[:start] + ROUTE + source[start:]
