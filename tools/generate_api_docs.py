"""Generate the versioned OpenAPI contract and a completely offline HTML reference."""

import argparse
from contextlib import closing
import html
import json
from pathlib import Path
import re
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "/api/v1"
ALL_VIEWS = ["mine", "approval", "device", "ledger", "proxy"]
STATUSES = ["pending", "auto", "manual", "returned", "rejected"]


def string(desc, **kwargs):
    return {"type": "string", "description": desc, **kwargs}


def obj(properties, required=(), additional=True):
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": additional,
    }


def arr(items, **kwargs):
    return {"type": "array", "items": items, **kwargs}


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


def data(schema):
    return obj({"data": schema}, ["data"])


def credential(desc):
    return string(
        desc + "（8–128 位，至少包含字母、数字、符号中的两类，禁止弱口令及与账号同名）",
        format="password",
        writeOnly=True,
        minLength=8,
        maxLength=128,
    )


def descriptions():
    idfield = string("稳定登录账号，亦用作人员主键；停用后保留历史引用。", pattern=r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}$")
    oid = string("申请号，KG- 加至少四位十进制流水号。", pattern="^KG-[0-9]{4,18}$", examples=["KG-0001"])
    date = string("开柜业务日期 YYYY-MM-DD，允许历史、未来和跨年。", format="date")
    clock = string("业务时分 HH:MM，必须在 09:30–15:00 内（含端点）。", pattern="^([01][0-9]|2[0-3]):[0-5][0-9]$", examples=["09:30"])
    flags = {
        k: {"type": "boolean", "description": v}
        for k, v in {
            "active": "账号启用。停用收回会话，保留历次单据。",
            "approve": "可被其他发起人选为唯一审批人。",
            "device": "可被指派办理本单实物事项，并拥有独立的“设备柜门映射”页面维护全员设备柜号与人员的一对一映射关系。",
            "admin": "系统后台管理、授权、账号设密、柜门映射维护、代填管理及全量台账导出与手机柜核对。",
            "roster": "可维护普通申请人资料，并可维护全员设备柜门与人员的一对一映射关系。",
            "ledger": "可查询与导出已同意台账、批量打包 PDF/Word 审批表及使用手机柜核对。",
        }.items()
    }
    person = {
        "id": idfield,
        "name": string("显示姓名", minLength=1, maxLength=80),
        "dept": string("所属部门", minLength=1, maxLength=80),
        "floor": string("默认保管柜楼层（如 7、8，无固定柜为空）", maxLength=64, default=""),
        "door": string("默认柜门号码（3位补零或原柜号，如 001、018）", maxLength=64, default=""),
        "cabinetDoor": string("带楼层前缀的完整设备柜门号（如 7-001，一人一柜全局唯一，未绑定为空）", maxLength=130, default=""),
        "cabinetCode": string("手机柜硬件用户编号（如 001349947，选填）", maxLength=64, default=""),
        **flags,
    }
    operson = {k: v for k, v in person.items() if k != "id"}
    reasons = ["同业来访", "客户接待", "会议使用", "外出办事", "其他"]
    door_item = obj(
        {
            "floor": string("该柜门所在楼层，如 7 或 8", minLength=1, maxLength=64),
            "door": string("柜门号码，文本保留前导零，如 001、018", minLength=1, maxLength=64),
            "code": string("带楼层前缀的标准柜门标识，如 7-001", minLength=1, maxLength=130),
        },
        ["floor", "door"],
    )
    create = {
        "users": arr(idfield, minItems=1, maxItems=100, uniqueItems=True, description="表内申请人，有序且不可重复；多人共用本单的日期与时段，支持跨楼层合单。"),
        "approver": {**idfield, "description": "唯一有效审批人，必须不同于实际发起账号。"},
        "handler": {**idfield, "description": "本单设备经办人，须有有效 device 资格。"},
        "start": {**date, "description": "开柜开始日，亦为申请日期。"},
        "end": {**date, "description": "开柜结束日，不能早于 start；单日填同一日期。"},
        "take": {**clock, "description": clock["description"] + " 计划领取。"},
        "back": {**clock, "description": clock["description"] + " 计划归还。"},
        "floor": string("保管柜楼层（单楼层如 7，跨楼层汇总如 7-8）", maxLength=64),
        "door": string("单个柜门号码（与 doors / doorItems 三选一）", minLength=1, maxLength=64),
        "doors": arr(string("同层单个柜门号；保留前导零", minLength=1, maxLength=64), minItems=1, maxItems=100, description="同层多柜门数组。"),
        "doorItems": arr(door_item, minItems=1, maxItems=100, description="支持跨楼层合单的柜门明细数组 [{floor, door}]。"),
        "reason": string("申请原因", enum=reasons),
        "note": string("仅“其他”可提交非空说明。", maxLength=1000, default=""),
    }
    order = {
        **create,
        "floors": arr(string("涉及楼层"), description="按出现顺序去重的楼层数组，如 ['7','8']。"),
        "doorItems": arr(door_item, description="有序柜门及所属楼层列表。"),
        "doors": arr(string("展示柜门项（统一携带楼层前缀）"), description="统一携带楼层前缀，如 ['7-001','7-002'] 或跨层 ['7-001','8-002']。"),
        "door": string("用于展示的全部柜门（携带楼层前缀），以顿号分隔，如 7-001、7-002。"),
        "doorCountMismatch": {"type": "boolean", "description": "兼容字段；一人一柜强校验下新单恒为 false。"},
        "isProxy": {"type": "boolean", "description": "是否为代填或多人合单。"},
        "id": oid,
        "by": {**idfield, "description": "从服务端认证会话确定的实际发起账号。"},
        "byName": string("发起时姓名快照"),
        "applicantNames": arr(string("与 users 次序一致的姓名快照")),
        "approverName": string("审批人姓名快照"),
        "handlerName": string("本单当前指派的姓名快照"),
        "status": string("业务状态", enum=STATUSES),
        "reject": string("驳回意见，其余为空"),
        "closedBy": string("实际完成登记人账号，未发生实物完成时为空"),
        "closedByName": string("实物完成经办人的姓名快照"),
        "version": {"type": "integer", "minimum": 1, "description": "单据版本。写动作回传当前值。"},
        "summaryOnly": {"type": "boolean", "description": "兼容字段，恒为 false（发起人与表内申请人均可查看完整详情）。"},
    }
    view = string("工作区，服务端依当前身份和单据关系授权。", enum=ALL_VIEWS)
    filters = {
        "q": string("当前视图可见的申请号、人员、原因或柜位关键字，模糊匹配。", maxLength=128),
        "person": {**idfield, "description": "表内申请人账号，精确匹配。"},
        "floor": string("楼层过滤（如 7，可命中单层 7 及跨层 7-8）", maxLength=64),
        "door": string("柜门过滤（如 018 或 7楼018）", maxLength=64),
        "from": {**date, "description": "开柜日期区间下界（含，按起止区间交集匹配）。"},
        "to": {**date, "description": "开柜日期区间上界（含，按起止区间交集匹配）。"},
        "status": string("精确状态，done 合并 auto 与 returned。", enum=STATUSES + ["done"]),
    }
    version = order["version"]
    acts = {
        "approve": "指定审批人同意，自动件直接办结，人工件进入待归还。",
        "reject": "指定审批人驳回，必须带 note。",
        "withdraw": "发起人在待审时取回并删除。",
        "return": "当前设备经办人对手工单最终归还确认一次。",
        "delete": "删除驳回件，由发起人或后台管理员操作。",
        "reassign": "发起人或后台管理员对同意件显式更换单上经办人，必须带 handler。",
    }
    variants = []
    for action, desc in acts.items():
        p = {"action": string(desc, const=action), "version": version}
        if action == "reject":
            p["note"] = string("非空驳回意见", minLength=1, maxLength=1000)
        if action == "reassign":
            p["handler"] = create["handler"]
        variants.append(obj(p, p.keys(), additional=False))

    reconcile_file = obj(
        {
            "name": string("上传文件名，如 7楼手机柜记录.xlsx"),
            "floor": string("可选归属楼层，如 7 或 8", default=""),
            "contentBase64": string("文件原始字节的 Base64 编码（支持 .xlsx / .csv / 文本或XML型 .xls）"),
        },
        ["name", "contentBase64"],
    )
    reconcile_req = obj(
        {
            "files": arr(reconcile_file, minItems=1, maxItems=20),
            "from": string("可选核对起始日期 YYYY-MM-DD", default=""),
            "to": string("可选核对结束日期 YYYY-MM-DD", default=""),
            "includeRoster": {"type": "boolean", "default": False, "description": "是否纳入已绑柜门但当日无硬件刷脸记录的启用人员"},
            "verdict": string("导出时可选按结论过滤", enum=["", "missing", "covered", "normal"], default=""),
        },
        ["files"],
    )
    reconcile_res = obj(
        {
            "counts": obj({"total": {"type": "integer"}, "missing": {"type": "integer"}, "covered": {"type": "integer"}, "normal": {"type": "integer"}}, ["total", "missing", "covered", "normal"]),
            "dates": arr(date),
            "files": arr(obj({"name": string("文件名"), "floor": string("楼层"), "records": {"type": "integer"}}, ["name", "floor", "records"])),
            "parsedEvents": {"type": "integer"},
            "adminAuthCount": {"type": "integer"},
            "skippedRows": {"type": "integer"},
            "items": arr({"type": "object"}),
        },
        ["counts", "dates", "files", "parsedEvents", "adminAuthCount", "items"],
    )

    schemas = {
        "AccountId": idfield,
        "OrderId": oid,
        "DoorItem": door_item,
        "View": view,
        "Filters": obj(filters),
        "Person": obj(person, ["id", "name", "dept", "floor", "door", "cabinetDoor", "cabinetCode", *flags]),
        "CreatePerson": obj(person, ["id", "name", "dept"]),
        "UpdatePerson": {**obj(operson), "minProperties": 1},
        "CabinetMappingEntry": obj(
            {
                "id": idfield,
                "floor": string("所属楼层，如 7 或 8；解绑时可为空", maxLength=64, default=""),
                "door": string("柜门号码，如 001；解绑时传空串", maxLength=64, default=""),
                "cabinetDoor": string("可选直接传入带楼层的柜门号如 7-001（传空串表示解绑）", maxLength=130),
                "cabinetCode": string("可选智能柜硬件用户编号", maxLength=64),
            },
            ["id"],
        ),
        "CabinetMappingsRequest": obj(
            {"mappings": arr(ref("CabinetMappingEntry"), minItems=1, maxItems=500)},
            ["mappings"],
        ),
        "CabinetMappingsResult": obj(
            {
                "items": arr(ref("Person")),
                "summary": obj(
                    {
                        "totalActive": {"type": "integer"},
                        "mappedCount": {"type": "integer"},
                        "unmappedCount": {"type": "integer"},
                        "floors": arr(string("楼层")),
                    },
                    ["totalActive", "mappedCount", "unmappedCount", "floors"],
                ),
            },
            ["items", "summary"],
        ),
        "CreateOrder": obj(create, ["users", "approver", "handler", "start", "end", "take", "back", "reason"]),
        "Order": obj(order, [k for k in order if k not in ("door", "doors", "doorItems")]),
        "Action": {"oneOf": variants},
        "Version": version,
        "Message": obj(
            {
                "id": string("消息号", pattern=r"^N[1-9][0-9]*$"),
                "orderId": oid,
                "text": string("程序内消息正文"),
                "pendingApproval": {"type": "boolean", "description": "当前消息对应本人仍待审批的单据"},
                "read": {"type": "boolean"},
                "view": {"type": ["string", "null"], "enum": [*ALL_VIEWS, None], "description": "消息链接的工作区；null 表示纯提示。"},
            },
            ["id", "orderId", "text", "read", "view", "pendingApproval"],
        ),
        "Session": obj({"user": ref("Person"), "csrf": string("会话 CSRF 令牌，写请求放在 X-CSRF-Token 中。")}, ["user", "csrf"]),
        "Login": obj({"id": idfield, "password": string("密码", writeOnly=True, format="password", maxLength=128)}, ["id", "password"]),
        "Password": obj({"currentPassword": string("现有密码", writeOnly=True, format="password"), "newPassword": credential("新密码")}, ["currentPassword", "newPassword"]),
        "ResetPassword": obj({"newPassword": credential("初始或重设的密码")}, ["newPassword"]),
        "OrderPage": obj(
            {
                "items": arr(ref("Order")),
                "total": {"type": "integer", "minimum": 0},
                "page": {"type": "integer", "minimum": 1},
                "size": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            ["items", "total", "page", "size"],
        ),
        "ExportLedger": obj({"filters": ref("Filters")}),
        "ExportPapers": obj(
            {
                "view": view,
                "ids": arr(oid, minItems=1, maxItems=200, uniqueItems=True),
                "format": string("导出审批单文件格式：pdf（支持单份 PDF 或批量 PDF 压缩包）或 docx（Word）", enum=["pdf", "docx"], default="docx"),
            },
            ["view", "ids"],
        ),
        "ReconcileRequest": reconcile_req,
        "ReconcileResult": reconcile_res,
        "Error": obj({"error": obj({"code": string("机器可读错误码"), "message": string("中文说明"), "field": string("可选字段名")}, ["code", "message"])}, ["error"]),
    }
    return schemas, filters


def specification():
    schemas, filters = descriptions()
    spec = {
        "openapi": "3.1.0",
        "info": {
            "title": "工银理财手机开柜审批 API",
            "version": "1.4.0",
            "description": "内网同源 JSON API。支持人员柜位绑定、跨楼层合单（7-8）、PDF/Word 审批单批量导出及手机柜存取记录防漏提核对。",
        },
        "servers": [{"url": "/"}],
        "paths": {},
        "components": {
            "schemas": schemas,
            "securitySchemes": {
                "sessionCookie": {"type": "apiKey", "in": "cookie", "name": "cabinet_session"},
                "csrfHeader": {"type": "apiKey", "in": "header", "name": "X-CSRF-Token"},
            },
        },
    }
    null = {"type": "null"}

    def query(name, schema, required=False):
        return {"name": name, "in": "query", "required": required, "schema": schema}

    def add(method, route, op, tag, title, desc, out=null, *, body=None, params=(), public=False, key=False, created=False, binary=(), raw=False, example=None):
        write = method in ("post", "patch")
        parameters = list(params)
        for name in re.findall(r"\{(\w+)\}", route):
            shape = ref("AccountId") if "/people/" in route else ref("OrderId") if "/orders/" in route else string("消息号")
            parameters.append({"name": name, "in": "path", "required": True, "schema": shape})
        if key:
            parameters.append(
                {
                    "name": "Idempotency-Key",
                    "in": "header",
                    "required": False,
                    "schema": string("可选幂等键；同一写入在断线重试时复用可防重放。", pattern=r"^[A-Za-z0-9._:-]{1,128}$"),
                }
            )
        security = [] if public else [{"sessionCookie": [], "csrfHeader": []}] if write else [{"sessionCookie": []}]
        content = {t: {"schema": {"type": "string", "format": "binary"}} for t in binary} if binary else {"application/json": {"schema": out if raw else data(out)}}
        headers = {}
        if binary:
            headers["Content-Disposition"] = {"description": "attachment，UTF-8 文件名见 filename*。", "schema": {"type": "string"}}
        if key:
            headers["Idempotent-Replay"] = {"description": "同请求重放时为 true。", "schema": {"type": "string"}}
        if op in ("login", "logout", "changePassword"):
            headers["Set-Cookie"] = {"description": "设置或撤销 HttpOnly 会话。", "schema": {"type": "string"}}
        responses = {"201" if created else "200": {"description": "成功", "content": content}}
        if headers:
            next(iter(responses.values()))["headers"] = headers
        for n, msg in [
            (400, "请求或字段错误"),
            (401, "登录失败或会话失效"),
            (403, "权限/来源/CSRF 错误"),
            (404, "不存在或当前不可见"),
            (409, "状态、版本或请求号冲突"),
            (413, "请求体过大"),
            (415, "正文类型错误"),
            (422, "密码复杂度或账号格式未通过校验"),
            (429, "连续登录失败次数过多"),
            (503, "数据库或服务不可用"),
        ]:
            responses[str(n)] = {"description": msg, "content": {"application/json": {"schema": ref("Error")}}}
        opobj = {"operationId": op, "tags": [tag], "summary": title, "description": desc, "security": security, "parameters": parameters, "responses": responses}
        if body is not None:
            media = {"schema": body}
            if example is not None:
                media["example"] = example
            opobj["requestBody"] = {"required": True, "content": {"application/json": media}}
        spec["paths"].setdefault(route, {})[method] = opobj

    add("get", "/health", "health", "运行", "存活检查", "可匿名。仅表示进程可响应。", obj({"status": {"const": "ok"}}, ["status"]), public=True)
    add("get", "/ready", "ready", "运行", "就绪检查", "可匿名。重新打开数据库并核对结构版本。", obj({"status": {"const": "ready"}, "schemaVersion": {"const": 4}}, ["status", "schemaVersion"]), public=True)
    add("get", PREFIX + "/openapi.json", "openapi", "运行", "OpenAPI 原文", "下载本机接口定义，原始 JSON 无 data 包裹。", {"type": "object"}, public=True, raw=True)
    add("post", PREFIX + "/login", "login", "身份", "登录", "使用本地账号建立 8 小时会话，返回用户资料及 CSRF。", ref("Session"), public=True, body=ref("Login"))
    add("get", PREFIX + "/session", "getSession", "身份", "读取当前会话", "每次读取当前账号的有效资格与默认柜位配置。", ref("Session"))
    add("post", PREFIX + "/logout", "logout", "身份", "注销", "撤销当前会话。", body=obj({}))
    add("post", PREFIX + "/password", "changePassword", "身份", "修改自己的密码", "校验旧密码与新密码复杂度，成功后该账号的全部会话失效。", body=ref("Password"))
    add("get", PREFIX + "/people", "getPeople", "人员", "人员目录", "已登录可读，返回选人、柜位自动带出及显示所需的公开资料。", arr(ref("Person")))
    add("post", PREFIX + "/people", "createPerson", "人员", "新增人员", "admin、roster 或 device 可操作；非管理员只能新建普通申请人并配置柜位。", ref("Person"), body=ref("CreatePerson"), created=True)
    add("patch", PREFIX + "/people/{id}", "updatePerson", "人员", "更新资料、柜位绑定、资格或停用", "admin 可全面维护；roster 与 device 可维护普通申请人及全员手机柜楼层、柜门与编号。", ref("Person"), body=ref("UpdatePerson"))
    add("post", PREFIX + "/people/{id}/password", "resetPassword", "人员", "管理员设置密码", "仅 admin。校验复杂度后撤销目标账号的全部会话。", body=ref("ResetPassword"))
    add("get", PREFIX + "/cabinets", "listCabinets", "柜门映射", "查询设备柜门与人员一对一映射列表", "admin、device（设备管理员）或 roster 可访问，返回全员柜门映射及统计汇总。", ref("CabinetMappingsResult"))
    add("post", PREFIX + "/cabinets", "saveCabinets", "柜门映射", "维护设备柜门与人员一对一映射（支持批量与互换）", "admin、device（设备管理员）或 roster 可操作。强制一个设备柜号仅对应一名在岗人员，支持双人互换柜门原子保存。", ref("CabinetMappingsResult"), body=ref("CabinetMappingsRequest"))
    query_args = [
        query("view", ref("View"), True),
        query("page", {"type": "integer", "minimum": 1, "maximum": 99999999, "default": 1}),
        query("size", {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}),
    ]
    add("get", PREFIX + "/orders", "listOrders", "申请", "分工作区查询", "mine 展示本人发起或表内包含本人的完整单据；ledger 按开柜起日、取时、还时及流水排序。", ref("OrderPage"), params=query_args + [query(k, v) for k, v in filters.items()])
    add(
        "post",
        PREFIX + "/orders",
        "createOrder",
        "申请",
        "提交申请",
        "支持单楼层与跨楼层（doorItems）合单；若未显式传柜门则自动按所选申请人绑定柜位带出。",
        {"anyOf": [ref("Order"), null]},
        body=ref("CreateOrder"),
        key=True,
        created=True,
        example={"users": ["zhangzihan", "liwenjing"], "approver": "wangzhipeng", "handler": "sunxiaomei", "start": "2026-12-04", "end": "2026-12-04", "take": "09:30", "back": "11:30", "doorItems": [{"floor": "7", "door": "019"}, {"floor": "8", "door": "007"}], "reason": "会议使用"},
    )
    add("get", PREFIX + "/orders/{id}", "getOrder", "申请", "查看单据详情", "按 view 和单据关系重新授权，发起人及表内申请人均可查看完整详情。", ref("Order"), params=[query("view", ref("View"), True)])
    add("post", PREFIX + "/orders/{id}/actions", "actOrder", "申请", "执行单据动作", "六选一。必须携带最新正整数 version。", {"anyOf": [ref("Order"), null]}, body=ref("Action"), key=True, example={"action": "approve", "version": 1})
    add("get", PREFIX + "/messages", "getMessages", "消息", "程序内收件箱", "只返回属于当前账号并符合角色/单据关系的收件记录。", arr(ref("Message")))
    add("post", PREFIX + "/messages/{id}/read", "readMessage", "消息", "标记已读", "仅当前合法收件人可处理。", ref("Message"), body=obj({}))
    add("get", PREFIX + "/exports/headers", "exportHeaders", "导出", "读取九列表头", "admin、ledger 或 device 可读取九列标准表头。", arr({"type": "string"}, minItems=9, maxItems=9))
    add(
        "post",
        PREFIX + "/exports/ledger",
        "exportLedger",
        "导出",
        "导出同意件 Excel",
        "admin、ledger 或 device 可导出全部或按条件筛选的已审批同意申请（auto、manual、returned）。",
        body=ref("ExportLedger"),
        binary=["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
        example={"filters": {"from": "2026-11-19", "to": "2026-12-19"}},
    )
    add(
        "post",
        PREFIX + "/exports/paper-selection",
        "paperSelection",
        "导出",
        "计算筛选范围内全部已同意可制单记录",
        "返回当前筛选范围内全部已审批同意记录（auto、manual、returned），不含待审批或已驳回数据。",
        obj({"matched": {"type": "integer"}, "printable": {"type": "integer"}, "pendingReturn": {"type": "integer"}, "ids": arr(ref("OrderId"))}, ["matched", "printable", "pendingReturn", "ids"]),
        body=obj({"view": string("台账视图", const="ledger"), "filters": ref("Filters")}, ["view"]),
    )
    cfg = obj({"enabled": {"type": "boolean"}, "background": {"type": "boolean"}, "publicKey": string("VAPID P-256 公钥（base64url）")}, ["enabled", "background", "publicKey"])
    add("get", PREFIX + "/push/config", "pushConfig", "消息", "桌面通知配置", "当前有效审批人获取本会话设备状态及公开订阅密钥。", cfg)
    add("post", PREFIX + "/push/subscribe", "pushSubscribe", "消息", "登记本机通知", "需要用户授予浏览器通知权限。", obj({"enabled": {"type": "boolean"}, "background": {"type": "boolean"}}, ["enabled", "background"]), body=obj({"endpoint": {"type": ["string", "null"]}, "renew": {"type": "boolean", "default": False}}, ["endpoint"]))
    add("post", PREFIX + "/push/unsubscribe", "pushUnsubscribe", "消息", "停用本机通知", "解绑当前登录会话的设备。", body=obj({}))
    add("post", PREFIX + "/push/pending", "pushPending", "消息", "领取本设备待通知事项", "服务端重新校验收件人、当前会话和待审批状态。", obj({"items": arr(obj({"id": string("消息编号"), "orderId": ref("OrderId")}, ["id", "orderId"]))}, ["items"]), body=obj({}))
    add("post", PREFIX + "/push/ack", "pushAck", "消息", "确认本设备已提示", "与消息已读、单据审批分别记录。", body=obj({"ids": arr(string("消息编号"))}, ["ids"]))
    add(
        "post",
        PREFIX + "/exports/papers",
        "exportPapers",
        "导出",
        "下载审批表或批量压缩包（PDF / Word）",
        "仅限已审批同意记录（auto、manual、returned）。支持 format='pdf' 或 'docx'，单笔直接下载 PDF/DOCX，多笔自动打包 ZIP（每卷最多 200 份），含放大版“已审批”水印。",
        body=ref("ExportPapers"),
        binary=["application/pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/zip"],
        example={"view": "ledger", "ids": ["KG-0001", "KG-0002"], "format": "pdf"},
    )
    add(
        "post",
        PREFIX + "/reconcile/analyze",
        "reconcileAnalyze",
        "手机柜核对",
        "解析手机柜记录并与线上已批单比对",
        "admin、ledger 或 device 可调用。按每日每人“存≥2次、取≥2次”及 09:30–11:30、13:30–15:00 管制时段操作比对线上已同意审批单，输出疑似漏提明细。",
        ref("ReconcileResult"),
        body=ref("ReconcileRequest"),
    )
    add(
        "post",
        PREFIX + "/reconcile/export",
        "reconcileExport",
        "手机柜核对",
        "导出手机柜记录核对报告 Excel",
        "admin、ledger 或 device 可调用，将核对明细导出为标准 .xlsx 报表。",
        body=ref("ReconcileRequest"),
        binary=["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
    )
    return spec


def html_doc(spec):
    e = html.escape

    def pretty(v):
        return "<pre>" + e(json.dumps(v, ensure_ascii=False, indent=2)) + "</pre>"

    def typ(v):
        if "$ref" in v:
            k = v["$ref"].split("/")[-1]
            return f'<a href="#schema-{e(k)}">{e(k)}</a>'
        if "anyOf" in v:
            return " / ".join(typ(a) for a in v["anyOf"])
        if "oneOf" in v:
            return "按 action 选择一种结构"
        if v.get("type") == "array":
            return "数组[" + typ(v["items"]) + "]"
        return e(str(v.get("type", "object")))

    def fields(v):
        if "$ref" in v:
            v = spec["components"]["schemas"][v["$ref"].split("/")[-1]]
        if "oneOf" in v and "properties" not in v:
            return "".join("<h4>" + e(c["properties"]["action"]["const"]) + "</h4>" + fields(c) for c in v["oneOf"])
        if "properties" not in v:
            return typ(v)
        trs = []
        for k, f in v["properties"].items():
            details = [str(f.get("description", ""))]
            for constraint, label in (
                ("enum", "可选"),
                ("const", "固定"),
                ("maxLength", "最大字符数"),
                ("minItems", "至少"),
                ("maxItems", "最多"),
                ("minimum", "最小值"),
                ("maximum", "最大值"),
                ("pattern", "格式"),
            ):
                if constraint in f:
                    value = f[constraint]
                    details.append(label + " " + (" / ".join(map(str, value)) if isinstance(value, list) else str(value)))
            trs.append(
                "<tr><td><code>"
                + e(k)
                + "</code></td><td>"
                + typ(f)
                + "</td><td>"
                + ("必填" if k in v.get("required", []) else "可选")
                + "</td><td>"
                + e("　".join(filter(None, details)))
                + "</td></tr>"
            )
        if not trs:
            return "<p>发送空的 JSON 对象 <code>{}</code>。</p>"
        return "<table><tr><th>字段</th><th>类型</th><th>必填性</th><th>含义与校验</th></tr>" + "".join(trs) + "</table>"

    nav = []
    sections = []
    for route, methods in spec["paths"].items():
        for m, op in methods.items():
            nav.append(f'<a href="#{op["operationId"]}">{e(op["summary"])}</a>')
            body = op.get("requestBody", {}).get("content", {}).get("application/json", {})
            sec = f'<section id="{op["operationId"]}"><h3>{e(op["summary"])}</h3><code>{m.upper()} {e(route)}</code><p>{e(op["description"])}</p>'
            if op["parameters"]:
                sec += "<h4>参数</h4><table><tr><th>字段</th><th>位置</th><th>必填性</th><th>类型与约束</th></tr>"
                for par in op["parameters"]:
                    shape = par["schema"]
                    sec += (
                        "<tr><td><code>"
                        + e(par["name"])
                        + "</code></td><td>"
                        + e(par["in"])
                        + "</td><td>"
                        + ("必填" if par.get("required") else "可选")
                        + "</td><td>"
                        + typ(shape)
                        + "　"
                        + e(shape.get("description", ""))
                        + "</td></tr>"
                    )
                sec += "</table>"
            if body:
                sec += "<h4>请求体</h4>" + fields(body["schema"])
                if "example" in body:
                    sec += "<h4>示例</h4>" + pretty(body["example"])
            success = op["responses"].get("200") or op["responses"]["201"]
            if "application/json" in success["content"]:
                shape = success["content"]["application/json"]["schema"]
                sec += "<h4>成功响应</h4>" + ("data → " + typ(shape["properties"]["data"]) if "properties" in shape and "data" in shape["properties"] else typ(shape))
            else:
                sec += "<h4>成功响应</h4><p>下载文件（二进制）</p>" + pretty(list(success["content"]))
            sections.append(sec + "</section>")
    schemas = "".join('<section id="schema-' + e(k) + '"><h3>' + e(k) + "</h3>" + fields(v) + "</section>" for k, v in spec["components"]["schemas"].items())
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>开柜审批 API 对接规范</title>\n'
        "<style>body{margin:auto;max-width:1080px;padding:28px;font:15px/1.65 system-ui,sans-serif;color:#172638;background:#f7f9fc}a{color:#2258ad}nav{display:flex;flex-wrap:wrap;gap:6px 17px}section{border-top:1px solid #dce4ec;padding:14px 0}pre{max-height:25em;overflow:auto;background:#eef3f9;padding:12px;border-radius:8px}code{color:#1d4e99}table{width:100%;border-collapse:collapse;text-align:left;background:#fff}td,th{padding:7px 10px;border:1px solid #dce4ec}th{background:#f0f5fb}h4{margin-bottom:4px}</style>\n"
        '<h1>手机开柜审批 API 对接规范 1.4.0</h1><p><a href="openapi.json">OpenAPI 3.1 JSON</a>　<a href="#schemas">字段模型及动作定义</a>　<a href="database.html">数据库字段字典</a>　<!--WORKSPACE_LINK--></p>\n'
        "<p>JSON 成功包为 data，异常包为 error（code、message、可选 field）。登录后由浏览器携带会话 Cookie，写操作带 X-CSRF-Token；可选携带 Idempotency-Key 实现断线重试幂等。下载接口直接返回二进制（PDF / DOCX / XLSX / ZIP）。</p><nav>"
        + "".join(nav)
        + "</nav>"
        + "".join(sections)
        + '<h2 id="schemas">字段模型</h2>'
        + schemas
        + "</html>"
    )


def database_doc():
    ddl = (ROOT / "cabinet/schema.sql").read_text(encoding="utf-8") + "\n" + (ROOT / "cabinet/push_schema.sql").read_text(encoding="utf-8")
    markdown = (ROOT / "docs/数据库设计.md").read_text(encoding="utf-8")

    def inline(s):
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
        return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(s))

    rendered = []
    inside_table = False
    diagram = False
    for line in markdown.splitlines():
        if line.startswith("```"):
            diagram = not diagram
            continue
        if diagram:
            continue
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(re.fullmatch("[-: ]+", c) for c in cells):
                continue
            tag = "td" if inside_table else "th"
            if not inside_table:
                rendered.append("<table>")
                inside_table = True
            rendered.append("<tr>" + "".join(f"<{tag}>{inline(c)}</{tag}>" for c in cells) + "</tr>")
            continue
        if inside_table:
            rendered.append("</table>")
            inside_table = False
        if line.startswith("# "):
            rendered.append("<h1>" + inline(line[2:]) + "</h1>")
        elif line.startswith("## "):
            rendered.append("<h2>" + inline(line[3:]) + "</h2>")
        elif line:
            rendered.append("<p>" + inline(line) + "</p>")
        if line == "## 表关系":
            with closing(sqlite3.connect(":memory:")) as db:
                db.executescript(ddl)
                edges = []
                for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
                    for fk in db.execute(f"PRAGMA foreign_key_list({name})"):
                        edges.append("<tr><td>" + name + "." + fk[3] + "</td><td>" + fk[2] + "." + fk[4] + "</td><td>" + fk[6] + "</td></tr>")
            rendered.append("<table><tr><th>引用列</th><th>父表列</th><th>删除规则</th></tr>" + "".join(edges) + "</table>")
    if inside_table:
        rendered.append("</table>")
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>手机开柜审批数据库字典</title>\n'
        '<style>body{max-width:1080px;margin:auto;padding:28px;font:15px/1.65 system-ui,sans-serif;color:#172638;background:#f7f9fc}a,code{color:#1d4e99}table{width:100%;border-collapse:collapse;text-align:left;background:#fff}td,th{border:1px solid #dce4ec;padding:7px 10px}th,pre{background:#eef3f9}pre{overflow:auto;padding:16px;border-radius:8px}</style><a href="api-doc.html">API 对接规范</a>　<a href="#ddl">完整建库 SQL</a>'
        + "".join(rendered)
        + '<h2 id="ddl">完整建库 SQL</h2><pre>'
        + html.escape(ddl)
        + "</pre></html>"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    spec = specification()
    for name, content in [
        ("openapi.json", json.dumps(spec, ensure_ascii=False, indent=2) + "\n"),
        ("api-doc.html", html_doc(spec)),
        ("database.html", database_doc()),
    ]:
        path = ROOT / "docs" / name
        if args.check:
            if path.read_text(encoding="utf-8") != content:
                raise SystemExit(f"Outdated: {path}")
        else:
            path.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()
