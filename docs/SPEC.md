# 合奏录音返还答疑接口与数据说明

音乐厅节目协调员查询社区乐团录音返还约定时，使用 `POST /api/ask-recording`。可以在调用之前查看 `GET /healthz` 和 `GET /routes`。

## 查询契约

```json
{
  "at": 1796176800,
  "request": "replay-normal",
  "query": "问 合奏母带",
  "facts": {
    "part": "player",
    "custodian": "coordinator",
    "requested_take": "final",
    "edition_tag": "concert-3",
    "quote_limit": 2
  },
  "limit": 6
}
```

`request` 是同一身份下的幂等键。`at` 使用 UTC Unix 秒，省略时取当前时间。`limit` 范围为 1 至 20。已验证身份可通过 `follows` 指向自己的上一条请求，查询词「还有呢」会沿用原问题，并读取当前词典、目录与授权。相同请求键不能用于不同的输入。批量查询发送到 `POST /api/ask-recording/batch`，请求体为 `{"queries":[...]}`，最多 24 条，整批使用同一个发布版号。

### 同问续查与整轮翻页

协调员就同一录音版连续查阅时构成一轮（round）。首页是普通查询；后续页把 `follows` 指向本背上一页的 `request`，查询词用「还有呢」，也可以直接回传上一页响应里的 `cursor`（请求字段 `cursor`，兼容 `page_cursor`、`after`、`next_cursor` 别名）。每页最多返回 `limit` 条乐手引文。

每个响应同时在 `pagination` 块和响应顶层给出分页状态：

| 字段 | 含义 |
|---|---|
| `pagination.thread` / 顶层 `page` | 轮次根请求编号 / 当前页页码（首页为 1） |
| `pagination.page_size` | 本页上限，即请求的 `limit` |
| `pagination.returned` | 本页实际出具的约定条数 |
| `pagination.cited_keys` / `cited_count` | 本轮截至本页已经引过的约定编号（`key`）累计清单与数量 |
| `pagination.remaining` / 顶层 `has_more` | 本页之后尚未出具的合格候选数 / 是否还有后续页 |
| `pagination.next_cursor` / 顶层 `cursor`、`next_cursor` | 下一页不透明游标；轮次穷尽时为 `null` |
| `pagination.next_follows` | 下一条续查应使用的 `follows` 目标（即本页 `request`） |

轮次台账沿 `follows` 链从上一页已持久化的回执恢复（游标模式自带台账），因此：

* 已引过的约定编号在后续页不再出现，整轮任意两页之间无重复；
* 每一页都重新读取当前发布目录、词典与授权，不冻结首版顺序，也不使用偏移量重排——中途新公开的合规终版约定会进入下一页候选并及时出具，排位漂移不会跳过尚未翻到的旧约定；连续翻到 `has_more=false`（随后续查得到空页与 `insufficient_evidence`）时，本轮合格约定无遗漏；
* 约定被撤回（增量撤单与墓碑）、授权收窄（`block`/`access` 事件或新版受众范围）或转为内部留档（`fields.copy_mode="internal"` 的新修订）后，旧候选即刻失效，在整轮检索路径中于构建倒排与似然比打分、融合排位之前剔除，不再占用召回名额。

`cursor` 无法解析或形状非法时返回 `INVALID_CURSOR`（HTTP 400，字段 `cursor`）。匿名身份不能使用 `follows` 承接会话（`CONVERSATION_REQUIRES_IDENTITY`，401）。

| 请求字段 | JSON 类型 | 示例 |
|---|---|---|
| `part` | 字符串 | `"player"` |
| `custodian` | 字符串 | `"coordinator"` |
| `requested_take` | 字符串 | `"final"` |
| `edition_tag` | 字符串 | `"concert-3"` |
| `quote_limit` | 整数 | `2` |

查询也接受 ` 录音版=值`，可直接提供 `edition_tag`。同一字段在两处给值时必须一致。

## 写入和发布

| 路由 | 关键字段 | 处理 |
|---|---|---|
| `POST /api/import` | `batch`, `rows` | 暂存待发布记录，返回通过数与隔离行。 |
| `POST /api/publish` | `expected`, `batch` 或 `aliases` | 对发布头做版本比较，生成新快照。 |
| `POST /api/rollback` | `expected`, `target` | 保留持续撤回标记与缩小后的授权范围。 |
| `POST /api/signals` | `event`, `target`, `kind`, `revision`, `at`, `data` | 按目标修订号写入实时事件，重试使用原事件键。 |
| `GET /api/state` | 操作员身份 | 查看版本历史和近期响应汇总。 |

发布响应的 `impact` 下用 `signed_release_scope` 展示本版业务目录。运行状态的 `traffic.copy_authorization` 汇总近期查询中实际出具的结果和拒绝原因。

来源行具有 `key`、`revision`、`label`、`body`、`market`、`group`、`opens`、`closes`、`audience`、`tags` 和领域专用的 `fields`。词典条目包括 `term`、`target`、`locale`、`from`、`until` 与 `priority`。增量撤单只提交 `key`、`revision` 和 `withdraw: true`。时间窗口采用左闭右开。

## 检索与响应

本服务使用 `带 Dirichlet 平滑的词项似然比` 文本检索和 `character` 辅助路径。每路先确定名次，再加总 `1 / (28 + rank)`。无权限和已停用记录不进入倒排集合。授权变动以当前时间和请求时间中较晚的时间核验，特征观测仍读取请求时点。每个返回结果附业务判定理由、来源和对象修订号。`metrics.considered` 等于 `eligible + withheld`，`rendered` 受结果数量上限约束。

普通首页沿用 M4/M5 的全量裁决台账；进入同问续查轮次后，检索先按可见性与本次查询契约（声部、保管人、录音版、生效时刻、版次、非内部留档）收窄行流并剔除本轮已引编号，再执行同一套似然比召回与秩融合，因此失效候选不进入召回和排位。分页选择只在已裁决的可接受结果上排除台账内编号并截取本页，不使用偏移量。

`status=insufficient_evidence` 表示没有可返回的业务结果。常见请求错误包括 `OBJECT_REQUIRED`、`REQUEST_ID_CONFLICT`、`EDITION_ADVANCED`。写请求和读取发布状态要求配置的操作员令牌，匿名查询只能使用读者权限，不能承接其他查询的会话上下文。
