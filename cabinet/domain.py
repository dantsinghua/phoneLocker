"""手机开柜审批业务服务。调用方提供 sqlite3.Row 连接及事务。"""

import re
import sqlite3
from datetime import date

from .errors import APIError


ROLES = ("approve", "device", "admin", "roster", "ledger")
FLAGS = ("active", *ROLES)
DB_PERSON_FIELDS = ("id", "name", "dept", "floor", "door", "cabinet_code", *FLAGS)
PERSON_COLUMNS = ", ".join(DB_PERSON_FIELDS)
GRANTED = ("auto", "manual", "returned")
STATUSES = ("pending", *GRANTED, "rejected")
STANDARD = {("09:30", "11:30"), ("13:30", "15:00"), ("09:30", "15:00")}
REASONS = {"同业来访", "客户接待", "会议使用", "外出办事", "其他"}
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}")
EMBEDDED_FLOOR_DOOR = re.compile(r"^([1-9][0-9]?)\s*(?:[-—]|楼|层)\s*(.+)$")
MULTI_DOOR_SPLIT = re.compile(r"[,，、;；]+")


def bad(field, message):
    raise APIError(400, "INVALID_FIELD", message, field)


def denied():
    raise APIError(403, "FORBIDDEN", "当前账号没有这项操作权限。")


def missing():
    raise APIError(404, "NOT_FOUND", "记录不存在或当前不可见。")


def fields(body, allowed=None, required=()):
    if not isinstance(body, dict):
        bad("body", "请使用 JSON 对象。")
    for field in required:
        if field not in body:
            bad(field, "缺少必填字段。")


def string(value, field, limit, optional=False):
    if value is None and optional:
        return ""
    if not isinstance(value, str):
        bad(field, "此字段必须为文本。")
    value = value.strip()
    if len(value) > limit or (not optional and not value):
        bad(field, f"请填写长度合适的文本，最多 {limit} 个字符。")
    if any(
        (ord(c) < 32 and c not in "\r\n\t")
        or 0xD800 <= ord(c) <= 0xDFFF
        or ord(c) in (0xFFFE, 0xFFFF)
        for c in value
    ):
        bad(field, "此字段包含无效字符。")
    return value


def normalize_floor(value, field="floor", optional=False):
    val = string(value, field, 64, optional=optional)
    if len(val) > 1 and val[-1] in ("楼", "层") and val[:-1].strip():
        val = val[:-1].strip()
    return val


def normalize_single_floor(value, field="floor", optional=False):
    val = normalize_floor(value, field, optional=optional)
    if val and any(ch in val for ch in "-,，、;；/ "):
        bad(field, "单个设备柜门须指定单一楼层（如 7 或 8）。")
    return val


def normalize_door_code(value, field="door"):
    dr = string(value, field, 64)
    if len(dr) > 1 and dr[-1] in ("号", "柜") and dr[:-1].strip():
        dr = dr[:-1].strip()
    if not dr:
        bad(field, "请填写有效柜门号码。")
    if dr.isdigit():
        if int(dr) == 0:
            bad(field, "柜门号码不能为 0。")
        if len(dr) < 3:
            dr = dr.zfill(3)
    return dr


def format_cabinet_door(floor, door):
    fl = (floor or "").strip()
    dr = (door or "").strip()
    if not dr:
        return ""
    if dr.isdigit() and len(dr) < 3:
        dr = dr.zfill(3)
    if not fl:
        return dr
    if dr.startswith(f"{fl}-"):
        return dr
    return f"{fl}-{dr}"


def parse_floor_door_token(token, default_floor="", field="doors"):
    raw = string(token, field, 64)
    m = EMBEDDED_FLOOR_DOOR.match(raw)
    if m:
        fl = normalize_single_floor(m.group(1), "floor")
        dr = normalize_door_code(m.group(2), field)
        return fl, dr
    if not default_floor:
        bad("floor", "请填写保管柜楼层，或按 7-001 格式输入带楼层的柜门号码。")
    fl = normalize_single_floor(default_floor, "floor")
    dr = normalize_door_code(raw, field)
    return fl, dr


def normalize_person_cabinet(raw_floor, raw_door):
    dr_text = string(raw_door, "door", 64, optional=True)
    fl_text = normalize_floor(raw_floor, "floor", optional=True)
    if not dr_text:
        return "", ""
    if MULTI_DOOR_SPLIT.search(dr_text):
        bad("door", "每位人员只能绑定一个设备柜门号。")
    m = EMBEDDED_FLOOR_DOOR.match(dr_text)
    if m:
        emb_fl = normalize_single_floor(m.group(1), "floor")
        if fl_text and normalize_single_floor(fl_text, "floor") != emb_fl:
            bad("door", f"柜门号 {dr_text} 中的楼层（{emb_fl}）与所填楼层（{fl_text}）不一致。")
        return emb_fl, normalize_door_code(m.group(2), "door")
    fl = normalize_single_floor(fl_text, "floor", optional=True)
    if not fl:
        bad("floor", "绑定设备柜门时须填写所属楼层（如 7），或按 7-001 格式填写。")
    return fl, normalize_door_code(dr_text, "door")


def account_id(value, field="id"):
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        bad(field, "账号须为 1–64 个英文、数字或 . _ @ -，且以英文或数字开头。")
    return value


def business_date(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        bad(field, "业务日期应为 YYYY-MM-DD。")
    try:
        date.fromisoformat(value)
    except ValueError:
        bad(field, "业务日期无效。")
    return value


def clock(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        bad(field, "时分应为 HH:MM。")
    if not "09:30" <= value <= "15:00":
        bad(field, "取、还设备时分均须在 09:30–15:00 之间。")
    return value


def _public(row):
    fl = row["floor"] or ""
    dr = row["door"] or ""
    return {
        "id": row["id"],
        "name": row["name"],
        "dept": row["dept"],
        "floor": fl,
        "door": dr,
        "cabinetDoor": format_cabinet_door(fl, dr),
        "cabinetCode": row["cabinet_code"] or "",
        **{k: bool(row[k]) for k in FLAGS},
    }


def _person(conn, id_):
    return conn.execute(f"SELECT {PERSON_COLUMNS} FROM accounts WHERE id=?", (id_,)).fetchone()


def _actor(conn, id_):
    actor = _person(conn, id_)
    if not actor or not actor["active"]:
        raise APIError(401, "UNAUTHENTICATED", "登录账号无效或已停用。")
    return actor


def require_admin(conn, actor_id):
    if not _actor(conn, actor_id)["admin"]:
        denied()


def require_ledger_access(conn, actor_id):
    actor = _actor(conn, actor_id)
    if not (actor["admin"] or actor["ledger"]):
        denied()
    return actor


def require_cabinet_access(conn, actor_id):
    actor = _actor(conn, actor_id)
    if not (actor["admin"] or actor["device"] or actor["roster"]):
        denied()
    return actor


def people(conn, actor_id):
    _actor(conn, actor_id)
    return [_public(r) for r in conn.execute(f"SELECT {PERSON_COLUMNS} FROM accounts ORDER BY id")]


def _cabinet_sort_key(item):
    has_cab = 0 if item["cabinetDoor"] else 1
    fl = item["floor"]
    dr = item["door"]
    fl_num = (0, int(fl)) if fl.isdigit() else (1, fl)
    dr_num = (0, int(dr)) if dr.isdigit() else (1, dr)
    act_rank = 0 if item["active"] else 1
    return (act_rank, has_cab, fl_num, dr_num, item["id"])


def list_cabinets(conn, actor_id):
    require_cabinet_access(conn, actor_id)
    rows = [_public(r) for r in conn.execute(f"SELECT {PERSON_COLUMNS} FROM accounts")]
    rows.sort(key=_cabinet_sort_key)
    active_rows = [r for r in rows if r["active"]]
    mapped = [r for r in active_rows if r["cabinetDoor"]]
    floors = sorted(
        {r["floor"] for r in mapped if r["floor"]},
        key=lambda f: (0, int(f)) if f.isdigit() else (1, f),
    )
    return {
        "items": rows,
        "summary": {
            "totalActive": len(active_rows),
            "mappedCount": len(mapped),
            "unmappedCount": len(active_rows) - len(mapped),
            "floors": floors,
        },
    }


def save_cabinets(conn, actor_id, body):
    require_cabinet_access(conn, actor_id)
    fields(body, required=("mappings",))
    raw_mappings = body["mappings"]
    if not isinstance(raw_mappings, list) or not 1 <= len(raw_mappings) <= 500:
        bad("mappings", "请提供 1–500 条人员柜门映射记录。")

    existing = {r["id"]: dict(_public(r)) for r in conn.execute(f"SELECT {PERSON_COLUMNS} FROM accounts")}
    touched = {}
    for entry in raw_mappings:
        if not isinstance(entry, dict):
            bad("mappings", "映射项须为对象。")
        raw_uid = entry.get("id") if "id" in entry else entry.get("accountId")
        uid = account_id(raw_uid, "id")
        if uid in touched:
            bad("mappings", f"同一批保存请求中账号 {uid} 重复出现。")
        if uid not in existing:
            missing()
        cur = existing[uid]
        if "cabinetDoor" in entry and entry["cabinetDoor"] is not None:
            fl, dr = normalize_person_cabinet("", entry["cabinetDoor"])
        else:
            raw_fl = entry["floor"] if "floor" in entry else cur["floor"]
            raw_dr = entry["door"] if "door" in entry else cur["door"]
            fl, dr = normalize_person_cabinet(raw_fl, raw_dr)
        if not cur["active"] and dr:
            bad("door", f"人员 {cur['name']} 已停用，不能绑定在用设备柜门。")
        if "cabinetCode" in entry or "cabinet_code" in entry:
            raw_code = entry["cabinetCode"] if "cabinetCode" in entry else entry["cabinet_code"]
            code = string(raw_code, "cabinetCode", 64, optional=True)
        else:
            code = cur["cabinetCode"]
        touched[uid] = (fl, dr, code)

    # Check global 1-to-1 uniqueness across all active accounts after applying `touched`
    final_by_cabinet = {}
    for uid, cur in existing.items():
        if not cur["active"]:
            continue
        fl, dr, _ = touched.get(uid, (cur["floor"], cur["door"], cur["cabinetCode"]))
        if dr:
            final_by_cabinet.setdefault((fl, dr), []).append(cur["name"] + f"（{uid}）")
    for (fl, dr), owners in final_by_cabinet.items():
        if len(owners) > 1:
            raise APIError(
                409,
                "CABINET_OCCUPIED",
                f"设备柜门 {fl}-{dr} 不能同时绑定多人：{'、'.join(owners)}。一个设备柜号只能对应一人。",
                "door",
            )

    # Two-phase update inside transaction so atomic swaps (A <-> B) never trip the unique index mid-update
    marks = ",".join("?" for _ in touched)
    conn.execute(f"UPDATE accounts SET floor='', door='' WHERE id IN ({marks})", tuple(touched))
    conn.executemany(
        "UPDATE accounts SET floor=?, door=?, cabinet_code=? WHERE id=?",
        [(fl, dr, code, uid) for uid, (fl, dr, code) in touched.items()],
    )
    return list_cabinets(conn, actor_id)


def save_person(conn, actor_id, target_id_or_None, body):
    actor = _actor(conn, actor_id)
    if not (actor["admin"] or actor["roster"]):
        denied()
    new = target_id_or_None is None
    fields(body, required=("id", "name", "dept") if new else ())
    if not body:
        bad("body", "请提供要更新的字段。")
    id_ = account_id(body["id"] if new else target_id_or_None)
    old = _person(conn, id_)
    if new and old:
        raise APIError(409, "ACCOUNT_EXISTS", "账号标识已存在。", "id")
    if not new and not old:
        missing()

    old_public = _public(old) if old else None
    target = (
        dict(old_public)
        if old_public
        else {
            "id": id_,
            "name": "",
            "dept": "",
            "floor": "",
            "door": "",
            "cabinetDoor": "",
            "cabinetCode": "",
            **{k: k == "active" for k in FLAGS},
        }
    )

    for k in FLAGS:
        if k in body:
            if type(body[k]) is not bool:
                bad(k, "资格及状态须为布尔值。")
            target[k] = body[k]

    for k in ("name", "dept"):
        if k in body:
            target[k] = string(body[k], k, 80)

    if "cabinetDoor" in body and body["cabinetDoor"] is not None:
        target["floor"], target["door"] = normalize_person_cabinet("", body["cabinetDoor"])
    elif "floor" in body or "door" in body:
        explicit_fl = normalize_floor(body["floor"], "floor", optional=True) if "floor" in body else ""
        explicit_dr = string(body["door"], "door", 64, optional=True) if "door" in body else target["door"]
        if "floor" in body and explicit_fl and not explicit_dr:
            bad("door", f"已选择 {explicit_fl} 楼，请同时填写默认柜门号码（如 001）；若不绑定柜门请将楼层留空。")
        raw_fl = body["floor"] if "floor" in body else target["floor"]
        raw_dr = body["door"] if "door" in body else target["door"]
        target["floor"], target["door"] = normalize_person_cabinet(raw_fl, raw_dr)

    if "cabinetCode" in body or "cabinet_code" in body:
        raw_code = body["cabinetCode"] if "cabinetCode" in body else body["cabinet_code"]
        target["cabinetCode"] = string(raw_code, "cabinetCode", 64, optional=True)

    # Non-admin (roster) permission boundary:
    # 1. Cannot grant or revoke role flags.
    # 2. Can create/edit ordinary applicants freely, AND maintain cabinet bindings for all personnel.
    if not actor["admin"]:
        if new and any(target[k] for k in ROLES):
            denied()
        if old_public:
            if any(target[k] != old_public[k] for k in ROLES):
                denied()
            if any(old_public[k] for k in ROLES):
                if (
                    target["name"] != old_public["name"]
                    or target["dept"] != old_public["dept"]
                    or target["active"] != old_public["active"]
                ):
                    denied()

    touching_cabinet = any(k in body for k in ("floor", "door", "cabinetDoor"))
    if target["door"] and (target["active"] or touching_cabinet):
        conflict = conn.execute(
            "SELECT id, name FROM accounts WHERE active=1 AND floor=? AND door=? AND id<>?",
            (target["floor"], target["door"], id_),
        ).fetchone()
        if conflict:
            raise APIError(
                409,
                "CABINET_OCCUPIED",
                f"设备柜门 {target['floor']}-{target['door']} 已绑定给 {conflict['name']}（{conflict['id']}），一个设备柜号只能对应一人。",
                "door",
            )

    db_values = (
        target["name"],
        target["dept"],
        target["floor"],
        target["door"],
        target["cabinetCode"],
        *(int(target[k]) for k in FLAGS),
    )
    try:
        if new:
            conn.execute(
                f"INSERT INTO accounts ({PERSON_COLUMNS}) VALUES ({','.join('?' for _ in DB_PERSON_FIELDS)})",
                (id_, *db_values),
            )
        else:
            set_clause = ", ".join(f"{k}=?" for k in DB_PERSON_FIELDS[1:])
            conn.execute(f"UPDATE accounts SET {set_clause} WHERE id=?", (*db_values, id_))
    except sqlite3.IntegrityError as exc:
        if "last active administrator" in str(exc):
            raise APIError(409, "LAST_ADMIN", "至少保留一名有效后台管理员。") from exc
        if "accounts_unique_active_cabinet" in str(exc) or "accounts.floor, accounts.door" in str(exc):
            raise APIError(409, "CABINET_OCCUPIED", f"设备柜门 {target['floor']}-{target['door']} 已被占用，一个设备柜号只能对应一人。", "door") from exc
        raise
    return _public(_person(conn, id_))


def _order_seq(id_):
    if not isinstance(id_, str) or not re.fullmatch(r"KG-[0-9]{4,18}", id_):
        missing()
    seq = int(id_[3:])
    if seq == 0 or f"KG-{seq:04d}" != id_:
        missing()
    return seq


def _scope(actor, view):
    uid = actor["id"]
    if view == "mine":
        return (
            "(o.initiator_id=? OR EXISTS (SELECT 1 FROM order_users mu WHERE mu.order_seq=o.seq AND mu.account_id=?))",
            [uid, uid],
        )
    if view == "approval" and actor["approve"]:
        return "o.approver_id=?", [uid]
    if view == "device" and actor["device"]:
        return "((o.status='manual' AND o.handler_id=?) OR (o.status='returned' AND ret.operator_id=?))", [uid, uid]
    if view == "ledger" and (actor["ledger"] or actor["admin"]):
        return "o.status IN ('auto','manual','returned')", []
    if view == "proxy" and actor["admin"]:
        return "o.is_proxy=1", []
    if view not in ("mine", "approval", "device", "ledger", "proxy"):
        bad("view", "工作区无效。")
    denied()


def _shape(row, member_ids, member_names):
    return {
        "id": f"KG-{row['seq']:04d}",
        "by": row["initiator_id"],
        "byName": row["by_name"],
        "users": member_ids,
        "applicantNames": member_names,
        "approver": row["approver_id"],
        "approverName": row["approver_name"],
        "handler": row["handler_id"],
        "handlerName": row["handler_name"],
        "start": row["start_date"],
        "end": row["end_date"],
        "take": row["take_time"],
        "back": row["back_time"],
        "floor": row["floor"],
        "floors": [row["floor"]] if row["floor"] else [],
        "door": row["door"],
        "doors": [],
        "doorItems": [],
        "doorCountMismatch": False,
        "reason": row["reason"],
        "note": row["note"],
        "isProxy": bool(row["is_proxy"]),
        "status": row["status"],
        "reject": row["reject_note"],
        "version": row["version"],
        "closedBy": row["operator_id"] or "",
        "closedByName": row["operator_name"] or "",
        "summaryOnly": False,
    }


_JOIN = """ FROM orders o LEFT JOIN return_receipts ret ON ret.order_seq=o.seq """


def _sort(view):
    return "o.start_date,o.take_time,o.back_time,o.seq" if view == "ledger" else "o.seq DESC"


def _expand_display_door_items(raw_floor, raw_door):
    parts = [p.strip() for p in MULTI_DOOR_SPLIT.split(raw_door) if p.strip()] or [raw_door]
    expanded = []
    for part in parts:
        m = EMBEDDED_FLOOR_DOOR.match(part)
        if m:
            fl = m.group(1).strip()
            dr = m.group(2).strip()
        else:
            fl = (raw_floor or "").strip()
            dr = part
        if dr.isdigit() and int(dr) > 0 and len(dr) < 3:
            dr = dr.zfill(3)
        expanded.append({"floor": fl, "door": dr, "code": format_cabinet_door(fl, dr)})
    return expanded


def _read_rows(conn, clause, args, view):
    sql = (
        """SELECT o.*,ret.operator_id,ret.operator_name,member.account_id,member.name_snapshot"""
        + _JOIN
        + " JOIN order_users member ON member.order_seq=o.seq WHERE "
        + clause
    )
    cursor = conn.execute(sql + " ORDER BY " + _sort(view) + ",member.position", args)
    result = []
    by_seq = {}
    for row in cursor:
        if not result or result[-1]["id"] != f"KG-{row['seq']:04d}":
            order = _shape(row, [], [])
            result.append(order)
            by_seq[row["seq"]] = order
        result[-1]["users"].append(row["account_id"])
        result[-1]["applicantNames"].append(row["name_snapshot"])

    sequences = list(by_seq)
    for start in range(0, len(sequences), 400):
        group = sequences[start : start + 400]
        marks = ",".join("?" for _ in group)
        for seq, floor, door in conn.execute(
            f"SELECT order_seq, floor, door FROM order_doors WHERE order_seq IN ({marks}) ORDER BY order_seq, position",
            group,
        ):
            order = by_seq[seq]
            eff_floor = floor or order["floor"]
            order["doorItems"].extend(_expand_display_door_items(eff_floor, door))

    for order in by_seq.values():
        items = order["doorItems"]
        if not items:
            items = _expand_display_door_items(order["floor"], order["door"])
            order["doorItems"] = items
        unique_floors = list(dict.fromkeys(it["floor"] for it in items if it["floor"]))
        if unique_floors:
            order["floors"] = unique_floors
            order["floor"] = "-".join(unique_floors)
        order["doors"] = [it["code"] for it in items]
        order["door"] = "、".join(order["doors"])
        order["doorCountMismatch"] = len(order["users"]) != len(items)
    return result


def _has_word(needle, *values):
    return any(needle in value.casefold() for value in values if value)


def _filtered(conn, actor_id, view, filters):
    actor = _actor(conn, actor_id)
    condition, args = _scope(actor, view)
    clauses = [condition]
    raw_filters = {} if filters is None else filters
    if not isinstance(raw_filters, dict):
        bad("filters", "筛选条件须为对象。")
    clean = {}
    for k in ("q", "person", "floor", "door", "from", "to", "status"):
        val = raw_filters.get(k)
        if isinstance(val, str) and val.strip():
            clean[k] = val.strip()
        elif val is not None and not isinstance(val, str):
            bad(k, "筛选值须为文本。")

    if "q" in clean:
        q = string(clean["q"], "q", 128).casefold()
        conn.create_function("cabinet_has_word", -1, _has_word, deterministic=True)
        clauses.append(
            "(cabinet_has_word(?,printf('KG-%04d',o.seq),o.by_name,o.reason,o.note,o.door,o.floor,o.floor||'-'||o.door,o.approver_name,o.handler_name) "
            "OR EXISTS (SELECT 1 FROM order_users uq WHERE uq.order_seq=o.seq AND cabinet_has_word(?,uq.name_snapshot)) "
            "OR EXISTS (SELECT 1 FROM order_doors dq WHERE dq.order_seq=o.seq AND cabinet_has_word(?,dq.door,dq.floor,dq.floor||'-'||dq.door,dq.floor||'楼'||dq.door)))"
        )
        args.extend([q, q, q])
    if "status" in clean:
        status = clean["status"]
        if status == "done":
            clauses.append("o.status IN ('auto','returned')")
        elif status in STATUSES:
            clauses.append("o.status=?")
            args.append(status)
        else:
            bad("status", "办理状态无效。")
    if "person" in clean:
        clauses.append("EXISTS (SELECT 1 FROM order_users u WHERE u.order_seq=o.seq AND u.account_id=?)")
        args.append(account_id(clean["person"], "person"))
    if "floor" in clean:
        fl = normalize_floor(clean["floor"], "floor")
        clauses.append("(o.floor=? OR EXISTS (SELECT 1 FROM order_doors dq WHERE dq.order_seq=o.seq AND dq.floor=?))")
        args.extend([fl, fl])
    if "door" in clean:
        dr = string(clean["door"], "door", 64)
        clauses.append(
            "EXISTS (SELECT 1 FROM order_doors dq WHERE dq.order_seq=o.seq AND (dq.door=? OR (dq.floor||'-'||dq.door)=? OR (dq.floor||'楼'||dq.door)=?))"
        )
        args.extend([dr, dr, dr])
    if "from" in clean:
        d_from = business_date(clean["from"], "from")
        clauses.append("o.end_date>=?")
        args.append(d_from)
    if "to" in clean:
        d_to = business_date(clean["to"], "to")
        clauses.append("o.start_date<=?")
        args.append(d_to)
    if clean.get("from") and clean.get("to") and clean["from"] > clean["to"]:
        bad("to", "查询结束日不能早于起始日。")
    return " AND ".join(clauses), args


def orders(conn, actor_id, view, filters=None):
    condition, args = _filtered(conn, actor_id, view, filters)
    return _read_rows(conn, condition, args, view)


def paper_selection(conn, actor_id, view, filters):
    if view != "ledger":
        denied()
    condition, args = _filtered(conn, actor_id, view, filters)
    ordered = conn.execute("SELECT o.seq,o.status" + _JOIN + " WHERE " + condition + " ORDER BY " + _sort(view), args)
    ids, pending_return = [], 0
    for seq, status in ordered:
        if status in GRANTED:
            ids.append(f"KG-{seq:04d}")
            if status == "manual":
                pending_return += 1
    return {
        "matched": len(ids),
        "printable": len(ids),
        "pendingReturn": pending_return,
        "ids": ids,
    }


def list_page(conn, actor_id, view, filters, page, size):
    """Apply authorization and all filters before counting and selecting the page."""
    if type(page) is not int or not 1 <= page <= 2**31 - 1:
        bad("page", "页码无效。")
    if type(size) is not int or not 1 <= size <= 200:
        bad("size", "每页条数须在 1 至 200 之间。")
    condition, args = _filtered(conn, actor_id, view, filters)
    base = _JOIN + " WHERE " + condition
    total = conn.execute("SELECT count(*)" + base, args).fetchone()[0]
    offset = (page - 1) * size
    if offset >= total:
        return [], total
    ids = "SELECT o.seq" + base + " ORDER BY " + _sort(view) + " LIMIT ? OFFSET ?"
    rows = _read_rows(conn, "o.seq IN (" + ids + ")", [*args, size, offset], view)
    return rows, total


def detail(conn, actor_id, view, id):
    actor = _actor(conn, actor_id)
    condition, args = _scope(actor, view)
    result = _read_rows(conn, condition + " AND o.seq=?", [*args, _order_seq(id)], view)
    if not result:
        missing()
    return result[0]


def mine_receipt(conn, actor_id, order_id):
    """Resolve one write receipt for the current actor under mine scope."""
    actor = _actor(conn, actor_id)
    condition, args = _scope(actor, "mine")
    rows = _read_rows(conn, condition + " AND o.seq=?", [*args, _order_seq(order_id)], "mine")
    return rows[0] if rows else None


def _result(conn, seq):
    return _read_rows(conn, "o.seq=?", [seq], None)[0]


def _notify(conn, recipient, seq, kind, view, text):
    conn.execute(
        """INSERT INTO notifications(recipient_id,order_seq,kind,view,text)
           SELECT id,?,?,?,? FROM accounts WHERE id=? AND active=1""",
        (seq, kind, view, text, recipient),
    )


def _validate_same_period(body, start, end, take, back):
    """Ensure multi-applicant orders strictly share one common date range and time slot."""
    for extra_key in ("periods", "schedules", "userPeriods", "userTimes"):
        if extra_key in body and body[extra_key] is not None:
            raw_p = body[extra_key]
            if not isinstance(raw_p, list) or len(raw_p) != 1 or not isinstance(raw_p[0], dict):
                bad("take", "多个申请人必须共用同一开柜日期与取还时段，不同时段请拆分为多笔申请。")
            item = raw_p[0]
            for f_name, expected_val in (("start", start), ("end", end), ("take", take), ("back", back)):
                if f_name in item and item[f_name] is not None and item[f_name] != expected_val:
                    bad(f_name, "同一申请单内的多名申请人必须共用同一开柜时段，不同时段请分单提报。")
    if isinstance(body.get("doorItems"), list):
        for item in body["doorItems"]:
            if isinstance(item, dict):
                for f_name, expected_val in (("start", start), ("end", end), ("take", take), ("back", back)):
                    if f_name in item and item[f_name] is not None and item[f_name] != expected_val:
                        bad(f_name, "同一申请单内所有申请人与柜门必须为同一取还时段，不同时段请分单提报。")


def _parse_and_align_doors(conn, body, candidates, applicant_ids, start, end, take, back):
    default_floor = ""
    if body.get("floor") is not None and str(body.get("floor", "")).strip() != "":
        raw_fl = normalize_floor(body["floor"], "floor")
        # If floor summary like "7-8" was echoed back alongside explicit doorItems/prefixed doors, keep empty default
        if "-" not in raw_fl and not MULTI_DOOR_SPLIT.search(raw_fl):
            default_floor = normalize_single_floor(raw_fl, "floor")

    has_door_items = "doorItems" in body and body["doorItems"] is not None
    has_doors = "doors" in body and body["doors"] is not None
    has_door = "door" in body and body["door"] is not None
    if sum([has_door_items, has_doors, has_door]) > 1:
        bad("doors", "请仅使用一种柜门号码输入方式。")

    raw_pairs = []
    if has_door_items or has_doors:
        key = "doorItems" if has_door_items else "doors"
        raw_list = body[key]
        if not isinstance(raw_list, list) or not 1 <= len(raw_list) <= 100:
            bad("doors", "请填写 1–100 个柜门号码。")
        for item in raw_list:
            if isinstance(item, dict):
                item_floor_raw = item.get("floor")
                item_floor = (
                    normalize_single_floor(item_floor_raw, "floor")
                    if item_floor_raw is not None and str(item_floor_raw).strip() != ""
                    else default_floor
                )
                door_str = string(item.get("door"), "doors", 64)
                tokens = [t.strip() for t in MULTI_DOOR_SPLIT.split(door_str) if t.strip()]
                if not tokens:
                    bad("doors", "请填写有效柜门号码。")
                for tok in tokens:
                    raw_pairs.append(parse_floor_door_token(tok, item_floor, "doors"))
            else:
                door_str = string(item, "doors", 64)
                tokens = [t.strip() for t in MULTI_DOOR_SPLIT.split(door_str) if t.strip()]
                if not tokens:
                    bad("doors", "请填写有效柜门号码。")
                for tok in tokens:
                    raw_pairs.append(parse_floor_door_token(tok, default_floor, "doors"))
    elif has_door:
        door_str = string(body["door"], "door", 128)
        tokens = [t.strip() for t in MULTI_DOOR_SPLIT.split(door_str) if t.strip()]
        if not tokens:
            bad("door", "请填写有效柜门号码。")
        for tok in tokens:
            raw_pairs.append(parse_floor_door_token(tok, default_floor, "door"))
    else:
        for uid in applicant_ids:
            person = candidates[uid]
            p_dr = (person["door"] or "").strip()
            p_fl = (person["floor"] or "").strip() or default_floor
            if not p_dr:
                bad("doors", f"申请人 {person['name']} 尚未绑定设备柜门，请先维护柜门映射或填写对应柜门号码。")
            if not p_fl:
                bad("floor", "请填写保管柜楼层。")
            raw_pairs.append((normalize_single_floor(p_fl, "floor"), normalize_door_code(p_dr, "doors")))

    # Strict 1-to-1 validation: no duplicate (floor, door) in one order, and count must equal len(applicant_ids)
    seen = set()
    for fl, dr in raw_pairs:
        if (fl, dr) in seen:
            bad("doors", f"同一设备柜门 {fl}-{dr} 不能重复选择或对应多名申请人（一人一柜）。")
        seen.add((fl, dr))

    if len(raw_pairs) != len(applicant_ids):
        bad(
            "doors",
            f"一个设备柜号对应一人：已选 {len(applicant_ids)} 名申请人，须提供 {len(applicant_ids)} 个互不相同的设备柜门（当前为 {len(raw_pairs)} 个）。",
        )

    # Cross-check against active cabinet-person mapping table (`accounts`)
    mapped_rows = conn.execute("SELECT id, name, floor, door FROM accounts WHERE active=1 AND door<>''").fetchall()
    owner_by_cab = {(r["floor"], r["door"]): r for r in mapped_rows}
    cab_by_uid = {r["id"]: (r["floor"], r["door"]) for r in mapped_rows}

    for fl, dr in raw_pairs:
        owner = owner_by_cab.get((fl, dr))
        if owner and owner["id"] not in applicant_ids:
            bad("doors", f"设备柜门 {fl}-{dr} 已绑定给 {owner['name']}，其他申请人不能申请开启该柜门。")

    pair_set = set(raw_pairs)
    for uid in applicant_ids:
        if uid in cab_by_uid and cab_by_uid[uid] not in pair_set:
            m_fl, m_dr = cab_by_uid[uid]
            bad(
                "doors",
                f"申请人 {candidates[uid]['name']} 已绑定设备柜门 {m_fl}-{m_dr}，申请柜门须与其映射一致（如需变更请先由设备管理员调整映射）。",
            )

    # Align pairs 1-to-1 with `applicant_ids` order so position `i` in `order_doors` === position `i` in `order_users`
    unmapped_pool = [pair for pair in raw_pairs if pair not in owner_by_cab]
    pool_idx = 0
    aligned_pairs = []
    for uid in applicant_ids:
        if uid in cab_by_uid:
            aligned_pairs.append(cab_by_uid[uid])
        else:
            aligned_pairs.append(unmapped_pool[pool_idx])
            pool_idx += 1

    # Cross-check against active non-rejected overlapping orders so even unmapped cabinets never host 2 people in the same slot
    for uid, (fl, dr) in zip(applicant_ids, aligned_pairs):
        conflict = conn.execute(
            """SELECT ou.account_id, ou.name_snapshot, printf('KG-%04d', o.seq) AS oid
               FROM orders o
               JOIN order_doors od ON od.order_seq = o.seq
               JOIN order_users ou ON ou.order_seq = o.seq AND ou.position = od.position
               WHERE o.status <> 'rejected'
                 AND o.end_date >= ? AND o.start_date <= ?
                 AND o.back_time > ? AND o.take_time < ?
                 AND od.floor = ? AND od.door = ?
                 AND ou.account_id <> ?
               LIMIT 1""",
            (start, end, take, back, fl, dr, uid),
        ).fetchone()
        if conflict:
            raise APIError(
                409,
                "CABINET_OCCUPIED",
                f"设备柜门 {fl}-{dr} 在该时段已被 {conflict['name_snapshot']}（{conflict['oid']}）占用，同一设备柜门不能对应多人。",
                "doors",
            )

    return aligned_pairs


def create(conn, actor_id, body):
    actor = _actor(conn, actor_id)
    required = ("users", "approver", "handler", "start", "end", "take", "back", "reason")
    fields(body, required=required)

    users = body["users"]
    if not isinstance(users, list) or not 1 <= len(users) <= 100:
        bad("users", "请指定 1–100 名表内申请人。")
    for u_item in users:
        if isinstance(u_item, dict):
            bad("users", "多个申请人必须共用同一开柜时段，不支持为单个申请人单独指定时段。")
    ids = [account_id(v, "users") for v in users]
    if len(set(ids)) != len(ids):
        bad("users", "同一申请中的人员不能重复。")

    start = business_date(body["start"], "start")
    end = business_date(body["end"], "end")
    if end < start:
        bad("end", "开柜结束日不能早于开始日。")
    take = clock(body["take"], "take")
    back = clock(body["back"], "back")
    if back <= take:
        bad("back", "还设备时分必须晚于取设备时分。")
    _validate_same_period(body, start, end, take, back)

    approver_id = account_id(body["approver"], "approver")
    handler_id = account_id(body["handler"], "handler")
    member_ids = set([*ids, approver_id, handler_id])
    candidates = {
        r["id"]: r
        for r in conn.execute(
            f"SELECT {PERSON_COLUMNS} FROM accounts WHERE active=1 AND id IN ({','.join('?' for _ in member_ids)})",
            tuple(member_ids),
        )
    }
    if any(id_ not in candidates for id_ in ids):
        bad("users", "表内申请人不存在或已停用。")
    approver, handler = candidates.get(approver_id), candidates.get(handler_id)
    if not approver or not approver["approve"] or actor_id == approver_id:
        bad("approver", "请选择一名有效且不同于发起人的审批人。")
    if not handler or not handler["device"]:
        bad("handler", "请选择具备设备办理资格的有效人员。")

    door_pairs = _parse_and_align_doors(conn, body, candidates, ids, start, end, take, back)
    unique_floors = list(dict.fromkeys(fl for fl, _ in door_pairs))
    summary_floor = "-".join(unique_floors)
    if len(summary_floor) > 64:
        bad("floor", "跨楼层汇总文本过长。")

    reason = string(body["reason"], "reason", 20)
    if reason not in REASONS:
        bad("reason", "请选择有效申请原因。")
    note = string(body.get("note", ""), "note", 1000, optional=True)
    if reason != "其他" and note:
        bad("note", "只有“其他”原因可填写补充说明。")

    proxy = ids != [actor_id]
    seq = conn.execute(
        """INSERT INTO orders
        (initiator_id,by_name,approver_id,approver_name,handler_id,handler_name,start_date,end_date,
         take_time,back_time,floor,door,reason,note,is_proxy) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            actor_id,
            actor["name"],
            approver_id,
            approver["name"],
            handler_id,
            handler["name"],
            start,
            end,
            take,
            back,
            summary_floor,
            format_cabinet_door(door_pairs[0][0], door_pairs[0][1]),
            reason,
            note,
            proxy,
        ),
    ).lastrowid
    conn.executemany(
        "INSERT INTO order_doors(order_seq,position,floor,door) VALUES (?,?,?,?)",
        ((seq, pos, fl, dr) for pos, (fl, dr) in enumerate(door_pairs)),
    )
    conn.executemany(
        "INSERT INTO order_users(order_seq,position,account_id,name_snapshot) VALUES (?,?,?,?)",
        [(seq, pos, id_, candidates[id_]["name"]) for pos, id_ in enumerate(ids)],
    )
    _notify(conn, approver_id, seq, "approval", "approval", "有一笔新的开柜申请待审批")
    return _result(conn, seq)


def _decision_notices(conn, o, status):
    verb = "已驳回" if status == "rejected" else "已同意"
    _notify(conn, o["initiator_id"], o["seq"], "self", "mine", ("您发起的代填申请" if o["is_proxy"] else "您的申请") + verb)
    for (uid,) in conn.execute("SELECT account_id FROM order_users WHERE order_seq=? AND account_id<>?", (o["seq"], o["initiator_id"])):
        _notify(conn, uid, o["seq"], "self", "mine", "包含您的开柜申请" + verb)
    if o["is_proxy"]:
        conn.execute(
            """INSERT INTO notifications(recipient_id,order_seq,kind,view,text)
               SELECT id,?,'admin','proxy',? FROM accounts WHERE active=1 AND admin=1""",
            (o["seq"], "代填申请" + verb),
        )
    if status == "manual":
        _notify(conn, o["handler_id"], o["seq"], "device", "device", "有一笔申请待实际归还后确认")
    else:
        text = "标准时段申请已同意，免交存" if status == "auto" else "申请已驳回，无实物办理任务"
        _notify(conn, o["handler_id"], o["seq"], "device", None, text)


def action(conn, actor_id, id, body):
    actor = _actor(conn, actor_id)
    fields(body, required=("action", "version"))
    verb = body["action"]
    if verb not in ("approve", "reject", "withdraw", "return", "delete", "reassign"):
        bad("action", "未定义的业务动作。")
    if verb == "reject" and "note" not in body:
        bad("note", "缺少必填字段。")
    if verb == "reassign" and "handler" not in body:
        bad("handler", "缺少必填字段。")
    version = body["version"]
    if type(version) is not int or version < 1:
        bad("version", "请提供单据当前的正整数版本。")
    seq = _order_seq(id)
    o = conn.execute("SELECT o.*,ret.operator_id" + _JOIN + "WHERE o.seq=?", (seq,)).fetchone()
    if not o:
        missing()
    if verb in ("approve", "reject") and (not actor["approve"] or o["approver_id"] != actor_id):
        denied()
    if verb == "withdraw" and o["initiator_id"] != actor_id:
        denied()
    if verb == "reassign" and not (o["initiator_id"] == actor_id or actor["admin"]):
        denied()
    if verb == "delete" and not (o["initiator_id"] == actor_id or (actor["admin"] and o["is_proxy"])):
        denied()
    if verb == "return":
        if not actor["device"]:
            denied()
        if o["status"] == "returned" and o["operator_id"] == actor_id:
            return _result(conn, seq)
        if o["handler_id"] != actor_id:
            denied()
    if o["version"] != version:
        raise APIError(409, "STALE_VERSION", "申请已更新，请刷新后重试。", "version")
    applicable = {
        "approve": ("pending",),
        "reject": ("pending",),
        "withdraw": ("pending",),
        "delete": ("rejected",),
        "return": ("manual",),
        "reassign": GRANTED,
    }
    if o["status"] not in applicable[verb]:
        raise APIError(409, "INVALID_STATE", "当前状态不支持该动作。", "action")
    if verb in ("withdraw", "delete"):
        conn.execute("DELETE FROM orders WHERE seq=?", (seq,))
        return None
    if verb in ("approve", "reject"):
        note = ""
        if verb == "reject":
            note = string(body["note"], "note", 1000)
            status = "rejected"
        else:
            status = "auto" if (o["take_time"], o["back_time"]) in STANDARD else "manual"
        conn.execute(
            "UPDATE orders SET status=?,reject_note=?,approver_name=?,version=version+1 WHERE seq=?",
            (status, note, actor["name"], seq),
        )
        _decision_notices(conn, o, status)
    elif verb == "return":
        conn.execute(
            "INSERT INTO return_receipts(order_seq,operator_id,operator_name) VALUES(?,?,?)",
            (seq, actor_id, actor["name"]),
        )
    else:
        target = _person(conn, account_id(body["handler"], "handler"))
        if not target or not target["active"] or not target["device"]:
            bad("handler", "请选择具备设备办理资格的有效经办人。")
        if target["id"] != o["handler_id"]:
            conn.execute(
                """INSERT INTO assignment_changes(order_seq,version,actor_id,old_id,old_name,new_id,new_name)
                   VALUES(?,?,?,?,?,?,?)""",
                (seq, version + 1, actor_id, o["handler_id"], o["handler_name"], target["id"], target["name"]),
            )
            conn.execute(
                "UPDATE orders SET handler_id=?,handler_name=?,version=version+1 WHERE seq=?",
                (target["id"], target["name"], seq),
            )
            if o["status"] == "manual":
                _notify(conn, target["id"], seq, "device", "device", "此笔申请已指定由您办理设备归还")
    return _result(conn, seq)


def _inbox(conn, actor, seq=None):
    sql = """SELECT n.seq,n.order_seq,n.kind,n.view,n.text,n.is_read,o.status
        FROM notifications n JOIN orders o ON o.seq=n.order_seq
        LEFT JOIN return_receipts ret ON ret.order_seq=o.seq
        WHERE n.recipient_id=:uid AND (
            (n.kind='approval' AND :approve AND o.approver_id=:uid)
         OR (n.kind='self' AND (o.initiator_id=:uid OR EXISTS (SELECT 1 FROM order_users u WHERE u.order_seq=o.seq AND u.account_id=:uid)))
         OR (n.kind='admin' AND :admin AND o.is_proxy=1)
         OR (n.kind='device' AND :device AND (
              (o.status='returned' AND ret.operator_id=:uid)
           OR (o.status<>'returned' AND o.handler_id=:uid))))"""
    args = {"uid": actor["id"], "approve": actor["approve"], "admin": actor["admin"], "device": actor["device"]}
    if seq is not None:
        sql += " AND n.seq=:seq"
        args["seq"] = seq
    result = []
    for row in conn.execute(sql + " ORDER BY n.seq DESC", args):
        text = row["text"]
        if row["kind"] == "approval" and row["status"] != "pending":
            text = "您已处理该笔审批"
        elif row["kind"] == "device" and row["status"] == "returned":
            text = "此笔实物办理已经完成"
        result.append(
            {
                "id": f"N{row['seq']}",
                "orderId": f"KG-{row['order_seq']:04d}",
                "text": text,
                "view": row["view"],
                "read": bool(row["is_read"]),
                "pendingApproval": row["kind"] == "approval" and row["status"] == "pending",
            }
        )
    return result


def messages(conn, actor_id):
    return _inbox(conn, _actor(conn, actor_id))


def read_message(conn, actor_id, id):
    actor = _actor(conn, actor_id)
    if not isinstance(id, str) or not re.fullmatch(r"N[1-9][0-9]{0,17}", id):
        missing()
    seq = int(id[1:])
    rows = _inbox(conn, actor, seq)
    if not rows:
        missing()
    conn.execute("UPDATE notifications SET is_read=1 WHERE seq=? AND recipient_id=?", (seq, actor_id))
    rows[0]["read"] = True
    return rows[0]
