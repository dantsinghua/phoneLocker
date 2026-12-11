"""Populate pre-bound 1-to-1 cabinet mappings, companion approval orders, and sample hardware Excel logs."""

import argparse
from contextlib import closing
import os
from pathlib import Path
import secrets

from cabinet import auth, database, domain, exports
from cabinet.__main__ import TRIAL_ID
from e2e.fixture_service import load_fixture

DEMO_MARKER = "临时取手机联系外部机构（预绑配套测试数据）"

# 12 pre-bound active accounts across 7楼 (7-001..7-008) & 8楼 (8-001..8-004),
# leaving huyue & zhuchenyu unbound so testers can exercise new bindings / conflict interception / unbound orders.
PREBOUND_CABINETS = [
    {"id": "chensiyu", "floor": "7", "door": "001", "cabinetCode": "001349947"},
    {"id": "zhangzihan", "floor": "7", "door": "002", "cabinetCode": "0001652112"},
    {"id": "liwenjing", "floor": "7", "door": "003", "cabinetCode": "000299881"},
    {"id": "wangzhipeng", "floor": "7", "door": "004", "cabinetCode": "000310004"},
    {"id": "sunxiaomei", "floor": "7", "door": "005", "cabinetCode": "000410005"},
    {"id": "hejiayi", "floor": "7", "door": "006", "cabinetCode": "000510006"},
    {"id": "wujunjie", "floor": "7", "door": "007", "cabinetCode": "000610007"},
    {"id": "liumingyuan", "floor": "7", "door": "008", "cabinetCode": "000710008"},
    {"id": "zhaoyuhang", "floor": "8", "door": "001", "cabinetCode": "000820001"},
    {"id": "zhouwanqing", "floor": "8", "door": "002", "cabinetCode": "000820002"},
    {"id": "xujianhua", "floor": "8", "door": "003", "cabinetCode": "000820003"},
    {"id": "wangduo", "floor": "8", "door": "004", "cabinetCode": "000820004"},
    {"id": "huyue", "floor": "", "door": "", "cabinetCode": ""},
    {"id": "zhuchenyu", "floor": "", "door": "", "cabinetCode": ""},
]

COMPANION_ORDERS = [
    # D1: 单人 7-001 标准上午档 -> 自动办结 (auto)，与 7楼核对表 10:15 取手机联动为“已审批报备”
    {
        "tag": "D1",
        "by": "chensiyu",
        "payload": {
            "users": ["chensiyu"],
            "approver": "wangzhipeng",
            "handler": "sunxiaomei",
            "start": "2026-12-08",
            "end": "2026-12-08",
            "take": "09:30",
            "back": "11:30",
            "reason": "会议使用",
        },
        "steps": [("wangzhipeng", "approve", {})],
        "expected": "auto",
    },
    # D2: 同楼层 3 人合单 -> 自动带出 7-001、7-002、7-003，全天档 -> 自动办结 (auto)
    {
        "tag": "D2",
        "by": "chensiyu",
        "payload": {
            "users": ["chensiyu", "zhangzihan", "liwenjing"],
            "approver": "wangzhipeng",
            "handler": "sunxiaomei",
            "start": "2026-12-06",
            "end": "2026-12-06",
            "take": "09:30",
            "back": "15:00",
            "reason": "客户接待",
        },
        "steps": [("wangzhipeng", "approve", {})],
        "expected": "auto",
    },
    # D3: 跨楼层 3 人合单 (7-8 楼: 7-002、8-001、8-002，含同门号异楼层 002) -> 自动办结 (auto)
    {
        "tag": "D3",
        "by": "zhangzihan",
        "payload": {
            "users": ["zhangzihan", "zhaoyuhang", "zhouwanqing"],
            "approver": "wangzhipeng",
            "handler": "xujianhua",
            "start": "2026-12-08",
            "end": "2026-12-08",
            "take": "13:30",
            "back": "15:00",
            "reason": "同业来访",
        },
        "steps": [("wangzhipeng", "approve", {})],
        "expected": "auto",
    },
    # D4: 非标准临时时段 (10:00–11:00) -> 审批已同意、待孙晓梅确认最终归还 (manual)
    {
        "tag": "D4",
        "by": "liwenjing",
        "payload": {
            "users": ["liwenjing"],
            "approver": "wangzhipeng",
            "handler": "sunxiaomei",
            "start": "2026-12-08",
            "end": "2026-12-08",
            "take": "10:00",
            "back": "11:00",
            "reason": "外出办事",
        },
        "steps": [("wangzhipeng", "approve", {})],
        "expected": "manual",
    },
    # D5: 跨日临时时段 (8-001) -> 已审批且徐建华已完成最终归还确认 (returned)
    {
        "tag": "D5",
        "by": "zhaoyuhang",
        "payload": {
            "users": ["zhaoyuhang"],
            "approver": "zhouwanqing",
            "handler": "xujianhua",
            "start": "2026-12-04",
            "end": "2026-12-05",
            "take": "10:20",
            "back": "11:20",
            "reason": "外出办事",
        },
        "steps": [("zhouwanqing", "approve", {}), ("xujianhua", "return", {})],
        "expected": "returned",
    },
    # D6: 待审批单人申请 (7-002) -> 供王志鹏测试审批同意/驳回，或张子涵测试撤回 (pending)
    {
        "tag": "D6",
        "by": "zhangzihan",
        "payload": {
            "users": ["zhangzihan"],
            "approver": "wangzhipeng",
            "handler": "sunxiaomei",
            "start": "2026-12-09",
            "end": "2026-12-09",
            "take": "09:30",
            "back": "11:30",
            "reason": "会议使用",
        },
        "steps": [],
        "expected": "pending",
    },
    # D7: 待审批跨楼层双人代填合单 (7-003、8-001) -> 供周婉清测试审批 (pending)
    {
        "tag": "D7",
        "by": "chensiyu",
        "payload": {
            "users": ["liwenjing", "zhaoyuhang"],
            "approver": "zhouwanqing",
            "handler": "xujianhua",
            "start": "2026-12-09",
            "end": "2026-12-09",
            "take": "13:30",
            "back": "15:00",
            "reason": "客户接待",
        },
        "steps": [],
        "expected": "pending",
    },
    # D8: 两名未绑柜人员合单 (胡悦、朱辰宇 -> 手填 7-009、7-010) -> 自动办结 (auto)
    {
        "tag": "D8",
        "by": "huyue",
        "payload": {
            "users": ["huyue", "zhuchenyu"],
            "approver": "wangzhipeng",
            "handler": "sunxiaomei",
            "start": "2026-12-07",
            "end": "2026-12-07",
            "take": "09:30",
            "back": "11:30",
            "floor": "7",
            "doors": ["009", "010"],
            "reason": "会议使用",
        },
        "steps": [("wangzhipeng", "approve", {})],
        "expected": "auto",
    },
    # D9: 已驳回单据 (吴俊杰 7-007) -> 与 7楼核对表 13:45 管理员开 7号箱联动标红“疑似漏提” (rejected)
    {
        "tag": "D9",
        "by": "wujunjie",
        "payload": {
            "users": ["wujunjie"],
            "approver": "wangzhipeng",
            "handler": "sunxiaomei",
            "start": "2026-12-08",
            "end": "2026-12-08",
            "take": "13:40",
            "back": "14:50",
            "reason": "其他",
            "note": DEMO_MARKER,
        },
        "steps": [("wangzhipeng", "reject", {"note": "非紧急外联事项请于 15:00 管制时段结束后办理"})],
        "expected": "rejected",
    },
]

FLOOR7_SAMPLE_ROWS = [
    ["记录id", "操作时间", "用户编号", "用户姓名", "操作类型", "开箱类型", "打开箱柜", "操作截图地址"],
    # 孙晓梅 (7-005): 标准 2存2取，管制时段无操作 -> 正常合规
    ["701", "2026-12-08 09:18:12", "000410005", "孙晓梅", "存", "人脸验证", "5", "/capture/20261208/701.jpg"],
    ["702", "2026-12-08 11:32:05", "000410005", "孙晓梅", "取", "人脸验证", "5", "/capture/20261208/702.jpg"],
    ["703", "2026-12-08 13:22:40", "000410005", "孙晓梅", "存", "人脸验证", "5", "/capture/20261208/703.jpg"],
    ["704", "2026-12-08 15:04:18", "000410005", "孙晓梅", "取", "人脸验证", "5", "/capture/20261208/704.jpg"],
    # 王志鹏 (7-004): 午间连取连存 2存2取 -> 正常合规
    ["705", "2026-12-08 09:24:00", "000310004", "王志鹏", "存", "人脸验证", "4", "/capture/20261208/705.jpg"],
    ["706", "2026-12-08 11:31:20", "000310004", "王志鹏", "取", "人脸验证", "4", "/capture/20261208/706.jpg"],
    ["707", "2026-12-08 11:31:26", "000310004", "王志鹏", "存", "人脸验证", "4", "/capture/20261208/707.jpg"],
    ["708", "2026-12-08 15:06:33", "000310004", "王志鹏", "取", "人脸验证", "4", "/capture/20261208/708.jpg"],
    # 陈思雨 (7-001): 上午 10:15 管制时段取手机，匹配已同意单 D1 (09:30–11:30) -> 已审批报备
    ["709", "2026-12-08 09:19:10", "001349947", "陈思雨", "存", "人脸验证", "1", "/capture/20261208/709.jpg"],
    ["710", "2026-12-08 10:15:22", "001349947", "陈思雨", "取", "人脸验证", "1", "/capture/20261208/710.jpg"],
    ["711", "2026-12-08 13:24:11", "001349947", "陈思雨", "存", "人脸验证", "1", "/capture/20261208/711.jpg"],
    ["712", "2026-12-08 15:03:45", "001349947", "陈思雨", "取", "人脸验证", "1", "/capture/20261208/712.jpg"],
    # 张子涵 (7-002): 下午 14:10 管制时段取手机，匹配跨楼层已同意单 D3 (13:30–15:00) -> 已审批报备
    ["713", "2026-12-08 09:21:08", "0001652112", "张子涵", "存", "人脸验证", "2", "/capture/20261208/713.jpg"],
    ["714", "2026-12-08 11:33:12", "0001652112", "张子涵", "取", "人脸验证", "2", "/capture/20261208/714.jpg"],
    ["715", "2026-12-08 13:26:03", "0001652112", "张子涵", "存", "人脸验证", "2", "/capture/20261208/715.jpg"],
    ["716", "2026-12-08 14:10:30", "0001652112", "张子涵", "取", "人脸验证", "2", "/capture/20261208/716.jpg"],
    # 李文静 (7-003): 上午 10:08 取、10:52 存，匹配临时时段已同意单 D4 (10:00–11:00) -> 已审批报备
    ["717", "2026-12-08 09:20:44", "000299881", "李文静", "存", "人脸验证", "3", "/capture/20261208/717.jpg"],
    ["718", "2026-12-08 10:08:15", "000299881", "李文静", "取", "人脸验证", "3", "/capture/20261208/718.jpg"],
    ["719", "2026-12-08 10:52:09", "000299881", "李文静", "存", "人脸验证", "3", "/capture/20261208/719.jpg"],
    ["720", "2026-12-08 15:08:01", "000299881", "李文静", "取", "人脸验证", "3", "/capture/20261208/720.jpg"],
    # 何佳怡 (7-006): 仅早存晚取 (存1次/取1次 < 2次) 且无线上审批单 -> 疑似漏提
    ["721", "2026-12-08 09:25:30", "000510006", "何佳怡", "存", "人脸验证", "6", "/capture/20261208/721.jpg"],
    ["722", "2026-12-08 15:10:02", "000510006", "何佳怡", "取", "人脸验证", "6", "/capture/20261208/722.jpg"],
    # 管理员刷脸进菜单 + 下午 13:45:12 管理员代开 7号箱 (对应吴俊杰 7-007，其 D9 单已驳回) -> 疑似漏提
    ["723", "2026-12-08 13:44:55", "000820004", "王铎", "管理员验证", "人脸验证", "", "/capture/20261208/723.jpg"],
    ["724", "2026-12-08 09:23:18", "000610007", "吴俊杰", "存", "人脸验证", "7", "/capture/20261208/724.jpg"],
    ["725", "2026-12-08 13:45:12", "", "管理员", "管理员开", "人脸验证", "7", "/capture/20261208/725.jpg"],
    ["726", "2026-12-08 15:12:40", "000610007", "吴俊杰", "取", "人脸验证", "7", "/capture/20261208/726.jpg"],
]

FLOOR8_SAMPLE_ROWS = [
    ["记录id", "操作时间", "用户编号", "用户姓名", "操作类型", "开箱类型", "打开箱柜", "操作截图地址"],
    # 徐建华 (8-003): 标准 2存2取 -> 正常合规
    ["801", "2026-12-08 09:17:05", "000820003", "徐建华", "存", "人脸验证", "3", "/capture/20261208/801.jpg"],
    ["802", "2026-12-08 11:34:10", "000820003", "徐建华", "取", "人脸验证", "3", "/capture/20261208/802.jpg"],
    ["803", "2026-12-08 13:21:50", "000820003", "徐建华", "存", "人脸验证", "3", "/capture/20261208/803.jpg"],
    ["804", "2026-12-08 15:02:25", "000820003", "徐建华", "取", "人脸验证", "3", "/capture/20261208/804.jpg"],
    # 赵宇航 (8-001，与 7-001 同门号异楼层!): 下午 14:05 取手机，匹配跨楼层已同意单 D3 (13:30–15:00) -> 已审批报备
    ["805", "2026-12-08 09:22:00", "000820001", "赵宇航", "存", "人脸验证", "1", "/capture/20261208/805.jpg"],
    ["806", "2026-12-08 11:32:44", "000820001", "赵宇航", "取", "人脸验证", "1", "/capture/20261208/806.jpg"],
    ["807", "2026-12-08 13:25:19", "000820001", "赵宇航", "存", "人脸验证", "1", "/capture/20261208/807.jpg"],
    ["808", "2026-12-08 14:05:38", "000820001", "赵宇航", "取", "人脸验证", "1", "/capture/20261208/808.jpg"],
    # 周婉清 (8-002): 虽有下午单 D3，但上午 10:28 违规取手机无上午已批单 -> 疑似漏提
    ["809", "2026-12-08 09:20:15", "000820002", "周婉清", "存", "人脸验证", "2", "/capture/20261208/809.jpg"],
    ["810", "2026-12-08 10:28:50", "000820002", "周婉清", "取", "人脸验证", "2", "/capture/20261208/810.jpg"],
    ["811", "2026-12-08 13:27:00", "000820002", "周婉清", "存", "人脸验证", "2", "/capture/20261208/811.jpg"],
    ["812", "2026-12-08 14:20:10", "000820002", "周婉清", "取", "人脸验证", "2", "/capture/20261208/812.jpg"],
]


def _ensure_base_accounts(conn, password):
    if conn.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
        return False
    accounts = load_fixture("accounts.json")["accounts"]
    first = accounts[0]
    hashed = auth.credential(password)
    conn.execute(f"PRAGMA application_id={TRIAL_ID}")
    conn.execute(
        "INSERT INTO accounts(id,name,dept,active,admin,password_hash) VALUES (?,?,?,1,1,?)",
        (first["id"], first["name"], first["dept"], hashed),
    )
    for person in accounts[1:]:
        fields = {k: person[k] for k in ("id", "name", "dept")}
        fields.update({role: True for role in person["roles"]})
        fields["active"] = person.get("active", True)
        domain.save_person(conn, first["id"], None, fields)
        if person.get("passwordEnabled", True):
            conn.execute("UPDATE accounts SET password_hash=? WHERE id=?", (hashed, person["id"]))
    return True


def apply_bound_demo(db_path, password=None, create_backup=True):
    """Apply 1-to-1 cabinet bindings and companion orders idempotently onto a SQLite database."""
    db_path = Path(db_path).absolute()
    existed = db_path.exists()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    database.initialize(db_path)

    backup_path = None
    if existed and create_backup:
        backup_path = db_path.with_name(f"before-bound-demo-{secrets.token_hex(8)}.sqlite3")
        database.backup(db_path, backup_path)
        try:
            os.chmod(backup_path, 0o600)
        except OSError:
            pass

    created_orders = {}
    with closing(database.connect(db_path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        database.verify_schema(conn)
        _ensure_base_accounts(conn, password or "Demo@2026#Cabinet")

        # 1. Apply strict 1-to-1 cabinet bindings across 7楼 & 8楼 via save_cabinets
        cab_result = domain.save_cabinets(conn, "wangduo", {"mappings": PREBOUND_CABINETS})

        # 2. Insert companion approval orders idempotently if not already seeded
        already_seeded = conn.execute(
            "SELECT 1 FROM orders WHERE note=? LIMIT 1",
            (DEMO_MARKER,),
        ).fetchone()
        if not already_seeded:
            for spec in COMPANION_ORDERS:
                row = domain.create(conn, spec["by"], dict(spec["payload"]))
                for actor, verb, extra in spec["steps"]:
                    row = domain.action(
                        conn,
                        actor,
                        row["id"],
                        {"action": verb, "version": row["version"], **extra},
                    )
                if row["status"] != spec["expected"]:
                    raise RuntimeError(f"{spec['tag']} 状态异常：预期 {spec['expected']}，实际 {row['status']}")
                created_orders[spec["tag"]] = row["id"]

    return {
        "db": str(db_path),
        "backup": str(backup_path) if backup_path else None,
        "summary": cab_result["summary"],
        "createdOrders": created_orders,
    }


def export_sample_kit(out_dir, order_map=None):
    """Write companion Floor 7 & Floor 8 hardware Excel logs and Markdown testing guide."""
    out = Path(out_dir).absolute()
    out.mkdir(parents=True, exist_ok=True)
    f7 = out / "7楼手机柜存取记录_2026-12-08.xlsx"
    f8 = out / "8楼手机柜存取记录_2026-12-08.xlsx"
    f7.write_bytes(exports.build_xlsx("7楼存取记录", FLOOR7_SAMPLE_ROWS, col_width=20))
    f8.write_bytes(exports.build_xlsx("8楼存取记录", FLOOR8_SAMPLE_ROWS, col_width=20))

    order_hint = ""
    if order_map:
        lines = [f"- **{tag}** → `{oid}`" for tag, oid in order_map.items()]
        order_hint = "\n### 本次线上已生成配套单号对照\n\n" + "\n".join(lines) + "\n"

    guide = f"""# 手机开柜审批 · 预绑柜门人员名单与配套测试数据说明

> **线上测试入口**：`https://infra.greydan.xin/phonelocker/`
> **所有启用测试账号共用同一测试密码**（仅 `mahaiyan` 为离职停用对照账号）。

---

## 一、已提前绑定的一人一柜人员名单（共 12 人已绑 + 2 人预留未绑 + 1 人停用）

| 登录账号 | 姓名 | 部门 | 业务岗位资格 | 预绑设备柜门号 | 手机柜用户编号 | 推荐测试场景 |
| :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| `chensiyu` | 陈思雨 | 综合管理部 | 审批人 (`approve`) | **`7-001`** | `001349947` | 提单自动锁定带出 `7-001`、代填多人合单、自审拦截 |
| `zhangzihan` | 张子涵 | 产品管理部 | 普通申请人 | **`7-002`** | `0001652112` | 单人提单、同层多人合单、跨楼层 `7-8` 合单 |
| `liwenjing` | 李文静 | 运营管理部 | 普通申请人 | **`7-003`** | `000299881` | 临时时段申请、查看本人被列名的代填单 |
| `wangzhipeng` | 王志鹏 | 审批组 | 审批人 (`approve`) | **`7-004`** | `000310004` | 主力审批人甲（登录即有待审单可直接审批） |
| `sunxiaomei` | 孙晓梅 | 设备管理组 | 设备管理员 + 名单维护 + 台账 (`device, roster, ledger`) | **`7-005`** | `000410005` | **【设备柜门映射】维护、实物归还确认（已有待归还单）、台账与核对** |
| `hejiayi` | 何佳怡 | 名单维护组 | 名单维护 (`roster`) | **`7-006`** | `000510006` | 在【人员与柜位】或【设备柜门映射】测试楼层切换与冲突拦截 |
| `wujunjie` | 吴俊杰 | 台账组 | 台账与核对 (`ledger`) | **`7-007`** | `000610007` | 查询已同意台账、下载 PDF/Word 审批单、执行【手机柜核对】 |
| `liumingyuan` | 刘明远 | 后台管理组 | 后台管理员 (`admin`) | **`7-008`** | `000710008` | 代填管理、全量台账 Excel 与批量 PDF/Word ZIP 导出 |
| `zhaoyuhang` | 赵宇航 | 运营管理部 | 普通申请人 | **`8-001`** | `000820001` | **8楼1号柜（与 `7-001` 同门号异楼层对照）、跨楼层 `7-8` 合单** |
| `zhouwanqing` | 周婉清 | 审批组 | 审批人 (`approve`) | **`8-002`** | `000820002` | **8楼2号柜（与 `7-002` 同门号异楼层对照）、主力审批人乙（有跨层待审单）** |
| `xujianhua` | 徐建华 | 设备管理组 | 设备管理员 + 名单维护 + 台账 (`device, roster, ledger`) | **`8-003`** | `000820003` | 8楼设备管理员、支持与孙晓梅双人互换柜位测试 |
| `wangduo` | 王铎 | 系统配置组 | 后台管理员 (`admin`) | **`8-004`** | `000820004` | 全站最高权限（【人员与权限】、【设备柜门映射】、【手机柜核对】） |
| `huyue` | 胡悦 | 设备管理组 | 普通申请人 | *未绑定* | *空* | **预留未绑人员 A**：测试编辑绑定 `7` + `001` 被拦截，或自由切换 `7楼/8楼` 绑定 `8-005` |
| `zhuchenyu` | 朱辰宇 | 待开通组 | 普通申请人 | *未绑定* | *空* | **预留未绑人员 B**：测试未绑人员提单手填空闲柜门（如 `7-009`） |
| `mahaiyan` | 马海燕 | 历史名单 | 已停用 (`active=0`) | *已停用* | *空* | 离职停用对照（拒绝登录、不可选入新单） |

---

## 二、已预置的 9 笔全场景配套审批单（`2026-12-04` ~ `2026-12-09`）
{order_hint}
1. **D1（单人 · 7楼标准上午档 · `自动办结`）**：`陈思雨 (7-001)`，`2026-12-08 09:30–11:30`，`会议使用`（王志鹏已批）。
2. **D2（同层 3 人合单 · 自动带出 `7-001、7-002、7-003` · `自动办结`）**：`陈思雨、张子涵、李文静`，`2026-12-06 09:30–15:00`，`客户接待`（可在【已同意台账】预览/下载 PDF 与 Word 检验 3 人同层带楼层柜号与放大版“已审批”水印）。
3. **D3（跨楼层 3 人合单 · `7-8 楼` / `7-002、8-001、8-002` · `自动办结`）**：`张子涵、赵宇航、周婉清`，`2026-12-08 13:30–15:00`，`同业来访`（检验跨楼层同门号 `7-002` 与 `8-002` 合单排版）。
4. **D4（临时时段 · `待归还`）**：`李文静 (7-003)`，`2026-12-08 10:00–11:00`，`外出办事`（登录 `sunxiaomei` 进入【设备办理】可直接测试“确认最终归还”）。
5. **D5（跨日临时时段 · `归还办结`）**：`赵宇航 (8-001)`，`2026-12-04 至 2026-12-05 10:20–11:20`，徐建华已确认归还。
6. **D6（单人待审 · `待审批`）**：`张子涵 (7-002)`，`2026-12-09 09:30–11:30`（登录 `wangzhipeng` 进入【审批处理】可直接测试同意或驳回）。
7. **D7（跨层代填待审 · `待审批`）**：陈思雨代填 `李文静 (7-003)、赵宇航 (8-001)`，`2026-12-09 13:30–15:00`（登录 `zhouwanqing` 可直接审批）。
8. **D8（未绑柜双人合单 · `自动办结`）**：`胡悦、朱辰宇` 手填 `7-009、7-010`，`2026-12-07 09:30–11:30`。
9. **D9（已驳回单据 · `已驳回`）**：`吴俊杰 (7-007)`，`2026-12-08 13:40–14:50`，被王志鹏驳回（用于验证驳回件不进台账、禁止导出审批单，以及在核对模块中不被当作有效报备）。

---

## 三、重点验证操作指引

1. **验证【人员与权限】楼层下拉自由切换 & 一人一柜冲突拦截**：
   - 登录 `wangduo`（或 `sunxiaomei` / `hejiayi`）→ 进入 **【人员与权限】**（或 **【人员与柜位】**）：
   - 点击 `吴俊杰`（当前已绑 `7` 楼 `007`）的 **编辑** → 点击 **默认保管柜楼层** 输入框或右侧 `▾` 箭头：下拉列表始终完整显示 `未绑定 / 6 楼 / 7 楼 (当前已选 ✓) / 8 楼 / 9 楼 / 10 楼`，可一键切到 `8 楼` 再切回 `7 楼`。
   - 点击 `胡悦`（未绑定）的 **编辑** → 选择 `7 楼`，输入 `001`（或 `1`）：下方立即红色预警 `柜门冲突：设备柜门 7-001 已绑定给 陈思雨（chensiyu）`，点击 **保存** 立即被拦截！改为 `8 楼` + `001` 也会拦截（已绑给赵宇航 `8-001`）；改为 `8 楼` + `005` 则提示绿色空闲可用并保存成功。
2. **验证【手机柜核对】多楼层硬件记录表比对**：
   - 进入 **【手机柜核对】** → 同时选择本目录下的 `7楼手机柜存取记录_2026-12-08.xlsx`（归属楼层选 `7 楼`）与 `8楼手机柜存取记录_2026-12-08.xlsx`（归属楼层选 `8 楼`）→ 点击 **开始比对核对**：
   - **正常合规（3 人）**：`孙晓梅 (7-005)`、`王志鹏 (7-004)`、`徐建华 (8-003)`（且 `王铎` 的纯 `管理员验证` 自动识别过滤，不误报漏提）。
   - **已审批报备（4 人）**：`陈思雨 (7-001)`（匹配 D1）、`李文静 (7-003)`（匹配 D4）、`张子涵 (7-002)` 与 `赵宇航 (8-001)`（匹配跨楼层单 D3），点详情可一键跳转查看对应审批表。
   - **疑似漏提审批（3 人）**：
     - `吴俊杰 (7-007)`：`13:45:12 管理员开 7号箱` 自动按 `7-007` 归属到吴俊杰，且因其 D9 申请单已被驳回，精准标红 `疑似漏提` 并提示存在已驳回单据！
     - `何佳怡 (7-006)`：当日仅 `存 1 次 / 取 1 次`（不足 2 次）且无审批单。
     - `周婉清 (8-002)`：虽有下午 D3 审批单，但上午 `10:28` 管制时段违规取手机无上午审批单，精准识别半天漏提！
"""
    guide_path = out / "测试账号与预绑数据说明.md"
    guide_path.write_text(guide, encoding="utf-8")
    return {"floor7Xlsx": str(f7), "floor8Xlsx": str(f8), "guide": str(guide_path)}


def main():
    parser = argparse.ArgumentParser(description="为手机开柜审批写入预绑柜门名单、配套审批单及核对样本表")
    parser.add_argument("--db", type=Path, help="目标 SQLite 数据库路径")
    parser.add_argument("--no-backup", action="store_true", help="跳过修改前自动备份")
    parser.add_argument("--export-samples", type=Path, help="导出配套手机柜核对 Excel 样本与测试指南目录")
    args = parser.parse_args()
    if not args.db and not args.export_samples:
        parser.error("请至少指定 --db 或 --export-samples。")
    order_map = None
    if args.db:
        res = apply_bound_demo(args.db, create_backup=not args.no_backup)
        order_map = res["createdOrders"]
        print(
            f"预绑数据已就绪：已绑定 {res['summary']['mappedCount']}/{res['summary']['totalActive']} 人，"
            f"新增配套单据 {len(order_map)} 笔。"
        )
    if args.export_samples:
        files = export_sample_kit(args.export_samples, order_map=order_map)
        print("配套核对样本已生成：", files["floor7Xlsx"], files["floor8Xlsx"])


if __name__ == "__main__":
    main()
