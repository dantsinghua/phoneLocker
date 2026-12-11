import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 4
SCHEMA_FILE = Path(__file__).with_name("schema.sql")
PUSH_SCHEMA_FILE = Path(__file__).with_name("push_schema.sql")

REQUIRED_TABLES = {
    1: {"accounts", "sessions", "login_limits", "request_keys", "orders", "order_users", "return_receipts", "assignment_changes", "notifications"},
    2: {"accounts", "sessions", "login_limits", "request_keys", "orders", "order_users", "order_doors", "return_receipts", "assignment_changes", "notifications", "push_vapid", "push_subscriptions", "push_deliveries"},
    3: {"accounts", "sessions", "login_limits", "request_keys", "orders", "order_users", "order_doors", "return_receipts", "assignment_changes", "notifications", "push_vapid", "push_subscriptions", "push_deliveries"},
    4: {"accounts", "sessions", "login_limits", "request_keys", "orders", "order_users", "order_doors", "return_receipts", "assignment_changes", "notifications", "push_vapid", "push_subscriptions", "push_deliveries"},
}
REQUIRED_TRIGGERS = {
    "accounts_no_delete",
    "accounts_last_admin",
    "accounts_stop_sessions",
    "receipt_qualification",
    "receipt_complete",
    "orders_require_receipt",
}

LEGACY_V1_SCHEMA = """
CREATE TABLE accounts (
    id            TEXT PRIMARY KEY NOT NULL CHECK(length(id) BETWEEN 1 AND 64),
    name          TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 80),
    dept          TEXT NOT NULL CHECK(length(trim(dept)) BETWEEN 1 AND 80),
    active        INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    approve       INTEGER NOT NULL DEFAULT 0 CHECK(approve IN (0,1)),
    device        INTEGER NOT NULL DEFAULT 0 CHECK(device IN (0,1)),
    admin         INTEGER NOT NULL DEFAULT 0 CHECK(admin IN (0,1)),
    roster        INTEGER NOT NULL DEFAULT 0 CHECK(roster IN (0,1)),
    ledger        INTEGER NOT NULL DEFAULT 0 CHECK(ledger IN (0,1)),
    password_hash TEXT NOT NULL DEFAULT ''
);
CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY NOT NULL,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    csrf       TEXT NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE INDEX sessions_account ON sessions(account_id);
CREATE INDEX sessions_expiry ON sessions(expires_at);
CREATE TABLE login_limits (
    bucket TEXT PRIMARY KEY NOT NULL,
    failures INTEGER NOT NULL CHECK(failures >= 0),
    window_start INTEGER NOT NULL
);
CREATE TABLE request_keys (
    actor_id  TEXT NOT NULL REFERENCES accounts(id),
    token     TEXT NOT NULL,
    signature TEXT NOT NULL,
    result    TEXT NOT NULL,
    PRIMARY KEY(actor_id, token)
);
CREATE TABLE orders (
    seq           INTEGER PRIMARY KEY AUTOINCREMENT,
    initiator_id  TEXT NOT NULL REFERENCES accounts(id),
    by_name       TEXT NOT NULL,
    approver_id   TEXT NOT NULL REFERENCES accounts(id) CHECK(approver_id <> initiator_id),
    approver_name TEXT NOT NULL,
    handler_id    TEXT NOT NULL REFERENCES accounts(id),
    handler_name  TEXT NOT NULL,
    start_date    TEXT NOT NULL CHECK(length(start_date)=10),
    end_date      TEXT NOT NULL CHECK(length(end_date)=10 AND end_date >= start_date),
    take_time     TEXT NOT NULL CHECK(length(take_time)=5 AND take_time BETWEEN '09:30' AND '15:00'),
    back_time     TEXT NOT NULL CHECK(length(back_time)=5 AND back_time BETWEEN '09:30' AND '15:00'),
    floor         TEXT NOT NULL CHECK(length(trim(floor)) BETWEEN 1 AND 64),
    door          TEXT NOT NULL CHECK(length(trim(door)) BETWEEN 1 AND 64),
    reason        TEXT NOT NULL CHECK(reason IN ('同业来访','客户接待','会议使用','外出办事','其他')),
    note          TEXT NOT NULL DEFAULT '' CHECK(length(note)<=1000 AND (reason='其他' OR note='')),
    is_proxy      INTEGER NOT NULL CHECK(is_proxy IN (0,1)),
    status        TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','auto','manual','returned','rejected')),
    reject_note   TEXT NOT NULL DEFAULT '' CHECK(length(reject_note)<=1000),
    version       INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
    CHECK ((status='rejected' AND length(trim(reject_note))>0) OR (status<>'rejected' AND reject_note='')),
    CHECK (status IN ('pending','rejected') OR
           ((status='auto') = ((take_time='09:30' AND back_time IN ('11:30','15:00'))
                            OR (take_time='13:30' AND back_time='15:00'))))
);
CREATE INDEX orders_mine ON orders(initiator_id,seq);
CREATE INDEX orders_approval ON orders(approver_id,status,seq);
CREATE INDEX orders_device ON orders(handler_id,status,seq);
CREATE INDEX orders_proxy ON orders(is_proxy,status,seq);
CREATE INDEX orders_ledger ON orders(start_date,take_time,back_time,seq) WHERE status IN ('auto','manual','returned');
CREATE TABLE order_users (
    order_seq INTEGER NOT NULL REFERENCES orders(seq) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK(position >= 0),
    account_id TEXT NOT NULL REFERENCES accounts(id),
    name_snapshot TEXT NOT NULL,
    PRIMARY KEY(order_seq,position),
    UNIQUE(order_seq,account_id)
);
CREATE INDEX order_users_by_person ON order_users(account_id,order_seq);
CREATE TABLE return_receipts (
    order_seq INTEGER PRIMARY KEY REFERENCES orders(seq),
    operator_id TEXT NOT NULL REFERENCES accounts(id),
    operator_name TEXT NOT NULL
);
CREATE INDEX receipts_by_operator ON return_receipts(operator_id,order_seq);
CREATE TABLE assignment_changes (
    order_seq INTEGER NOT NULL REFERENCES orders(seq) ON DELETE CASCADE,
    version INTEGER NOT NULL CHECK(version>=2),
    actor_id TEXT NOT NULL REFERENCES accounts(id),
    old_id TEXT NOT NULL REFERENCES accounts(id),
    old_name TEXT NOT NULL,
    new_id TEXT NOT NULL REFERENCES accounts(id) CHECK(new_id<>old_id),
    new_name TEXT NOT NULL,
    PRIMARY KEY(order_seq,version)
);
CREATE TABLE notifications (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    order_seq INTEGER NOT NULL REFERENCES orders(seq) ON DELETE CASCADE,
    recipient_id TEXT NOT NULL REFERENCES accounts(id),
    kind TEXT NOT NULL CHECK(kind IN ('approval','self','admin','device')),
    view TEXT CHECK(view IS NULL OR view IN ('mine','approval','device','proxy')),
    text TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0 CHECK(is_read IN (0,1))
);
CREATE INDEX notifications_inbox ON notifications(recipient_id,seq);
CREATE INDEX notifications_order ON notifications(order_seq);
CREATE TRIGGER accounts_no_delete BEFORE DELETE ON accounts BEGIN SELECT RAISE(ABORT,'accounts must be deactivated'); END;
CREATE TRIGGER accounts_last_admin BEFORE UPDATE OF active,admin ON accounts
WHEN OLD.active=1 AND OLD.admin=1 AND (NEW.active=0 OR NEW.admin=0)
 AND NOT EXISTS(SELECT 1 FROM accounts WHERE id<>OLD.id AND active=1 AND admin=1 AND length(password_hash)>0)
BEGIN SELECT RAISE(ABORT,'last active administrator'); END;
CREATE TRIGGER accounts_stop_sessions AFTER UPDATE OF active ON accounts WHEN NEW.active=0 BEGIN DELETE FROM sessions WHERE account_id=NEW.id; END;
CREATE TRIGGER receipt_qualification BEFORE INSERT ON return_receipts
WHEN NOT EXISTS (SELECT 1 FROM orders o JOIN accounts a ON a.id=o.handler_id WHERE o.seq=NEW.order_seq AND o.status='manual' AND o.handler_id=NEW.operator_id AND a.active=1 AND a.device=1)
BEGIN SELECT RAISE(ABORT,'invalid return receipt'); END;
CREATE TRIGGER receipt_complete AFTER INSERT ON return_receipts BEGIN UPDATE orders SET status='returned',version=version+1 WHERE seq=NEW.order_seq; END;
CREATE TRIGGER orders_require_receipt BEFORE UPDATE OF status ON orders WHEN NEW.status='returned' AND NOT EXISTS(SELECT 1 FROM return_receipts WHERE order_seq=NEW.seq) BEGIN SELECT RAISE(ABORT,'return receipt required'); END;
PRAGMA user_version=1;
"""


def connect(db_path):
    """Open an existing SQLite database file with foreign keys and WAL lock timeout."""
    uri = Path(db_path).resolve().as_uri() + "?mode=rw"
    connection = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=10000")
    return connection


def verify_schema(connection, required_version=SCHEMA_VERSION):
    """Check schema version and required structural objects without brittle SQL string comparison."""
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version != required_version:
        raise RuntimeError(
            f"Schema version {version}; required {required_version}. Run migration or restore a compatible backup."
        )
    if required_version not in REQUIRED_TABLES:
        raise ValueError(f"Unsupported schema version: {required_version}")
    rows = connection.execute(
        "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
    ).fetchall()
    tables = {r[1] for r in rows if r[0] == "table"}
    triggers = {r[1] for r in rows if r[0] == "trigger"}
    missing = sorted((REQUIRED_TABLES[required_version] - tables) | (REQUIRED_TRIGGERS - triggers))
    if missing:
        raise RuntimeError("Missing or incompatible database objects: " + ", ".join(missing))
    if required_version >= 3:
        acct_cols = {r[1] for r in connection.execute("PRAGMA table_info(accounts)")}
        door_cols = {r[1] for r in connection.execute("PRAGMA table_info(order_doors)")}
        if not {"floor", "door", "cabinet_code"} <= acct_cols or "floor" not in door_cols:
            raise RuntimeError("Missing v3 cabinet binding or cross-floor columns")
    if required_version >= 4:
        indexes = {r[1] for r in rows if r[0] == "index"}
        if "accounts_unique_active_cabinet" not in indexes:
            raise RuntimeError("Missing v4 unique active cabinet index")


def schema_sql(version=SCHEMA_VERSION):
    if version == 1:
        return LEGACY_V1_SCHEMA
    if version == 2:
        return (
            LEGACY_V1_SCHEMA.replace("PRAGMA user_version=1;", "")
            + "\nCREATE TABLE order_doors ("
            "order_seq INTEGER NOT NULL REFERENCES orders(seq) ON DELETE CASCADE,"
            "position INTEGER NOT NULL CHECK(position >= 0),"
            "door TEXT NOT NULL CHECK(length(trim(door)) BETWEEN 1 AND 64),"
            "PRIMARY KEY(order_seq,position),UNIQUE(order_seq,door));\n"
            "CREATE INDEX order_doors_by_door ON order_doors(door,order_seq);\n"
            "CREATE TRIGGER order_first_door AFTER INSERT ON orders BEGIN "
            "INSERT INTO order_doors(order_seq,position,door) VALUES (NEW.seq,0,NEW.door); END;\n"
            "PRAGMA user_version=2;\n"
            + PUSH_SCHEMA_FILE.read_text(encoding="utf-8")
        )
    if version == 3:
        raw_v3 = (
            SCHEMA_FILE.read_text(encoding="utf-8")
            .replace("CREATE UNIQUE INDEX accounts_unique_active_cabinet ON accounts(floor, door) WHERE active = 1 AND door <> '';\n", "")
            .replace(f"PRAGMA user_version={SCHEMA_VERSION};", "PRAGMA user_version=3;")
        )
        return raw_v3 + "\n" + PUSH_SCHEMA_FILE.read_text(encoding="utf-8")
    if version == SCHEMA_VERSION:
        return SCHEMA_FILE.read_text(encoding="utf-8") + "\n" + PUSH_SCHEMA_FILE.read_text(encoding="utf-8")
    raise ValueError("Unsupported schema version")


def execute_script_in_transaction(conn, script):
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            conn.execute(statement)
            statement = ""
    if statement.strip():
        raise RuntimeError("Incomplete SQL statement at end of schema")


def _normalize_accounts_for_v4(conn):
    conn.execute("UPDATE accounts SET floor='', door='' WHERE trim(door)=''")
    conn.execute("UPDATE accounts SET floor='7' WHERE trim(door)<>'' AND trim(floor)=''")
    seen = set()
    for row_id, fl, dr in conn.execute("SELECT id, trim(floor), trim(door) FROM accounts WHERE active=1 AND trim(door)<>'' ORDER BY id").fetchall():
        norm_dr = dr.zfill(3) if dr.isdigit() and len(dr) < 3 else dr
        key = (fl, norm_dr)
        if key in seen:
            conn.execute("UPDATE accounts SET floor='', door='' WHERE id=?", (row_id,))
        else:
            seen.add(key)
            if fl != row_id or norm_dr != dr:
                conn.execute("UPDATE accounts SET floor=?, door=? WHERE id=?", (fl, norm_dr, row_id))
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS accounts_unique_active_cabinet ON accounts(floor, door) WHERE active = 1 AND door <> ''"
    )


def _upgrade_in_tx(conn, version):
    if version == 1:
        execute_script_in_transaction(conn, PUSH_SCHEMA_FILE.read_text(encoding="utf-8"))
        for col in ("floor", "door", "cabinet_code"):
            conn.execute(f"ALTER TABLE accounts ADD COLUMN {col} TEXT NOT NULL DEFAULT '' CHECK(length({col}) <= 64)")
        conn.execute(
            """CREATE TABLE order_doors (
                order_seq INTEGER NOT NULL REFERENCES orders(seq) ON DELETE CASCADE,
                position INTEGER NOT NULL CHECK(position >= 0),
                floor TEXT NOT NULL DEFAULT '' CHECK(length(floor) <= 64),
                door TEXT NOT NULL CHECK(length(trim(door)) BETWEEN 1 AND 64),
                PRIMARY KEY(order_seq,position),
                UNIQUE(order_seq,floor,door)
            )"""
        )
        conn.execute("CREATE INDEX order_doors_by_door ON order_doors(door,order_seq)")
        conn.execute("CREATE INDEX order_doors_by_floor ON order_doors(floor,order_seq)")
        conn.execute("INSERT INTO order_doors(order_seq,position,floor,door) SELECT seq,0,floor,door FROM orders")
        _normalize_accounts_for_v4(conn)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    elif version == 2:
        acct_cols = {r[1] for r in conn.execute("PRAGMA table_info(accounts)")}
        for col in ("floor", "door", "cabinet_code"):
            if col not in acct_cols:
                conn.execute(f"ALTER TABLE accounts ADD COLUMN {col} TEXT NOT NULL DEFAULT '' CHECK(length({col}) <= 64)")
        conn.execute("DROP TRIGGER IF EXISTS order_first_door")
        conn.execute("DROP INDEX IF EXISTS order_doors_by_door")
        conn.execute("DROP INDEX IF EXISTS order_doors_by_floor")
        conn.execute("ALTER TABLE order_doors RENAME TO order_doors_v2_old")
        conn.execute(
            """CREATE TABLE order_doors (
                order_seq INTEGER NOT NULL REFERENCES orders(seq) ON DELETE CASCADE,
                position INTEGER NOT NULL CHECK(position >= 0),
                floor TEXT NOT NULL DEFAULT '' CHECK(length(floor) <= 64),
                door TEXT NOT NULL CHECK(length(trim(door)) BETWEEN 1 AND 64),
                PRIMARY KEY(order_seq,position),
                UNIQUE(order_seq,floor,door)
            )"""
        )
        conn.execute(
            """INSERT INTO order_doors(order_seq,position,floor,door)
               SELECT d.order_seq, d.position, COALESCE(o.floor, ''), d.door
               FROM order_doors_v2_old d JOIN orders o ON o.seq = d.order_seq"""
        )
        conn.execute("DROP TABLE order_doors_v2_old")
        conn.execute("CREATE INDEX order_doors_by_door ON order_doors(door,order_seq)")
        conn.execute("CREATE INDEX order_doors_by_floor ON order_doors(floor,order_seq)")
        _normalize_accounts_for_v4(conn)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    elif version == 3:
        _normalize_accounts_for_v4(conn)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    else:
        raise RuntimeError(f"Unsupported legacy schema version {version}")


def initialize(db_path, *, auto_migrate=True):
    path = Path(db_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    needs_migration = False
    with closing(connect(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            has_objects = bool(conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone())
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if not has_objects and version == 0:
                execute_script_in_transaction(conn, schema_sql())
                verify_schema(conn)
            elif version in (1, 2, 3) and auto_migrate:
                needs_migration = True
            else:
                verify_schema(conn)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        if not needs_migration:
            conn.execute("PRAGMA journal_mode=WAL")
    if needs_migration:
        migrate(path)
        with closing(connect(path)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")


def backup(db_path, destination, required_version=SCHEMA_VERSION):
    dest = Path(destination).resolve()
    fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        with closing(connect(db_path)) as db, closing(connect(dest)) as copy:
            verify_schema(db, required_version)
            db.backup(copy)
            verify_schema(copy, required_version)
            if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Backup verification failed")
            if copy.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Backup contains invalid foreign keys")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def migrate(db_path, destination=None):
    """Upgrade an existing v1 or v2 database to v3 after creating a point-in-time backup."""
    path = Path(db_path).resolve()
    with closing(connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            verify_schema(conn)
            return None
        if version not in (1, 2, 3):
            raise RuntimeError(f"Unsupported schema version {version}")
        verify_schema(conn, version)
        if destination is None:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            destination = path.with_name(f"{path.stem}.before-v{SCHEMA_VERSION}-{stamp}.sqlite3")
        backup(path, destination, required_version=version)
        _upgrade_in_tx(conn, version)
        verify_schema(conn)
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Foreign key check failed; migration rolled back")
        return Path(destination).resolve()
