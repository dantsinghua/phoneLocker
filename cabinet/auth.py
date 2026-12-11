import base64
import hashlib
import hmac
import re
import secrets
import time
from contextlib import closing

from .database import connect, verify_schema
from .errors import APIError

COOKIE = "cabinet_session"
SESSION_SECONDS = 8 * 3600
HASH_ROUNDS = 120_000
ROLES = ("active", "approve", "device", "admin", "roster", "ledger")

WEAK_PASSWORDS = {
    "12345678", "123456789", "1234567890", "88888888", "66666666", "00000000",
    "password", "password1", "password123", "qwerty123", "qwertyui", "admin123",
    "admin888", "admin1234", "abcd1234", "abc12345", "icbc1234", "welcome1",
}


def credential(value, account_id=None):
    if not isinstance(value, str) or not 8 <= len(value) <= 128:
        raise APIError(422, "INVALID_PASSWORD", "密码长度须为 8 至 128 个字符。", "newPassword")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise APIError(422, "INVALID_PASSWORD", "密码不能包含控制字符。", "newPassword")
    has_alpha = any(c.isalpha() for c in value)
    has_digit = any(c.isdigit() for c in value)
    has_symbol = any(not c.isalnum() for c in value)
    if (has_alpha + has_digit + has_symbol) < 2:
        raise APIError(422, "WEAK_PASSWORD", "密码须至少包含字母、数字、符号中的两类。", "newPassword")
    lower = value.lower()
    acct = str(account_id or "").strip().lower()
    stripped_acct = re.sub(r"[^a-z]+", "", lower)
    if len(set(lower)) < 4 or lower in WEAK_PASSWORDS or (acct and (lower == acct or stripped_acct == acct)):
        raise APIError(422, "WEAK_PASSWORD", "密码过于简单或与登录账号过于相似，请更换更安全的密码。", "newPassword")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", value.encode(), salt, HASH_ROUNDS)
    enc = lambda b: base64.b64encode(b).decode("ascii")
    return f"pbkdf2_sha256${HASH_ROUNDS}${enc(salt)}${enc(digest)}"


def matches(value, encoded):
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or not encoded:
        return False
    try:
        algorithm, rounds, salt, target = encoded.split("$")
        if algorithm != "pbkdf2_sha256" or not 10000 <= int(rounds) <= 2000000:
            return False
        result = hashlib.pbkdf2_hmac("sha256", value.encode(), base64.b64decode(salt, validate=True), int(rounds))
        return hmac.compare_digest(result, base64.b64decode(target, validate=True))
    except (ValueError, TypeError):
        return False


def account_public(row):
    keys = row.keys()
    fl = (row["floor"] if "floor" in keys else "") or ""
    dr = (row["door"] if "door" in keys else "") or ""
    return {
        "id": row["id"],
        "name": row["name"],
        "dept": row["dept"],
        "floor": fl,
        "door": dr,
        "cabinetDoor": f"{fl}-{dr}" if (fl and dr) else "",
        "cabinetCode": (row["cabinet_code"] if "cabinet_code" in keys else "") or "",
        **{k: bool(row[k]) for k in ROLES},
    }


def validate_identity(identifier, name, dept):
    if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,63}", identifier):
        raise APIError(422, "INVALID_ID", "账号标识格式无效。", "id")
    if any(not isinstance(s, str) or not 1 <= len(s.strip()) <= 80 for s in (name, dept)):
        raise APIError(422, "INVALID_PERSON", "姓名和部门须为 1 至 80 个字符。")


def bootstrap(db_path, id, name, dept, password, device_accounts=()):
    validate_identity(id, name, dept)
    hashed = credential(password, account_id=id)
    prepared = []
    for member_id, member_name, member_dept, member_password in device_accounts:
        validate_identity(member_id, member_name, member_dept)
        prepared.append((member_id, member_name.strip(), member_dept.strip(), credential(member_password, account_id=member_id)))
    if len({id, *(person[0] for person in prepared)}) != len(prepared) + 1:
        raise APIError(422, "DUPLICATE_ACCOUNT", "初始人员账号不能重复。")
    with closing(connect(db_path)) as conn, conn:
        verify_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            raise APIError(409, "ALREADY_INITIALIZED", "已有账号，请使用现有管理员登录。")
        conn.execute(
            "INSERT INTO accounts(id,name,dept,admin,password_hash) VALUES(?,?,?,1,?)",
            (id, name.strip(), dept.strip(), hashed),
        )
        conn.executemany(
            "INSERT INTO accounts(id,name,dept,device,roster,ledger,password_hash) VALUES(?,?,?,1,1,1,?)",
            prepared,
        )


def _key(value):
    return hashlib.sha256(value.encode()).hexdigest()


def login(conn, identifier, password, remote=None):
    now = int(time.time())
    identity = identifier.strip() if isinstance(identifier, str) and len(identifier.strip()) <= 64 else ""
    user_bucket = "u:" + _key(identity)
    conn.execute("DELETE FROM login_limits WHERE window_start<=?", (now - 900,))
    limit_row = conn.execute("SELECT failures FROM login_limits WHERE bucket=?", (user_bucket,)).fetchone()
    if limit_row and limit_row[0] >= 20:
        raise APIError(429, "LOGIN_LIMIT", "该账号连续登录失败次数过多，请在 15 分钟后重试或联系管理员重置密码。")
    row = conn.execute("SELECT * FROM accounts WHERE id=?", (identity,)).fetchone()
    good = bool(row and row["active"] and matches(password, row["password_hash"]))
    if not good:
        if identity:
            conn.execute(
                """INSERT INTO login_limits VALUES(?,1,?)
                   ON CONFLICT(bucket) DO UPDATE SET failures=failures+1""",
                (user_bucket, now),
            )
        raise APIError(401, "LOGIN_FAILED", "账号或密码错误，或账号已停用。")
    conn.execute("DELETE FROM login_limits WHERE bucket=?", (user_bucket,))
    conn.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions(token_hash,account_id,csrf,expires_at) VALUES(?,?,?,?)",
        (_key(token), identity, csrf, now + SESSION_SECONDS),
    )
    return token, {"user": account_public(row), "csrf": csrf}


def session(conn, token):
    if not token or len(token) > 128:
        raise APIError(401, "UNAUTHENTICATED", "请重新登录。")
    row = conn.execute(
        """SELECT a.*, s.csrf FROM sessions s JOIN accounts a ON a.id=s.account_id
           WHERE s.token_hash=? AND a.active=1 AND s.expires_at>?""",
        (_key(token), int(time.time())),
    ).fetchone()
    if not row:
        raise APIError(401, "UNAUTHENTICATED", "登录已失效，请重新登录。")
    return account_public(row), row["csrf"]


def logout(conn, token):
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (_key(token),))


def set_password(conn, target, new_password, current_password=None, *, verify_current=False):
    row = conn.execute("SELECT password_hash FROM accounts WHERE id=?", (target,)).fetchone()
    if not row:
        raise APIError(404, "NOT_FOUND", "人员不存在。")
    if verify_current and not matches(current_password, row["password_hash"]):
        raise APIError(403, "BAD_CURRENT_PASSWORD", "当前密码不正确。", "currentPassword")
    conn.execute("UPDATE accounts SET password_hash=? WHERE id=?", (credential(new_password, account_id=target), target))
    conn.execute("DELETE FROM sessions WHERE account_id=?", (target,))
    conn.execute("DELETE FROM login_limits WHERE bucket=?", ("u:" + _key(target),))
