CREATE TABLE accounts (
    id            TEXT PRIMARY KEY NOT NULL CHECK(length(id) BETWEEN 1 AND 64),
    name          TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 80),
    dept          TEXT NOT NULL CHECK(length(trim(dept)) BETWEEN 1 AND 80),
    floor         TEXT NOT NULL DEFAULT '' CHECK(length(floor) <= 64),
    door          TEXT NOT NULL DEFAULT '' CHECK(length(door) <= 64),
    cabinet_code  TEXT NOT NULL DEFAULT '' CHECK(length(cabinet_code) <= 64),
    active        INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    approve       INTEGER NOT NULL DEFAULT 0 CHECK(approve IN (0,1)),
    device        INTEGER NOT NULL DEFAULT 0 CHECK(device IN (0,1)),
    admin         INTEGER NOT NULL DEFAULT 0 CHECK(admin IN (0,1)),
    roster        INTEGER NOT NULL DEFAULT 0 CHECK(roster IN (0,1)),
    ledger        INTEGER NOT NULL DEFAULT 0 CHECK(ledger IN (0,1)),
    password_hash TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX accounts_unique_active_cabinet ON accounts(floor, door) WHERE active = 1 AND door <> '';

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

CREATE TABLE order_doors (
    order_seq INTEGER NOT NULL REFERENCES orders(seq) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK(position >= 0),
    floor TEXT NOT NULL DEFAULT '' CHECK(length(floor) <= 64),
    door TEXT NOT NULL CHECK(length(trim(door)) BETWEEN 1 AND 64),
    PRIMARY KEY(order_seq,position),
    UNIQUE(order_seq,floor,door)
);
CREATE INDEX order_doors_by_door ON order_doors(door,order_seq);
CREATE INDEX order_doors_by_floor ON order_doors(floor,order_seq);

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

CREATE TRIGGER accounts_no_delete BEFORE DELETE ON accounts
BEGIN
    SELECT RAISE(ABORT,'accounts must be deactivated');
END;

CREATE TRIGGER accounts_last_admin BEFORE UPDATE OF active,admin ON accounts
WHEN OLD.active=1 AND OLD.admin=1 AND (NEW.active=0 OR NEW.admin=0)
 AND NOT EXISTS(SELECT 1 FROM accounts
                WHERE id<>OLD.id AND active=1 AND admin=1 AND length(password_hash)>0)
BEGIN
    SELECT RAISE(ABORT,'last active administrator');
END;

CREATE TRIGGER accounts_stop_sessions AFTER UPDATE OF active ON accounts
WHEN NEW.active=0
BEGIN
    DELETE FROM sessions WHERE account_id=NEW.id;
END;

CREATE TRIGGER receipt_qualification BEFORE INSERT ON return_receipts
WHEN NOT EXISTS (
    SELECT 1 FROM orders o JOIN accounts a ON a.id=o.handler_id
    WHERE o.seq=NEW.order_seq AND o.status='manual' AND o.handler_id=NEW.operator_id
      AND a.active=1 AND a.device=1
)
BEGIN
    SELECT RAISE(ABORT,'invalid return receipt');
END;

CREATE TRIGGER receipt_complete AFTER INSERT ON return_receipts
BEGIN
    UPDATE orders SET status='returned',version=version+1 WHERE seq=NEW.order_seq;
END;

CREATE TRIGGER orders_require_receipt BEFORE UPDATE OF status ON orders
WHEN NEW.status='returned' AND NOT EXISTS(SELECT 1 FROM return_receipts WHERE order_seq=NEW.seq)
BEGIN
    SELECT RAISE(ABORT,'return receipt required');
END;

PRAGMA user_version=4;
