"""Device-scoped approval wakeups. Web Push services receive no business payload."""
from contextlib import closing
from http.client import HTTPException, HTTPSConnection
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit

from . import auth, database, vapid
from .errors import APIError

LOG = logging.getLogger("cabinet.push")
MAX_ATTEMPTS = 7
BACKOFF = (45, 120, 300, 900, 1800, 3600, 7200)
NOTICE = re.compile(r"N([1-9][0-9]{0,17})")
WNS = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+notify\.windows\.com")
CONTACT = "https://infra.greydan.xin/phonelocker/"


def validated_endpoint(value):
    if value is None:
        return None  # Explicitly enabled foreground delivery without a vendor subscription.
    if not isinstance(value,str) or len(value)>4096 or not value.isascii() or any(ord(c)<=32 or ord(c)==127 for c in value):
        raise APIError(400,"INVALID_PUSH_ENDPOINT","通知订阅地址无效。")
    try:
        u=urlsplit(value)
        valid=(u.scheme=="https" and u.netloc==u.hostname and not u.fragment and
               u.path.startswith("/") and len(u.path)+len(u.query)>1 and
               (u.hostname=="fcm.googleapis.com" or WNS.fullmatch(u.hostname or "")))
    except ValueError:
        valid=False
    if not valid:
        raise APIError(400,"INVALID_PUSH_ENDPOINT","当前后台通知支持 Edge 或 Chrome 的官方推送服务。")
    return value


def signing_key(conn):
    row=conn.execute("SELECT private_der,public_b64 FROM push_vapid WHERE id=1").fetchone()
    if row:
        return row[0],row[1]
    der,public=vapid.generate()
    conn.execute("INSERT INTO push_vapid(id,private_der,public_b64) VALUES(1,?,?)",(der,public))
    return der,public


def config(conn, session):
    row=conn.execute("SELECT endpoint FROM push_subscriptions WHERE session_hash=?",(session,)).fetchone()
    return {"enabled":row is not None,"background":bool(row and row[0]),"publicKey":signing_key(conn)[1]}


def subscribe(conn, session, endpoint, renew=False):
    endpoint=validated_endpoint(endpoint)
    # A browser may replace its own subscription on re-registration. A second
    # active session cannot take an endpoint away from its existing owner.
    conn.execute("DELETE FROM push_subscriptions WHERE session_hash IN (SELECT token_hash FROM sessions WHERE expires_at<=?)",
                 (int(time.time()),))
    if not isinstance(renew,bool):
        raise APIError(400,"INVALID_FIELD","renew 应为布尔值。","renew")
    if renew and not conn.execute("SELECT 1 FROM push_subscriptions WHERE session_hash=?",(session,)).fetchone():
        return {"enabled":False,"background":False}
    try:
        conn.execute("""INSERT INTO push_subscriptions(session_hash,endpoint) VALUES (?,?)
            ON CONFLICT(session_hash) DO UPDATE SET endpoint=excluded.endpoint""",(session,endpoint))
    except sqlite3.IntegrityError:
        raise APIError(409,"PUSH_IN_USE","此浏览器订阅仍属于其他登录会话，请重新登录后启用。") from None
    return {"enabled":True,"background":bool(endpoint)}


def pending(conn, session, actor):
    rows=conn.execute("""SELECT n.seq,o.seq FROM push_deliveries d JOIN notifications n ON n.seq=d.notification_id
        JOIN orders o ON o.seq=n.order_seq WHERE d.session_hash=? AND n.recipient_id=? AND n.is_read=0
        AND n.kind='approval' AND o.status='pending' AND o.approver_id=? ORDER BY n.seq LIMIT 50""",(session,actor,actor))
    return {"items":[{"id":f"N{n}","orderId":f"KG-{seq:04d}"} for n,seq in rows]}


def acknowledge(conn, session, ids):
    if not isinstance(ids,list) or not 1<=len(ids)<=50 or any(not isinstance(v,str) or not NOTICE.fullmatch(v) for v in ids):
        raise APIError(400,"INVALID_NOTICE_IDS","通知标识无效。")
    conn.executemany("DELETE FROM push_deliveries WHERE session_hash=? AND notification_id=?",
                     [(session,int(v[1:])) for v in ids])


def send_wakeup(endpoint,der,public):
    u=urlsplit(validated_endpoint(endpoint))
    # HTTPSConnection connects only to the validated, fixed vendor and never follows redirects.
    with closing(HTTPSConnection(u.hostname,timeout=8)) as wire:
        authorization=vapid.authorization(der,public,"https://"+u.hostname,CONTACT)
        wire.request("POST",u.path+("?"+u.query if u.query else ""),body=b"",
                     headers={"Authorization":authorization,"TTL":"300","Urgency":"normal","Content-Length":"0"})
        with wire.getresponse() as resp:
            return resp.status,resp.getheader("Retry-After","")


def withdraw_expired(conn, now):
    conn.execute("DELETE FROM push_subscriptions WHERE session_hash IN (SELECT token_hash FROM sessions WHERE expires_at<=?)",(now,))


def dispatch_one(db, transport=send_wakeup):
    """Lease due events in a short transaction. Network IO never holds a writer lock."""
    now=int(time.time())
    with closing(database.connect(db)) as conn:
        candidate=conn.execute("""SELECT d.session_hash FROM push_deliveries d JOIN push_subscriptions p USING(session_hash)
            JOIN sessions s ON s.token_hash=d.session_hash JOIN accounts a ON a.id=s.account_id
            WHERE p.endpoint IS NOT NULL AND s.expires_at>? AND a.active=1 AND a.approve=1
            AND d.next_attempt<=? AND d.attempts<? ORDER BY d.next_attempt,d.notification_id LIMIT 1""",
            (now,now,MAX_ATTEMPTS)).fetchone()
        if not candidate:
            return False
        session=candidate[0]
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            due=conn.execute("""SELECT d.notification_id,d.attempts,p.endpoint FROM push_deliveries d
                JOIN push_subscriptions p USING(session_hash) JOIN sessions s ON s.token_hash=d.session_hash
                JOIN accounts a ON s.account_id=a.id JOIN notifications n ON n.seq=d.notification_id
                JOIN orders o ON o.seq=n.order_seq
                WHERE d.session_hash=? AND p.endpoint IS NOT NULL AND s.expires_at>? AND a.active=1 AND a.approve=1
                AND n.is_read=0 AND o.status='pending' AND n.recipient_id=a.id AND o.approver_id=a.id
                AND d.next_attempt<=? AND d.attempts<? ORDER BY d.notification_id LIMIT 50""",
                (session,now,now,MAX_ATTEMPTS)).fetchall()
            if not due:
                return False
            endpoint=due[0][2]
            rows=[(now+BACKOFF[attempt],session,seq) for seq,attempt,_ in due]
            conn.executemany("""UPDATE push_deliveries SET attempts=attempts+1,next_attempt=?
                                WHERE session_hash=? AND notification_id=?""",rows)
            der,public=signing_key(conn)
    try:
        status,retry=transport(endpoint,der,public)
    except (OSError,HTTPException):
        LOG.warning("Push service unreachable; wakeup remains queued")
        return True
    if status not in (200,201,202,204):
        LOG.warning("Push service returned HTTP %d",status)
    with closing(database.connect(db)) as conn, conn:
        if status in (404,410):
            conn.execute("UPDATE push_subscriptions SET endpoint=NULL WHERE session_hash=? AND endpoint=?",(session,endpoint))
        elif status in (429,503) and retry.isdigit():
            until=now+min(86400,int(retry[:8]))
            conn.executemany("UPDATE push_deliveries SET next_attempt=max(next_attempt,?) WHERE session_hash=? AND notification_id=?",
                             [(until,session,seq) for seq,_,_ in due])
        elif 400<=status<500 and status!=429:
            conn.executemany("UPDATE push_deliveries SET attempts=? WHERE session_hash=? AND notification_id=?",
                             [(MAX_ATTEMPTS,session,seq) for seq,_,_ in due])
    # Success means vendor acceptance, not delivery to Windows. The browser ACK
    # removes the outbox row; bounded retries cover an offline/lost wakeup.
    return True


def start_worker(db):
    stop=threading.Event()
    def run():
        sweep=0
        while not stop.is_set():
            try:
                if time.monotonic()>=sweep:
                    with closing(database.connect(db)) as conn,conn:
                        withdraw_expired(conn,int(time.time()))
                    sweep=time.monotonic()+300
                if dispatch_one(db):
                    continue
            except Exception as err:
                # Endpoint URLs and signing material must never be included in logs.
                LOG.warning("Push worker error: %s",type(err).__name__)
            stop.wait(3)
    thread=threading.Thread(target=run,name="approval-push",daemon=True)
    thread.start()
    def close():
        stop.set()
        thread.join(timeout=10)
    return close
