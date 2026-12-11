"""手机柜硬件存取记录解析与线上审批单比对核对服务（防漏提）。"""

import base64
import csv
from datetime import datetime, timedelta
from html.parser import HTMLParser
from io import BytesIO, StringIO
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from . import domain, exports
from .errors import APIError

X_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

HEADER_ALIASES = {
    "record_id": ("记录id", "记录编号", "流水号", "序号", "id"),
    "op_time": ("操作时间", "时间", "存取时间", "开箱时间", "开柜时间", "刷脸时间", "日期时间"),
    "user_code": ("用户编号", "工号", "员工编号", "人员编号", "用户id", "编号"),
    "user_name": ("用户姓名", "姓名", "使用人", "员工姓名", "人员姓名", "操作人"),
    "op_type": ("操作类型", "存取类型", "操作", "动作", "类型"),
    "open_type": ("开箱类型", "开柜类型", "验证类型", "验证方式", "开门方式"),
    "box_no": ("打开箱柜", "箱柜号", "箱号", "柜门号码", "柜门号", "柜号", "箱门"),
    "floor": ("保管柜楼层", "楼层", "所在楼层"),
    "screenshot": ("操作截图地址", "截图地址", "图片地址", "抓拍地址", "照片"),
}

REPORT_HEADERS = [
    "核对日期",
    "用户姓名",
    "用户编号",
    "所属部门",
    "楼层/箱柜",
    "存入次数",
    "取出次数",
    "上午时段(09:30-11:30)操作",
    "下午时段(13:30-15:00)操作",
    "全天硬件操作明细",
    "线上已同意审批单",
    "核对结论",
    "异常与漏提提示",
]


class _HTMLTableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "tr":
            self._row = []
        elif t in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None
        elif t == "tr" and self._row is not None:
            if any(self._row):
                self.rows.append(self._row)
            self._row = None


def _col_index_from_ref(ref):
    if not ref:
        return None
    letters = "".join(ch for ch in ref if ch.isalpha()).upper()
    if not letters:
        return None
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def _decode_text_bytes(raw):
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise APIError(400, "INVALID_FILE_ENCODING", "无法识别文件字符编码，请保存为 UTF-8 或标准 .xlsx 后上传。")


def _read_xlsx_rows(raw):
    try:
        with ZipFile(BytesIO(raw)) as z:
            names = set(z.namelist())
            if "xl/workbook.xml" not in names:
                raise APIError(400, "INVALID_XLSX", "上传的 .xlsx 文件缺少工作簿结构。")
            shared = []
            if "xl/sharedStrings.xml" in names:
                ss_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
                shared = ["".join(t.text or "" for t in si.iter(X_NS + "t")) for si in ss_root.findall(X_NS + "si")]
            sheet_paths = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
            if not sheet_paths:
                raise APIError(400, "EMPTY_WORKBOOK", "Excel 工作簿中没有工作表。")
            all_rows = []
            for sp in sheet_paths:
                root = ET.fromstring(z.read(sp))
                sheet_data = root.find(X_NS + "sheetData")
                if sheet_data is None:
                    continue
                sheet_rows = []
                for row_el in sheet_data.findall(X_NS + "row"):
                    cells = row_el.findall(X_NS + "c")
                    if not cells:
                        continue
                    values = []
                    next_col = 0
                    for c in cells:
                        col_idx = _col_index_from_ref(c.get("r"))
                        if col_idx is None:
                            col_idx = next_col
                        while len(values) < col_idx:
                            values.append("")
                        typ = c.get("t")
                        v_text = c.findtext(X_NS + "v", "")
                        if typ == "inlineStr":
                            val = "".join(t.text or "" for t in c.iter(X_NS + "t"))
                        elif typ == "s":
                            try:
                                val = shared[int(v_text)]
                            except (ValueError, IndexError):
                                val = v_text
                        else:
                            val = v_text
                        if len(values) == col_idx:
                            values.append(val.strip())
                        else:
                            values[col_idx] = val.strip()
                        next_col = col_idx + 1
                    if any(values):
                        sheet_rows.append(values)
                if sheet_rows:
                    all_rows.extend(sheet_rows)
                    break
            return all_rows
    except BadZipFile as exc:
        raise APIError(400, "INVALID_XLSX", "文件不是有效的 .xlsx 工作簿。") from exc


def _read_spreadsheet_xml_rows(text):
    root = ET.fromstring(text)
    rows = []
    for row_el in root.iter():
        if row_el.tag.endswith("Row"):
            vals = []
            next_col = 0
            for cell in row_el:
                if not cell.tag.endswith("Cell"):
                    continue
                idx_attr = next((v for k, v in cell.attrib.items() if k.endswith("Index")), None)
                col_idx = (int(idx_attr) - 1) if idx_attr and idx_attr.isdigit() else next_col
                while len(vals) < col_idx:
                    vals.append("")
                cell_text = "".join(cell.itertext()).strip()
                vals.append(cell_text)
                next_col = col_idx + 1
            if any(vals):
                rows.append(vals)
    return rows


def _read_csv_rows(text):
    sample = "\n".join(text.splitlines()[:15])
    delimiter = ","
    if "\t" in sample and sample.count("\t") >= sample.count(","):
        delimiter = "\t"
    elif ";" in sample and sample.count(";") > sample.count(","):
        delimiter = ";"
    reader = csv.reader(StringIO(text), delimiter=delimiter)
    return [[cell.strip() for cell in row] for row in reader if any(cell.strip() for cell in row)]


def extract_table_rows(filename, raw_bytes):
    if not raw_bytes:
        raise APIError(400, "EMPTY_FILE", f"文件 {filename or ''} 内容为空。")
    if raw_bytes[:4] == b"PK\x03\x04":
        return _read_xlsx_rows(raw_bytes)
    if raw_bytes[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise APIError(
            400,
            "UNSUPPORTED_BINARY_XLS",
            f"文件 {filename} 为旧版二进制 .xls 格式，请使用 Excel 或 WPS 另存为 .xlsx 或 .csv 后上传。",
        )
    text = _decode_text_bytes(raw_bytes).strip()
    if not text:
        raise APIError(400, "EMPTY_FILE", f"文件 {filename or ''} 内容为空。")
    lower_head = text[:512].lower()
    if "<workbook" in lower_head and "<row" in lower_head:
        return _read_spreadsheet_xml_rows(text)
    if "<table" in lower_head or "<tr" in lower_head:
        parser = _HTMLTableParser()
        parser.feed(text)
        if parser.rows:
            return parser.rows
    return _read_csv_rows(text)


def _norm_header(cell):
    return re.sub(r"[\s_\-()（）:：]+", "", str(cell or "")).lower()


def _locate_header(rows):
    alias_lookup = {
        field: {_norm_header(a) for a in aliases}
        for field, aliases in HEADER_ALIASES.items()
    }
    for r_idx, row in enumerate(rows[:15]):
        mapping = {}
        for c_idx, cell in enumerate(row):
            nh = _norm_header(cell)
            if not nh:
                continue
            for field, candidates in alias_lookup.items():
                if field not in mapping and nh in candidates:
                    mapping[field] = c_idx
                    break
        if {"op_time", "user_name", "op_type"} <= set(mapping):
            return r_idx, mapping
    raise APIError(
        400,
        "MISSING_COLUMNS",
        "未识别到标准手机柜表头（需至少包含“操作时间”、“用户姓名”、“操作类型”三列）。",
    )


def _parse_timestamp(raw):
    val = str(raw or "").strip()
    if not val:
        return None
    # Excel floating-point serial datetime (e.g. 46260.6280439815)
    if re.fullmatch(r"[0-9]{5}(?:\.[0-9]+)?", val):
        serial = float(val)
        if 30000 <= serial <= 80000:
            dt = datetime(1899, 12, 30) + timedelta(seconds=round(serial * 86400))
            return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S"), dt.strftime("%H:%M")

    normalized = val.replace("T", " ").replace(".", "/").replace("-", "/")
    normalized = re.sub(r"\s+", " ", normalized)
    m = re.match(
        r"^(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?$",
        normalized,
    )
    if not m:
        return None
    y, mo, d, hh, mm, ss = (
        int(m.group(1)),
        int(m.group(2)),
        int(m.group(3)),
        int(m.group(4)),
        int(m.group(5)),
        int(m.group(6) or 0),
    )
    try:
        dt = datetime(y, mo, d, hh, mm, ss)
    except ValueError:
        return None
    return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S"), dt.strftime("%H:%M")


def _classify_operation(op_type, open_type, box_no, user_name=""):
    op = str(op_type or "").strip()
    ot = str(open_type or "").strip()
    un = str(user_name or "").strip()
    if ("验证" in op or (not op and "验证" in ot) or "管理员验证" in ot) and not box_no:
        return "admin_auth"
    if (
        "管理员开" in op
        or "管理员开" in ot
        or "应急开" in op
        or "应急开" in ot
        or ("管理员" in op and box_no)
        or (un == "管理员" and box_no)
    ):
        return "admin_open"
    if op in ("存", "存入", "存放", "交", "入柜", "存手机"):
        return "deposit"
    if op in ("取", "取出", "存出", "领", "领用", "出柜", "取手机"):
        return "take"
    if "验证" in op:
        return "admin_auth"
    return "other"


def _norm_door_key(door):
    s = str(door or "").strip()
    if not s:
        return ""
    stripped = s.lstrip("0")
    return stripped or "0"


def _format_box_tag(floor, box_no):
    b = str(box_no or "").strip()
    if not b:
        return ""
    if b.isdigit() and int(b) > 0 and len(b) < 3:
        b = b.zfill(3)
    fl = str(floor or "").strip()
    return f"{fl}-{b}" if fl else f"{b}号"


def _in_morning_window(hms):
    return "09:30:00" < hms < "11:30:00"


def _in_afternoon_window(hms):
    return "13:30:00" < hms < "15:00:00"


def analyze(conn, actor_id, body):
    domain.require_ledger_access(conn, actor_id)
    if not isinstance(body, dict):
        domain.bad("body", "请求格式无效。")
    raw_files = body.get("files")
    if not isinstance(raw_files, list) or not 1 <= len(raw_files) <= 20:
        domain.bad("files", "请上传 1–20 个手机柜记录文件。")

    date_from = (body.get("from") or "").strip()
    date_to = (body.get("to") or "").strip()
    if date_from:
        domain.business_date(date_from, "from")
    if date_to:
        domain.business_date(date_to, "to")
    if date_from and date_to and date_from > date_to:
        domain.bad("to", "核对结束日期不能早于开始日期。")
    include_roster = bool(body.get("includeRoster", False))

    # Load system accounts
    accounts = domain.people(conn, actor_id)
    by_code = {}
    by_id = {}
    by_name = {}
    by_floor_door = {}
    by_door_unique = {}
    door_counts = {}

    for acct in accounts:
        by_id[acct["id"]] = acct
        if acct["cabinetCode"]:
            by_code[acct["cabinetCode"]] = acct
        by_name.setdefault(acct["name"], []).append(acct)
        if acct["door"]:
            dk = _norm_door_key(acct["door"])
            fl = acct["floor"] or ""
            if fl:
                by_floor_door.setdefault((fl, dk), acct)
            door_counts[dk] = door_counts.get(dk, 0) + (1 if acct["active"] else 0)
            if acct["active"]:
                by_door_unique[dk] = acct
    for dk, cnt in list(door_counts.items()):
        if cnt != 1:
            by_door_unique.pop(dk, None)

    parsed_events = []
    seen_dedup = set()
    admin_auth_count = 0
    skipped_rows = 0
    file_summaries = []

    for f_obj in raw_files:
        if not isinstance(f_obj, dict):
            domain.bad("files", "文件项格式无效。")
        fname = str(f_obj.get("name") or "手机柜记录.xlsx").strip()
        file_floor = domain.normalize_floor(str(f_obj.get("floor") or ""), "floor", optional=True)
        b64 = f_obj.get("contentBase64")
        if not isinstance(b64, str) or not b64.strip():
            domain.bad("files", f"文件 {fname} 内容为空。")
        try:
            raw_bytes = base64.b64decode(b64, validate=False)
        except ValueError as exc:
            raise APIError(400, "INVALID_BASE64", f"文件 {fname} 编码无效。") from exc
        if len(raw_bytes) > 12 * 1024 * 1024:
            raise APIError(413, "FILE_TOO_LARGE", f"文件 {fname} 超过 12MB 限制。")

        rows = extract_table_rows(fname, raw_bytes)
        header_idx, col_map = _locate_header(rows)
        file_valid = 0
        for row in rows[header_idx + 1 :]:
            def cell(key):
                idx = col_map.get(key)
                return row[idx].strip() if idx is not None and idx < len(row) else ""

            ts = _parse_timestamp(cell("op_time"))
            user_name = cell("user_name")
            op_raw = cell("op_type")
            if not ts or (not user_name and not op_raw):
                skipped_rows += 1
                continue
            date_iso, time_hms, time_hm = ts
            if (date_from and date_iso < date_from) or (date_to and date_iso > date_to):
                continue

            rec_id = cell("record_id")
            user_code = cell("user_code")
            open_type = cell("open_type")
            box_no = cell("box_no")
            row_floor = domain.normalize_floor(cell("floor") or file_floor, "floor", optional=True)
            screenshot = cell("screenshot")

            dedup_key = (
                (row_floor, rec_id, date_iso, time_hms)
                if rec_id
                else (row_floor, date_iso, time_hms, user_code, user_name, op_raw, box_no)
            )
            if dedup_key in seen_dedup:
                continue
            seen_dedup.add(dedup_key)

            kind = _classify_operation(op_raw, open_type, box_no, user_name)
            file_valid += 1
            if kind == "admin_auth":
                admin_auth_count += 1
                continue

            parsed_events.append(
                {
                    "recordId": rec_id,
                    "date": date_iso,
                    "time": time_hms,
                    "timeHm": time_hm,
                    "userCode": user_code,
                    "userName": user_name,
                    "opRaw": op_raw,
                    "openType": open_type,
                    "boxNo": box_no,
                    "floor": row_floor,
                    "screenshot": screenshot,
                    "kind": kind,
                }
            )
        file_summaries.append({"name": fname, "floor": file_floor, "records": file_valid})

    # Build inferred box -> owner mapping from face-verified deposit/take events in the uploaded dataset
    inferred_box_owner = {}
    box_usage_counts = {}
    for ev in parsed_events:
        if ev["kind"] in ("deposit", "take") and ev["boxNo"] and ev["userName"] and ev["userName"] != "管理员":
            bkey = (ev["floor"], _norm_door_key(ev["boxNo"]))
            person_sig = (ev["userName"], ev["userCode"])
            bucket = box_usage_counts.setdefault(bkey, {})
            bucket[person_sig] = bucket.get(person_sig, 0) + 1
    for bkey, counts in box_usage_counts.items():
        best_sig = max(counts.items(), key=lambda kv: kv[1])[0]
        inferred_box_owner[bkey] = best_sig
        # Also populate floor-agnostic fallback if unique
        unscoped_key = ("", bkey[1])
        if unscoped_key not in inferred_box_owner:
            inferred_box_owner[unscoped_key] = best_sig

    def match_account(user_name, user_code, floor, box_no):
        if user_code and user_code in by_code:
            return by_code[user_code]
        if user_code and user_code in by_id:
            return by_id[user_code]
        candidates = by_name.get(user_name) or []
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            dk = _norm_door_key(box_no)
            for c in candidates:
                if dk and _norm_door_key(c["door"]) == dk and (not floor or not c["floor"] or c["floor"] == floor):
                    return c
            return candidates[0]
        return None

    def resolve_admin_open_owner(ev):
        dk = _norm_door_key(ev["boxNo"])
        fl = ev["floor"]
        if dk:
            if fl and (fl, dk) in by_floor_door:
                acct = by_floor_door[(fl, dk)]
                return acct, acct["name"], acct["cabinetCode"] or acct["id"]
            if (fl, dk) in inferred_box_owner:
                uname, ucode = inferred_box_owner[(fl, dk)]
                acct = match_account(uname, ucode, fl, ev["boxNo"])
                return acct, uname, ucode
            if dk in by_door_unique:
                acct = by_door_unique[dk]
                return acct, acct["name"], acct["cabinetCode"] or acct["id"]
            if ("", dk) in inferred_box_owner:
                uname, ucode = inferred_box_owner[("", dk)]
                acct = match_account(uname, ucode, fl, ev["boxNo"])
                return acct, uname, ucode
        label_box = (f"{fl}楼" if fl else "") + (ev["boxNo"] or "未知") + "号箱"
        return None, f"未绑定人员（{label_box}）", ev["userCode"]

    # Group events by (date, person_key)
    grouped = {}
    all_dates = set()
    for ev in parsed_events:
        all_dates.add(ev["date"])
        if ev["kind"] == "admin_open":
            acct, uname, ucode = resolve_admin_open_owner(ev)
        else:
            acct = match_account(ev["userName"], ev["userCode"], ev["floor"], ev["boxNo"])
            uname = acct["name"] if acct else ev["userName"]
            ucode = ev["userCode"] or (acct["cabinetCode"] if acct else "")
        pkey = f"acct:{acct['id']}" if acct else f"raw:{uname}:{ucode}"
        entry = grouped.get((ev["date"], pkey))
        if not entry:
            entry = {
                "date": ev["date"],
                "personKey": pkey,
                "accountId": acct["id"] if acct else "",
                "userName": uname,
                "userCode": ucode,
                "dept": acct["dept"] if acct else "",
                "boundFloor": acct["floor"] if acct else "",
                "boundDoor": acct["door"] if acct else "",
                "matchedAccount": acct is not None,
                "boxes": [],
                "events": [],
            }
            grouped[(ev["date"], pkey)] = entry
        if ev["userCode"] and not entry["userCode"]:
            entry["userCode"] = ev["userCode"]
        if ev["boxNo"]:
            box_tag = _format_box_tag(ev["floor"], ev["boxNo"])
            if box_tag not in entry["boxes"]:
                entry["boxes"].append(box_tag)
        entry["events"].append(ev)

    if not all_dates and date_from and date_to and date_from == date_to:
        all_dates.add(date_from)

    sorted_dates = sorted(all_dates)

    # Optionally include active accounts with configured cabinet door that had 0 hardware events on those dates
    if include_roster and sorted_dates:
        for d in sorted_dates:
            for acct in accounts:
                if not acct["active"] or not acct["door"]:
                    continue
                pkey = f"acct:{acct['id']}"
                if (d, pkey) not in grouped:
                    box_tag = _format_box_tag(acct["floor"], acct["door"])
                    grouped[(d, pkey)] = {
                        "date": d,
                        "personKey": pkey,
                        "accountId": acct["id"],
                        "userName": acct["name"],
                        "userCode": acct["cabinetCode"],
                        "dept": acct["dept"],
                        "boundFloor": acct["floor"],
                        "boundDoor": acct["door"],
                        "matchedAccount": True,
                        "boxes": [box_tag],
                        "events": [],
                    }

    # Fetch online orders overlapping [min_date, max_date]
    orders_by_account = {}
    orders_by_name = {}
    if sorted_dates:
        min_d, max_d = sorted_dates[0], sorted_dates[-1]
        sql = """SELECT o.seq, o.start_date, o.end_date, o.take_time, o.back_time,
                        o.floor, o.door, o.reason, o.status, u.account_id, u.name_snapshot
                 FROM orders o JOIN order_users u ON u.order_seq = o.seq
                 WHERE o.end_date >= ? AND o.start_date <= ?
                 ORDER BY o.start_date, o.take_time, o.seq"""
        for r in conn.execute(sql, (min_d, max_d)):
            info = {
                "id": f"KG-{r['seq']:04d}",
                "start": r["start_date"],
                "end": r["end_date"],
                "take": r["take_time"],
                "back": r["back_time"],
                "reason": r["reason"],
                "status": r["status"],
            }
            orders_by_account.setdefault(r["account_id"], []).append(info)
            orders_by_name.setdefault(r["name_snapshot"], []).append(info)

    items = []
    counts = {"total": 0, "missing": 0, "covered": 0, "normal": 0}

    for (d, _), entry in sorted(grouped.items(), key=lambda kv: (kv[0][0], kv[1]["userName"], kv[1]["userCode"])):
        evs = sorted(entry["events"], key=lambda e: e["time"])
        deposit_count = sum(1 for e in evs if e["kind"] == "deposit")
        take_count = sum(1 for e in evs if e["kind"] == "take")
        admin_open_count = sum(1 for e in evs if e["kind"] == "admin_open")

        kind_labels = {"deposit": "存", "take": "取", "admin_open": "管理员开柜", "other": "其他"}
        morning_ops = []
        afternoon_ops = []
        timeline = []
        for e in evs:
            lbl = kind_labels.get(e["kind"], e["opRaw"] or "操作")
            if e["kind"] == "admin_open" and e["boxNo"]:
                lbl = f"管理员开({e['boxNo']}号)"
            in_am = _in_morning_window(e["time"])
            in_pm = _in_afternoon_window(e["time"])
            op_summary = f"{e['time']} {lbl}"
            if in_am:
                morning_ops.append({"time": e["time"], "timeHm": e["timeHm"], "label": lbl, "summary": op_summary})
            if in_pm:
                afternoon_ops.append({"time": e["time"], "timeHm": e["timeHm"], "label": lbl, "summary": op_summary})
            timeline.append(
                {
                    "recordId": e["recordId"],
                    "time": e["time"],
                    "kind": e["kind"],
                    "opType": e["opRaw"],
                    "openType": e["openType"],
                    "boxNo": e["boxNo"],
                    "floor": e["floor"],
                    "screenshot": e["screenshot"],
                    "inRestrictedWindow": in_am or in_pm,
                    "windowLabel": "上午管制时段" if in_am else ("下午管制时段" if in_pm else "正常存取时段"),
                }
            )

        # Match online orders for this person & date
        candidate_orders = []
        seen_oids = set()
        if entry["accountId"]:
            for o in orders_by_account.get(entry["accountId"], ()):
                if o["start"] <= d <= o["end"] and o["id"] not in seen_oids:
                    seen_oids.add(o["id"])
                    candidate_orders.append(o)
        for o in orders_by_name.get(entry["userName"], ()):
            if o["start"] <= d <= o["end"] and o["id"] not in seen_oids:
                seen_oids.add(o["id"])
                candidate_orders.append(o)

        approved_orders = [o for o in candidate_orders if o["status"] in domain.GRANTED]
        unapproved_orders = [o for o in candidate_orders if o["status"] not in domain.GRANTED]

        low_count = (deposit_count < 2) or (take_count < 2)
        has_window_op = bool(morning_ops or afternoon_ops)

        anomaly_reasons = []
        if low_count:
            anomaly_reasons.append(f"存取次数不足（存 {deposit_count} 次 / 取 {take_count} 次，标准各 ≥2 次）")
        if morning_ops:
            anomaly_reasons.append("上午时段(09:30–11:30)操作：" + "、".join(x["summary"] for x in morning_ops))
        if afternoon_ops:
            anomaly_reasons.append("下午时段(13:30–15:00)操作：" + "、".join(x["summary"] for x in afternoon_ops))

        if not low_count and not has_window_op:
            verdict = "normal"
            verdict_label = "正常"
            hint = "存取次数达标且管制时段内无异常开柜"
        else:
            # Check whether approved online orders cover the observed anomalies
            need_am = bool(morning_ops) or (deposit_count == 0 and take_count == 0)
            need_pm = bool(afternoon_ops) or (deposit_count == 0 and take_count == 0)
            has_am_approval = any(o["take"] < "11:30" and o["back"] > "09:30" for o in approved_orders)
            has_pm_approval = any(o["take"] < "15:00" and o["back"] > "13:30" for o in approved_orders)

            covered = True
            uncovered_notes = []
            if not approved_orders:
                covered = False
            else:
                if need_am and not has_am_approval:
                    covered = False
                    uncovered_notes.append("缺少上午时段(09:30–11:30)已批单")
                if need_pm and not has_pm_approval:
                    covered = False
                    uncovered_notes.append("缺少下午时段(13:30–15:00)已批单")

            if covered:
                verdict = "covered"
                verdict_label = "已审批报备"
                order_desc = "、".join(f"{o['id']}({o['take']}–{o['back']})" for o in approved_orders)
                hint = f"已匹配线上同意审批单：{order_desc}"
            else:
                verdict = "missing"
                verdict_label = "疑似漏提"
                extra = []
                if uncovered_notes:
                    extra.extend(uncovered_notes)
                elif unapproved_orders:
                    status_cn = {"pending": "待审批", "rejected": "已驳回"}
                    u_desc = "、".join(f"{o['id']}({status_cn.get(o['status'], o['status'])})" for o in unapproved_orders)
                    extra.append(f"存在未获批申请单 {u_desc}，无有效同意审批单")
                else:
                    extra.append("未查到对应线上已同意审批单，疑似漏提")
                hint = "；".join([*anomaly_reasons, *extra])

        counts["total"] += 1
        counts[verdict] += 1

        if not entry["boxes"] and entry["boundDoor"]:
            box_display = _format_box_tag(entry["boundFloor"], entry["boundDoor"])
        else:
            box_display = "、".join(entry["boxes"]) or "—"

        items.append(
            {
                "id": f"{d}:{entry['personKey']}",
                "date": d,
                "accountId": entry["accountId"],
                "userName": entry["userName"],
                "userCode": entry["userCode"] or "—",
                "dept": entry["dept"] or ("未建档人员" if not entry["matchedAccount"] else ""),
                "matchedAccount": entry["matchedAccount"],
                "boxDisplay": box_display,
                "depositCount": deposit_count,
                "takeCount": take_count,
                "adminOpenCount": admin_open_count,
                "lowCount": low_count,
                "morningOps": [x["summary"] for x in morning_ops],
                "afternoonOps": [x["summary"] for x in afternoon_ops],
                "timeline": timeline,
                "approvedOrders": approved_orders,
                "unapprovedOrders": unapproved_orders,
                "verdict": verdict,
                "verdictLabel": verdict_label,
                "anomalyReasons": anomaly_reasons,
                "hint": hint,
            }
        )

    # Sort items so "missing" (疑似漏提) appear prominently or ordered by date DESC, verdict priority, name
    verdict_rank = {"missing": 0, "covered": 1, "normal": 2}
    items.sort(key=lambda x: (verdict_rank.get(x["verdict"], 9), x["date"], x["userName"]))

    return {
        "counts": counts,
        "dates": sorted_dates,
        "files": file_summaries,
        "parsedEvents": len(parsed_events),
        "adminAuthCount": admin_auth_count,
        "skippedRows": skipped_rows,
        "items": items,
    }


def export_report(conn, actor_id, body):
    result = analyze(conn, actor_id, body)
    verdict_filter = (body.get("verdict") or "").strip()
    rows_data = result["items"]
    if verdict_filter in ("missing", "covered", "normal"):
        rows_data = [r for r in rows_data if r["verdict"] == verdict_filter]

    matrix = [REPORT_HEADERS]
    for r in rows_data:
        all_ops = "；".join(f"{t['time']} {t['opType'] or t['kind']}" + (f"({t['boxNo']}号)" if t["boxNo"] else "") for t in r["timeline"]) or "无硬件记录"
        approved_txt = "、".join(f"{o['id']}({o['take']}-{o['back']})" for o in r["approvedOrders"]) or "无"
        matrix.append(
            [
                r["date"],
                r["userName"],
                r["userCode"],
                r["dept"] or "—",
                r["boxDisplay"],
                str(r["depositCount"]),
                str(r["takeCount"]),
                "、".join(r["morningOps"]) or "无",
                "、".join(r["afternoonOps"]) or "无",
                all_ops,
                approved_txt,
                r["verdictLabel"],
                r["hint"],
            ]
        )
    xlsx_bytes = exports.build_xlsx("手机柜核对结果", matrix, col_width=20)
    return "手机柜记录核对报告.xlsx", exports.XLSX, xlsx_bytes
