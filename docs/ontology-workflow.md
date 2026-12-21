# 本体工作流 · 1.3

从根目录 README 启动双库和应用，执行 `alembic upgrade head` 后使用。迁移建立工作空间、导入批次、草稿、修改记录和发布版本五张业务表，JSONB 保存结构化结果及逐行来源。数据库状态和上传文件分别使用 PostgreSQL 卷与上传卷；需一起保留。

1.4 另加独立图谱状态和查询目标表，详见 [图谱实例化](graph-materialization.md)。描述类冲突现在可显式选择保留全部候选；其他字段仍需选择单一候选，旧请求格式保持兼容。

## 操作与状态

1. 创建工作空间并上传 XLSX。文件最多 20 MB，解析前检查解压大小；原始文件使用随机存储名，保留原文件名及内容校验值。空文件或损坏文件被拒绝，有结构问题的有效工作簿保留预览用于修改映射。
2. 按工作表、表头行及列映射检查规范字段，原始单元格不被修改。保存映射会重新解析、增加映射修订号，并将关联草稿标为过期，撤销原审核。旧发布版本保持不变。
3. 生成草稿。`types` 保存 Station、Unit、System、Module、Device、Sensor 六类定义，`instances` 保存实例，`relations` 保存 CONTAINS / HAS_SENSOR。系统可直接包含设备。设备按完整路径区分，测点按 ID 共享，所有关系保留来源。不执行原始逻辑字段的内容。
4. 冲突候选值及源单元格逐项展示，必须明确选择现有候选并填写理由。未解决冲突或解析结构错误会阻断确认与发布。处理结果修改后原审核失效；映射变化后必须按当前映射重算，重算清空旧冲突选择。
5. 审核人可填写意见退回，或确认当前修订。确认绑定草稿修订和映射修订。每次内容或审核状态改变都增加草稿修订号，过期页面提交返回 409。
6. 发布已确认的当前草稿，生成工作空间内递增版本号。再次发布生成新行；版本快照包含类型、实例、关系、映射、审核、冲突处理和完整来源记录。PostgreSQL 触发器拒绝发布版本及修改记录的 UPDATE、DELETE、TRUNCATE；API 也没有修改、删除发布版本的入口。

映射变更、重算、审核和发布使用数据库行锁，发布时按工作空间串行分配版本号。导入文件在重算或发布前校验内容，改变或丢失时要求重新上传，避免旧审核关联到新文件。

1.2 的统计差异仍按原文保留：210 行、73 条完整路径、71 条关联测点的路径、190 个 ID、208 个关联对。两个没有 ID 的设备不丢弃，真实工作簿 20 处文本属性差异留待审核。1.3 按用户明确指令继续实现，不把未确认的 1.2 统计口径改记为通过。

## 工作空间访问

创建空间时返回一次 `access_token`，后端只保存其摘要。后续请求在 `Authorization: Bearer <access_token>` 中提供访问凭据，并使用对应的工作空间路径。前端保存在当前浏览器本地配置中，切换空间清理上一空间的导入、草稿、版本和来源显示。刷新后重新从 API 加载记录。

此阶段用于本地演示，以每空间凭据控制访问；审核人字段记录操作人的填写标签。正式账号、人员角色及生产审批须在后续发布安全配置中完成。原始文件、凭据、真实记录和本体数据留在本地，不加入提交或镜像。丢失浏览器配置前应保留需要的空间访问凭据；服务不提供按空间 ID 找回凭据的接口。

## API

表中相对路径均位于 `/api/workspaces/{workspace_id}` 下，创建工作空间除外。跨空间凭据返回 403；使用当前空间凭据请求其他空间资源返回 404，缺少或无效凭据返回 401。

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/workspaces` | `{name}` 创建空间并返回访问凭据 |
| GET | 空间根路径（不加尾斜杠） | 当前空间和可用规范字段 |
| POST / GET | `/imports` | 上传 multipart `file` / 列出导入 |
| GET | `/imports/{id}` | 导入摘要、当前映射及表头 |
| GET | `/imports/{id}/preview` | 按 `sheet`、`offset`、`limit` 预览原值和规范行 |
| PUT | `/imports/{id}/mapping` | 保存字段映射、重新解析并撤销旧审核 |
| GET | `/imports/{id}/events` | 导入与映射修改记录 |
| POST | `/imports/{id}/drafts` | 生成草稿 |
| GET | `/drafts`、`/drafts/{id}` | 草稿列表及详情 |
| POST | `/drafts/{id}/recompute` | 按当前映射重算，清除旧审核及选择 |
| PUT | `/drafts/{id}/resolutions` | 选择冲突候选并保存理由 |
| POST | `/drafts/{id}/review` | 确认或退回 |
| POST | `/drafts/{id}/publish` | 创建不可变发布版本 |
| GET | `/drafts/{id}/events` | 草稿修改与审核记录 |
| GET | `/versions`、`/versions/{id}` | 版本列表及快照 |
| GET | `/versions/{id}/sources` | 按 `sheet`、`row`、`offset`、`limit` 回查该版本来源 |

涉及修改的请求都提供当前资源的 `expected_revision`。映射请求例子（列号从 1 开始，规范字段为白名单，null 表示不映射）：

```json
{
  "expected_revision": 1,
  "sheet_mappings": {
    "Synthetic": {"header_row": 1, "columns": {"6": "instrument_id"}}
  }
}
```

冲突处理请求中使用草稿详情的冲突 ID，候选索引从 0 开始：

```json
{
  "expected_revision": 1,
  "resolutions": [
    {"conflict_id": "从草稿详情读取", "variant_index": 0, "reason": "说明已核对的来源与选择理由"}
  ]
}
```

审核请求增加 `decision: "approve" | "return"`、`reviewer` 和 `note`，退回时必须有意见。发布请求只需 `expected_revision`。409 表示修订变化、过期映射、待处理阻断或缺少有效审核；422 表示无效文件、映射或候选。版本详情不一次返回整批来源，完整来源通过分页接口访问，单页最多 100 行。

## 验证

`python -m pytest -q backend` 默认使用每用例独立的 SQLite 内存库检查流程。`python scripts/check-workflow.py` 会创建随机 Compose 项目，将迁移应用到自己的 PostgreSQL 数据库，再通过真实 PostgreSQL 重跑全部测试，并验证本机 HTTP、容器替换和真实工作簿检查。真实测试要求 `RUN_WORKFLOW_DB_TESTS=1`、`WORKFLOW_TEST_ISOLATED=1` 且数据库名以 `sensor13check_` 开头，避免误操作已有库；请优先使用脚本。

已发布版本和修改记录的不可变约束必须在真实 PostgreSQL 中验证，内存库的测试结果不能替代此项。生产数据库迁移与备份不由验收脚本执行。
