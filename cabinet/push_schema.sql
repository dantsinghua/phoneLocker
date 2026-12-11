CREATE TABLE push_vapid (
    id INTEGER PRIMARY KEY CHECK(id=1),
    private_der BLOB NOT NULL,
    public_b64 TEXT NOT NULL
);
CREATE TABLE push_subscriptions (
    session_hash TEXT PRIMARY KEY NOT NULL REFERENCES sessions(token_hash) ON DELETE CASCADE,
    endpoint TEXT UNIQUE
);
CREATE TABLE push_deliveries (
    session_hash TEXT NOT NULL REFERENCES push_subscriptions(session_hash) ON DELETE CASCADE,
    notification_id INTEGER NOT NULL REFERENCES notifications(seq) ON DELETE CASCADE,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(session_hash,notification_id)
);
CREATE INDEX push_due ON push_deliveries(next_attempt,attempts);
CREATE TRIGGER push_approval_created AFTER INSERT ON notifications
WHEN NEW.kind='approval'
BEGIN
    INSERT INTO push_deliveries(session_hash,notification_id)
      SELECT p.session_hash,NEW.seq FROM push_subscriptions p
      JOIN sessions s ON s.token_hash=p.session_hash
      WHERE s.account_id=NEW.recipient_id AND s.expires_at>CAST(strftime('%s','now') AS INTEGER);
END;
CREATE TRIGGER push_release_approval AFTER UPDATE OF status ON orders
WHEN NEW.status<>'pending' AND OLD.status='pending'
BEGIN
    DELETE FROM push_deliveries WHERE notification_id IN
      (SELECT seq FROM notifications WHERE order_seq=NEW.seq AND kind='approval');
END;
CREATE TRIGGER push_revoke_approver AFTER UPDATE OF approve ON accounts
WHEN OLD.approve=1 AND NEW.approve=0
BEGIN
    DELETE FROM push_subscriptions WHERE session_hash IN
      (SELECT token_hash FROM sessions WHERE account_id=NEW.id);
END;
CREATE TRIGGER push_clear_read AFTER UPDATE OF is_read ON notifications
WHEN OLD.is_read=0 AND NEW.is_read=1
BEGIN
    DELETE FROM push_deliveries WHERE notification_id=NEW.seq;
END;
