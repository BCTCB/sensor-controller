# 模拟运行数据库 · 1.5

运行 `alembic upgrade head` 应用 `0003_simulation`。本步在 PostgreSQL 新增模拟运行、运行测点配置和读数三张表；不改写工作簿、发布快照或图谱。所有读数明确标为模拟数据，仅用于配置检索和阈值比较。

## 创建运行与启动进程

通过 API 为一个已实例化版本创建运行。服务端核验该版本的图谱标记及计数，从 Neo4j 读取版本内共享的测点配置和来源，复制到该次运行；最多 5000 个测点。运行固定工作空间、发布版本和快照校验值，之后切换空间查询目标不会改变已有运行。重复创建得到独立运行，历史与随机序列互不混用。

下列 API 都位于 `/api/workspaces/{workspace_id}/versions/{version_id}` 下，要求该工作空间的 Bearer 凭据。先调用 `POST /simulation-runs`，例如：

```json
{"seed": 42, "interval_seconds": 5, "boundary": "exclusive"}
```

三个字段均可省略，默认分别为 0、5、exclusive；返回运行 `id`。种子为 32 位有符号整数，采样间隔为 1 至 3600 秒。边界规则在创建运行时确定，查询不能临时替换阈值、配置或范围。

独立进程从数据库读取运行与控制状态，不依附 API 进程，也不在每次 HTTP 请求或健康检查中产生读数：

```sh
# 本机使用现有 .env 中的数据库连接配置
.venv/bin/python -m backend.simulator --run-id '<运行 ID>'
# 只尝试一批：暂停或尚未到期时不写入
.venv/bin/python -m backend.simulator --run-id '<运行 ID>' --once
# 自动退出的演示
.venv/bin/python -m backend.simulator --run-id '<运行 ID>' --max-batches 3

# 容器：先启动 app 并执行迁移、通过 API 创建运行，再启动独立服务
SIMULATION_RUN_ID='<运行 ID>' docker compose -p sensor --profile simulation up -d --build simulator
docker compose -p sensor --profile simulation logs -f simulator
docker compose -p sensor --profile simulation stop simulator
```

容器使用与 API 相同的构建源码和 PostgreSQL 连接配置，不开放额外端口。`simulation` profile 须显式启用；默认双库和 `app` profile 的行为保持原样。进程具有本地数据库操作权限，`--run-id` 是操作者选择的范围；HTTP 访问仍按空间凭据及路径授权。启动进程前必须存在运行和配置。已有运行的配置已固定，持续采样只需要 PostgreSQL，Neo4j 掉线不会被当成零读数。

`running` / `paused` 表示运行的期望状态；进程是否实际采样应结合 `tick` 和 `last_batch_at` 判断。每次到期采样锁定运行行，将整批读数、批次序号和下次时间一并提交。两个进程竞争同一运行时只有一个提交该到期批次，失败回滚整批；重启保留序号、种子和控制配置。恢复时立即开始新批次，不补造暂停或停机期间的历史。SIGTERM / SIGINT 结束进程；数据库暂不可用时持续模式每 5 秒重试，单次模式返回非零状态。

## 生成规则与控制

演示假设：模拟量在已配置的量程上下界内均匀生成，两个界限相等时生成常量，零值有效。种子、批次序号及原测点 ID 决定随机值，固定 Python 运行时下同一配置和种子可以复现序列。支持信号类型“模拟量”/analog 和“开关量”/switch。模拟量缺量程或未知类型写入 `config_missing`；非法数值、反向量程写入 `config_invalid`。不会根据报警限补造量程。

开关量只生成 0 或 1。逻辑须明确给出 `0=文本，1=文本`；多测点说明按 `测点ID：0=文本，1=文本；其他ID：...` 精确选择相应段落。无法识别的说明标记 `config_missing`，不执行逻辑字符串或推断含义。比较接口仅展示配置中的状态文字，不套用模拟量阈值或推断故障。

| 方法 | 路径 | 用途 |
|---|---|---|
| POST / GET | `/simulation-runs` | 创建 / 分页列出该版本的运行 |
| GET | `/simulation-runs/{run_id}` | 状态、种子、间隔、控制修订号、批次数与时间 |
| GET | `/simulation-runs/{run_id}/sensors` | 分页读取固定配置、来源和自动生成配置状态 |
| POST | `/simulation-runs/{run_id}/control` | 暂停或恢复 |
| PUT | `/simulation-runs/{run_id}/overrides` | 指定后续值、缺测、坏质量或恢复自动生成 |
| POST | `/simulation-runs/{run_id}/readings` | 注入一批显式模拟读数 |
| POST | `/simulation-runs/{run_id}/readings/latest` | 按测点批查截止时点的最新读数 |
| POST | `/simulation-runs/{run_id}/readings/history` | 分页读取有界历史窗口 |
| POST | `/simulation-runs/{run_id}/readings/compare` | 取最新读数并按固定配置比较阈值 |

列表参数为 `offset` / `limit`，每页最多 100。控制与覆盖要求当前 `expected_revision`，不匹配返回 409；后台采样只增加 `tick`，不改变控制修订号。暂停请求等待当前批次结束后返回，返回后不会再自动写入，直到恢复。

暂停正文：`{"expected_revision": 1, "action": "pause"}`，恢复改为 `"resume"`。指定值例如 `{"expected_revision": 2, "sensor_id": "Analog", "mode": "value", "value": 38.2}`。`mode` 还支持 missing、bad、auto：missing 每个后续批次写入质量为 missing 的 null，bad 可保留数值但不可用于阈值判断，auto 移除覆盖并恢复配置生成。控制不会更改图谱配置。

单独注入可用于边界、缺测、坏质量和未来时间的演示；暂停期间也允许明确的人工注入，不增加自动采样的 `tick`。例如：

```json
{"readings": [
  {"sensor_id": "Analog", "value": 0, "observed_at": "2026-01-02T03:04:05+00:00", "quality": "good"},
  {"sensor_id": "Analog", "value": null, "observed_at": "2026-01-02T03:04:06+00:00", "quality": "missing"}
]}
```

每批最多 100 条，只接受该运行内的测点。good 必须有值，missing 必须为 null，bad 可带值或 null；模拟标记由服务端固定为 true。开关量的指定值只允许 0/1。有限数值最多 8 位小数、绝对值不超过 10^18；不接受 NaN、Infinity、布尔值或附带单位的数字字符串。手工指定值可以超量程以演示边界，不会改写原量程。整批校验失败不会留下半批数据。

## 最新值、历史与阈值

最新值和比较请求：

```json
{"sensor_ids": ["Analog", "Switch"], "at": "2026-01-02T03:04:05+00:00", "stale_after_seconds": 15}
```

最多 100 个互异 ID，保留大小写与下划线；未知 ID 返回 422。`at` 省略时取服务器当前时点。所有输入时间必须带时区，输出统一 UTC。先过滤采集时间 `observed_at <= at`，再对每个测点分别按采集时间倒序、数据库递增读数 ID 倒序取第一条；相同时间按后写入者优先。未来读数不会挤掉截止时点的有效历史。若明确请求未来截止时间，也会按该时点计算。

没有记录时返回 `reading: null`。最新条目坏质量或缺测时保留这条及其质量，不回退旧的 good 条目。过期规则为 `at - observed_at > stale_after_seconds`，相等时尚未过期。默认 15 秒是配合 5 秒采样的演示假设，可在查询时指定 0 至 86400 秒；更长采样周期应相应调整。返回读数原值、采集与入库时间、质量、来源配置、模拟标记、年龄及 stale / usable。usable 只表示读数质量为 good 且未过期，不代表配置完整或未触及阈值。

历史正文为 `{"sensor_id":"Analog","start":"2026-01-02T03:04:05Z","end":"2026-01-02T03:05:05Z","offset":0,"limit":200}`。窗口包含两个端点，最长 7 天，每页最多 1000 条，按时间及读数 ID 正序；零值和缺测 null 原样保留。历史按明确窗口返回，包括用户故意注入且落在窗口内的未来时间；阈值比较始终遵守其截止时点。

阈值仅来自该运行固定的已发布测点配置。默认 exclusive：值严格小于 LL/L 或大于 H/HH 才越界；inclusive 在相等时也触及边界，超出量为 0。四级先检查 HH、LL，再检查 H、L；同级高低同时满足时高侧优先。已有阈值按 LL≤L≤H≤HH 校验，非法数值或次序返回 configuration_invalid。计算使用 Decimal，结果给出 level 和非负 exceedance。

仅比较存在的阈值，逐项列出 missing_thresholds；全部缺失返回 thresholds_missing。有部分阈值且未越界只返回 within_configured_limits，不能据此声称所有限值正常。缺测、坏质量、配置生成失败或过期均明确返回相应状态；开关量返回 switch_state 及配置中的文字，thresholds 为 null。这些状态只表达演示规则，不形成控制输出。

## 存储与复验

`simulation_runs` 保存固定范围、快照校验值、种子、控制修订及调度状态；`simulation_sensors` 保存图谱配置和来源副本；`simulation_readings` 保存范围、测点、NUMERIC(30,10) 值、带时区的采集和入库时间、质量与模拟标记。复合外键限制跨空间、版本、运行及测点混用，数据库约束拒绝不一致的质量/值和非模拟标记。建立范围时间索引及范围、测点、时间、读数 ID 复合索引。最新值使用过滤后的窗口排序，一次查询批取各测点最新项。

```sh
.venv/bin/python -m pytest -q backend
.venv/bin/python -m pip check
.venv/bin/python scripts/check-simulation.py
```

脚本新建随机 Compose 项目及 `sensor15check_` 专用 PostgreSQL 库，迁移并开启所有真实数据库测试，再运行独立模拟容器检查采样间隔、暂停恢复、指定值、缺测、重放、时间语义及容器替换后持久化。真实工作簿只在本地隔离空间使用明确的“保留全部描述候选”测试策略，模拟全部 190 个测点，单独记录缺配置质量，结束清理本次容器、网络、三个卷与应用镜像标签。计数和原文件校验结果保存在忽略目录 `.local/sensor-1.5-result.json`，不改变 1.2 / 1.4 的 73 个完整设备与原 71 总设备目标差异。未实现 1.6 的联调查询页面。

类型与查询语义参考 [PostgreSQL 15 窗口处理](https://www.postgresql.org/docs/15/queries-table-expressions.html#QUERIES-WINDOW)、[SQLAlchemy Numeric](https://docs.sqlalchemy.org/en/20/core/type_basics.html#sqlalchemy.types.Numeric) 和 [Pydantic 时间校验](https://pydantic.dev/docs/validation/latest/api/pydantic/standard_library_types/#datetimes)。
