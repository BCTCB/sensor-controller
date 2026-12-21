# 图谱实例化 · 1.4

执行 `alembic upgrade head` 后使用。迁移 `0002_graph_materialization` 单独建立图谱状态与空间查询目标表，为旧发布版本补充“已发布”状态，不改写发布快照。图谱写入只读取已经审核发布的不可变快照，并验证其内容校验值及审核修订，不重新解析可变原件或草稿。

## 写入与状态

Neo4j 使用 `OntologyEntity` 及六种类型标签。节点按 `(workspace_id, version_id, entity_id)` 唯一，设备 ID 来自完整五字段路径，测点 ID 来自版本内的原始测点 ID。关系按空间、版本和稳定关系 ID 唯一。另有按空间和版本唯一的 `OntologyVersion` 标记记录已提交快照的校验值及计数。

先建立节点、版本、CONTAINS、HAS_SENSOR 四项唯一约束；使用白名单中的六个标签和两个关系类型。所有来源名称、属性、ID 和筛选值作为参数传递，客户端不能提供任意 Cypher。按每批 200 项 UNWIND / MERGE，所有数据批次和计数核对在同一个 Neo4j 事务内完成。属性与来源使用 JSON 保存，避免复杂结构或包含 null 的路径丢失信息。写入不删除其他空间、其他版本或无测点设备。

| 状态 | 含义 |
|---|---|
| published | 已发布，尚无成功实例化记录 |
| instantiating | 当前尝试已认领，正在写入 |
| succeeded | 本次图写入和计数核对成功，状态已保存 |
| failed | 本次失败，保存安全错误码，可重试 |

认领先在 PostgreSQL 提交，用五分钟租期和执行 ID 防止重复执行；租期内并发请求返回 409，过期可以重新认领。完成时只允许当前执行 ID 更新状态，旧执行不能覆盖新结果。PostgreSQL 与 Neo4j 不使用跨库事务：若图事务已提交但状态未完成，租期到期后重复 MERGE 恢复状态，不增加记录。

查询目标仅能切换到当前状态为 succeeded 的版本，切换前还验证实际图谱标记和计数。目标切换检查修订号，失败不替换旧目标。重复尝试失败时，之前成功的同一不可变版本仍保留，旧查询可使用已验证图谱；图数据库不可用时明确返回 503，不以空结果假装成功。

节点及关联保存源行引用。来源接口先查图谱引用，再从同一空间、同一发布版本的不可变原始记录中回查，不读取当前草稿。设备来源也包括无 ID 的原始行。

## API

以下路径均在 `/api/workspaces/{workspace_id}` 下，沿用工作空间 Bearer 访问凭据。授权、发布版本和查询结果始终绑定服务端空间与版本。

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/versions/{id}/instantiate` | 实例化或重试，正文可带 `expected_digest` |
| GET | `/versions/{id}/materialization` | 状态、尝试数、上次成功计数及安全错误码 |
| GET | `/versions/{id}/materialization/events` | 该版本的实例化及目标切换记录 |
| GET / PUT | `/query-target` | 读取 / 设置空间的查询目标 |
| GET | `/graph/devices` | 查询当前目标版本的设备与测点 |
| GET | `/graph/sources` | 回查当前目标版本来源 |
| GET | `/versions/{id}/graph/devices` | 显式查询指定的旧成功版本 |
| GET | `/versions/{id}/graph/sources` | 回查指定成功版本来源 |

实例化正文 `{ "expected_digest": "从发布版本读取的校验值" }`，也可提供空对象。目标切换正文为 `{ "version_id": "已成功版本 ID", "expected_revision": 0 }`，初次修订号为 0，后续使用 GET 返回的当前修订号。

设备筛选支持 `system`、`module`、`device`、`device_id`、`module_is_null`、`offset`、`limit`；每页最多 100 个设备。名称按原值区分大小写，多路径不会自动合并；`device_id` 用于精确选定候选路径。省略模块表示不按模块过滤，`module_is_null=true` 表示真实空模块，不能同时指定模块名称。

来源筛选要求 `sensor_id` 或 `device_id` 至少一个，返回图谱关联引用及匹配的原始行，每页最多 100 行。只有 `device_id` 时包括该设备所有原始行，适用于没有测点的设备。过于宽泛的测点来源关联超过 500 项时返回 422，需指定设备路径。测点 ID 放在查询参数中，保留斜杠、大小写和下划线。当前目标接口不接受额外 `version_id` 查询参数；旧版查询须走显式版本路径。

## 数据口径与验收

源工作簿有 73 条完整设备路径，其中 71 条关联测点、2 条没有 ID；190 个测点和 208 个关联对。完整模型因此有 73 个 Device，关联测点的设备计数为 71。两个无 ID 设备及来源全部保留，原“71 个 Device 总节点”的目标与现有输入不一致，不以改分类或删节点凑数。

真实数据的 20 个差异均为设备功能、仪表功能、仪表名称等描述文本。审核增加显式 `strategy: "retain_all"` 选项，将全部现有候选作为数组保留并记录理由；它仅对这三个描述字段有效。数值、单位、开关量逻辑等其他冲突仍需 `strategy: "select"` 和具体 `variant_index`，不能混为多个配置值。旧客户端省略 strategy 时继续按单一候选处理。

隔离验收使用保留全部描述候选的明确测试策略，审核标签注明本地测试、不代表业务偏好。原始候选、处理策略、理由、来源和快照均保留。业务使用时由人工通过表单选择策略及审核，不自动取舍真实属性。

`scripts/check-graph.py` 创建随机 Compose 项目和 `sensor14check_` 前缀的专用 PostgreSQL 库；运行迁移、完整回归、真实事务中途故障回滚、租期恢复、并发认领、实际 Neo4j 停启和重试、旧版本与来源、容器替换及真实数据双次写入。真实测试需同时开启 `RUN_WORKFLOW_DB_TESTS` / `WORKFLOW_TEST_ISOLATED` 及 `RUN_GRAPH_DB_TESTS` / `GRAPH_TEST_ISOLATED`，并通过数据库名前缀校验；建议直接使用脚本。

脚本始终清理本次项目的容器、网络、卷和应用镜像标签。功能检查通过不替代原始节点数断言；实际 Device 为 73 时保存差异并返回 1。详细计数和两个无 ID 路径在忽略目录 `.local/sensor-1.4-counts.json`，原始资料不进入提交或构建上下文。浏览器选项只生成合成输入，回车后清理。

实现语义参考 [Neo4j 5 唯一约束](https://neo4j.com/docs/cypher-manual/5/constraints/create-constraints/)、[MERGE](https://neo4j.com/docs/cypher-manual/5/clauses/merge/) 和 [Python 驱动事务](https://neo4j.com/docs/python-manual/current/transactions/)。
