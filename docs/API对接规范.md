# 手机开柜审批 API 对接规范 1.4.0

服务启动后打开 `/api-doc` 可离线浏览每个接口及字段定义。`GET /api/v1/openapi.json` 返回可导入接口工具的 OpenAPI 3.1 契约。离线文件见 [API 文档](api-doc.html)和[机器可读契约](openapi.json)。[数据库设计](数据库设计.md)和[建库 SQL](../cabinet/schema.sql)使用同一业务字段。

## 通信与会话

基础路径为 `/api/v1`，请求和响应使用 UTF-8；普通成功响应为 `{"data": ...}`，失败为 `{"error":{"code":"…","message":"…","field":"…"}}`，field 只在能定位到字段时出现。建单和新增人员成功返回 HTTP 201，其余成功返回 200。文件下载成功直接返回附件，下载失败按同一错误结构返回 JSON。

登录请求提交 JSON 的 `id` 和 `password`。服务器返回人员信息及 `csrf`，设置 `cabinet_session` 随机会话 Cookie，属性为 `HttpOnly; SameSite=Strict; Path=/`。使用 `--mount-path /phonelocker` 时，基础路径为 `/phonelocker/api/v1`，会话名为 `cabinet_session_phonelocker`，Cookie 路径为 `/phonelocker/`。在线 OpenAPI 的 servers 和会话定义随挂载路径生成。会话最长八小时，TLS 模式加 `Secure`。前端将 CSRF 留在当前页面内存，之后的 POST、PATCH 请求都带 `X-CSRF-Token`。GET 可一并携带此头以识别其他标签已切换账号的情况。停用或重设密码后旧会话立即失效。

| 方法与路径（省略基础路径） | 请求 | 成功结果 |
| --- | --- | --- |
| POST /login | id、password | user、csrf 及 Cookie |
| GET /session | 当前会话 | 当前 user 与 csrf |
| POST /logout | 空 JSON 对象 | null，撤销会话 |
| POST /password | currentPassword、newPassword | null，撤销该人的全部会话 |
| GET /people | 已登录 | 人员数组；不含口令校验串 |
| POST /people | id、name、dept，可选布尔资格 | 新人员对象。由 admin 或获授权的 roster 操作 |
| PATCH /people/{id} | 至少一个可变字段，不接受 id | 更新后的人员对象；停用留史 |
| POST /people/{id}/password | newPassword | null，仅 admin 可设置初始密码或重设密码 |
| GET /cabinets | `admin`、`device` 或 `roster` 资格 | 返回全部在岗人员设备柜门 1 对 1 映射列表及统计汇总（`items`、`summary`） |
| POST /cabinets | `mappings` 数组（支持 `cabinetDoor: "7-001"` 或 `floor`+`door` 及 `cabinetCode`） | 事务内批量校验一人一柜唯一性（支持双人原子互换）并保存，冲突返回 409 `CABINET_OCCUPIED` |
| GET /orders | 必须有 view；可带筛选、page、size | items、total、page、size。总数先按记录关系授权 |
| GET /orders/{id} | 必须有 view | 重新鉴权后的整单详情（含发起人本人或代填单完整明细） |
| POST /orders | 下表中的创建字段 | 创建的整单对象 |
| POST /orders/{id}/actions | action、version 和对应附加字段 | 可见记录或 null（撤回/删除成功） |
| GET /messages | 当前会话 | 本人目前仍有权接收的程序内消息 |
| POST /messages/{id}/read | 空 JSON 对象 | read=true 的消息 |
| GET /exports/headers | 平台管理员或台账授权人员（`admin` 或 `ledger`） | 原文规定的九个表头，其他人员返回 403 `FORBIDDEN` |
| POST /exports/ledger | `{}` 或 `{"filters":{}}` 导出全部，或传 `{"filters":{"from":"2026-11-19","to":"2026-11-27"}}` 按区间重叠导出 | `admin` 或 `ledger` 可下载九列 XLSX；其他角色返回 403 `FORBIDDEN` |
| POST /exports/paper-selection | view=ledger，filters 为当前台账过滤条件 | 返回 matched、printable、pendingReturn、ids；全部已审批同意件（`auto`、`manual`、`returned`）均可制单 |
| POST /exports/papers | view、ids（1–200 个互异申请号）、format（`pdf` 或 `docx`，默认 `docx`） | 单笔返回 PDF 或 DOCX；多笔返回 ZIP（每笔一个 PDF 或 DOCX）。混入不可见或非已审批同意件时整批返回 409 |
| POST /reconcile/analyze | files（1–20 个智能柜导出文件 Base64）、from、to、includeRoster | `admin` 或 `ledger` 可调用，返回每日每人比对结果、统计汇总与解析提示 |
| POST /reconcile/export | 同 `/reconcile/analyze` | `admin` 或 `ledger` 可调用，直接下载 13 列《手机柜核对报告》XLSX |

## 人员、单据与消息字段

| 字段 | 类型和用途 |
| --- | --- |
| 人员 id、name、dept、floor、door、cabinetDoor、cabinetCode | 稳定账号 1–64 位，首字符英文或数字，其余可含 `._@-`。姓名、部门各 1–80 字；可选绑定保管柜楼层（`floor`）、3 位柜门号（`door`，如 `001`）、组合柜门号（`cabinetDoor`，如 `7-001`）与智能柜用户编号（`cabinetCode`）。启用人员中 `(floor, door)` 严格 1 对 1 唯一。 |
| active、approve、device、admin、roster、ledger | JSON 布尔值。依次表示启用、审批候选、设备经办、后台管理、普通申请人名单维护、全量同意件台账查询。资格可兼任。新人员默认启用，其余资格默认关闭。 |
| users | 创建必填。1–100 个有效表内申请人 ID，按显示顺序传入，不得重复。多人共用同一组开柜日期范围及取还时分。 |
| approver、handler | 各传一个有效账号字符串。审批人须具 approve 且与实际发起人不同；设备经办人须具 device。 |
| start、end | 开柜业务起止日，格式 YYYY-MM-DD。单日两值相同，结束日期不得早于起日。可填过去或未来，跨日至下一年也可受理。 |
| take、back | 最终申报时分，格式 HH:MM；两端均在 09:30–15:00 内，且无论单日或跨日归还时间均须严格晚于领取时间（`back > take`）。多人合单强制共用同一组起止日期与取还时段。两者与标准档完全匹配时免交存。 |
| floor、door / doors / doorItems | 支持同层多柜与跨楼层多人合并，严格遵守一人一柜（`len(doors) == len(users)` 且互异）。可传 `door`（支持逗号/顿号拆分如 `"1, 2, 3"`）、`doors` 或结构化 `doorItems`（`[{"floor":"7","door":"002"}]`），已绑柜人员自动推导并校验其绑定柜门，不得占用他人绑定柜门或同时段他人已提单柜门。单层 `floor` 形如 `"7"`、跨层汇总为 `"7-8"`；所有柜门统一输出楼层前缀格式 `"7-001"`、`"7-001、7-002"` 或跨层 `"7-002、8-005"`。 |
| reason、note | 原因取同业来访、客户接待、会议使用、外出办事、其他。只有“其他”允许非空补充说明，最多 1000 字。 |
| id、by、status、version | 由服务端返回。申请号形如 KG-0001，by 是登录发起人，version 从 1 递增。客户端不得传发起账号、预设状态或提交系统时间。 |
| byName、applicantNames、approverName、handlerName | 对应记录中的姓名快照，applicantNames 与 users 次序一致。人员改名不会导致旧纸单重打时姓名漂移。 |
| reject、closedBy、closedByName、summaryOnly | 驳回意见、实际最终归还人及姓名快照、是否只允许进度摘要。免交存件没有实物归还人。 |
| 消息 id、orderId、text、read、view、pendingApproval | N 开头的消息 ID、关联申请号、中文内容、是否已读、可进入的工作区。纯结果提示 view 可为 null。 |

## 工作区、筛选和分页

| view | 服务端可见范围 |
| --- | --- |
| mine | 实际发起人名下记录及本人被列为表内申请人（`order_users`）的记录，返回完整单据字段（`summaryOnly=false`）；撤回与更换经办人等写操作仍校验实际发起人身份。 |
| approval | 当前人具审批资格且单上 approver 等于本人；列表、计数、历史、详情和审批接口使用相同范围。 |
| device | 当前经办人的待实际归还件；已归还历史归实际确认人。 |
| ledger | admin 或 ledger 资格看到全部同意件（auto、manual、returned），不按个人设备指派缩小。 |
| proxy | admin 查看代填整单、接收结果和处理驳回件。该管理入口可见驳回件不会改变同意件导出条件。 |

查询参数为 q（可见字段模糊匹配）、person（表内申请人 ID 精确匹配）、floor（支持单层或跨层子层匹配）、door、from、to、status。业务日期范围按开柜起止区间与筛选区间重叠（`end >= from AND start <= to`）匹配。status 可选 pending、auto、manual、returned、rejected；done 汇总 auto 和 returned。空字符串筛选参数自动忽略。page 从 1 开始，size 默认 50、最大 200。台账按起日、取时、还时、流水号升序，其他工作区按流水号降序。

九列 Excel 默认包含所有人员的 `auto`、`manual` 和 `returned` 已审批同意申请，不受列表勾选和分页影响；审批中（`pending`）、已驳回（`rejected`）或已撤回记录不进入文件。时间区间可单填起日或止日，按区间重叠双端包含。无匹配记录时返回只有表头的工作簿。

## 状态动作

| action | 谁可以操作 | 当前状态／附加字段 | 成功结果 |
| --- | --- | --- | --- |
| approve | 单上指定审批人 | pending | 最终时分为 09:30–11:30、13:30–15:00 或 09:30–15:00 则 auto；其余实际取还件为 manual。两种均立即计入台账。 |
| reject | 单上指定审批人 | pending；note 为 1–1000 字非空意见 | rejected；本人单回本人侧，代填结果由管理员处理。不进入获准台账。 |
| withdraw | 实际发起人 | pending | 业务删除，原待办和消息失效，返回 null。 |
| return | 本单实际设备经办人 | manual；设备已最终归还 | 一次写入唯一实物登记，状态 returned。一笔跨日单不按天生成归还记录。 |
| delete | 本人单的发起人，或代填单的后台管理员 | rejected | 删除驳回件并清除关联消息，返回 null。 |
| reassign | 实际发起人 | auto、manual 或 returned；handler 为新经办人 ID | 显式更新本单指派；不改变审批和实物结果。已归还单保留实际完成者。后台人员授权变更不会触发该动作。 |

### 创建申请示例

```http
POST /api/v1/orders HTTP/1.1
Content-Type: application/json
Cookie: cabinet_session=<session>
X-CSRF-Token: <csrf>
Idempotency-Key: form-0001

{"users":["applicant"],"approver":"reviewer","handler":"device01","start":"2026-11-25","end":"2026-11-27","take":"10:00","back":"11:00","floor":"7","door":"018","reason":"会议使用"}
```

审批人另以自己的会话调用 `POST /api/v1/orders/KG-0001/actions`，正文 `{"action":"approve","version":1}`。服务端返回 manual 和递增版本；批准后即计入获准台账并支持导出 PDF / Word 审批单。经办人在实际归还后提交 `{"action":"return","version":2}`，状态更新为 `returned`。

### 并发、重试及错误

创建和六种动作可选传 `Idempotency-Key`（前端默认携带）。同一发起账号重发相同方法、路径和 JSON 内容时复用原键，服务端不会再次创建申请、投递通知或登记归还；重放响应包含 `Idempotent-Replay: true`。不同内容复用同一键返回 409。普通 GET 不触发业务动作。

| HTTP | 典型 code | 客户端处理 |
| --- | --- | --- |
| 400 / 413 / 415 / 422 | INVALID_FIELD、INVALID_JSON、BODY_TOO_LARGE、UNSUPPORTED_MEDIA_TYPE、INVALID_PASSWORD | 定位字段、修正请求。常规 JSON 最大 128 KiB（手机柜核对上传最大 24 MiB）；新密码 8–128 位，需含字母/数字/符号至少两类且不少于 4 个不同字符，拦截弱口令。 |
| 401 | LOGIN_FAILED、UNAUTHENTICATED | 清除当前页面的敏感详情及会话状态，重新登录。 |
| 403 / 404 | FORBIDDEN、CSRF_FAILED、ORIGIN_REJECTED、NOT_FOUND | 按岗位和单据权限处理。不可见的详情与不存在统一返回 404。 |
| 409 | STALE_VERSION、INVALID_STATE、KEY_CONFLICT、LAST_ADMIN、NOT_PRINTABLE、ACCOUNT_EXISTS、CABINET_OCCUPIED | 先刷新，再决定是否重新操作。`CABINET_OCCUPIED` 表示设备柜门已被其他人员绑定或在该时段已被其他申请单占用。批量文件不产生半批下载。 |
| 429 / 503 | LOGIN_LIMIT、SERVICE_UNAVAILABLE | 等待后重试或联系运维。写操作遇到网络中断复用原请求号。 |

变更接口时同步修改生成器、服务端、前端和黑盒测试，并运行 `python tools/generate_api_docs.py --check`。登录请求、Cookie 和密码均不得写入业务日志。

## Windows 提醒及姓名打印

程序内消息和 Windows 订阅分开记录。指定审批人可在铃铛打开的消息面板启用或关闭本机通知。GET `/push/config` 取配置和公开密钥；POST `/push/subscribe` 登记 endpoint（null 表示仅页面在线）；POST `/push/unsubscribe` 解绑；Service Worker 用 `/push/pending` 拉取，`/push/ack` 确认已展示。POST 均需当前会话和 CSRF。所有字段与返回见 OpenAPI。

单据批准时保存审批人姓名快照；旧单沿用原有快照。下载、打印和批量包的申请人签字为表内全部申请人、部门负责人签字为该单审批人，通讯设备管理员为本单记录经办人，“已审批”水印放大居中加盖。审批单仅限已审批同意件（`auto`、`manual`、`returned`）导出，每卷最多 200 份，支持 PDF 与 Word 两种格式（单笔直接返回 PDF/DOCX，多笔打包 ZIP）。
