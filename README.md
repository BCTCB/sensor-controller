# 传感器工程台

从项目根目录运行。使用 Python 3.13、Node 24、npm 11 和 Docker Compose v2 及以上。首次启动前复制配置，在 .env 填写两个不同的随机字母数字密码（建议各 24 位以上）。保留已有配置。

## 容器运行

```sh
cp -n .env.example .env
# 编辑 .env 后继续
docker compose -p sensor --profile app up -d --build
docker compose -p sensor --profile app ps
curl -i http://127.0.0.1:18080/health/live
curl -i http://127.0.0.1:18080/health/ready
```

数据库首次初始化时就绪接口暂时返回 503。确认 `/health/ready` 返回 200 后，初始化本体工作流所需的业务表：

```sh
docker compose -p sensor --profile app exec -T backend python -m alembic upgrade head
```

浏览器访问 http://127.0.0.1:18080，端口由 `HTTP_PORT` 配置。页面提供服务状态和上传、映射、草稿审核与发布表单。Nginx 托管构建后的前端，将 `/health`、`/health/` 与 `/api`、`/api/` 请求原样代理到后端；未知 API 路径返回 FastAPI 的 JSON 404。

前后端仅在 `app` profile 下启用；不启用时仍只启动双库。容器内后端使用 `postgres:5432` 和 `neo4j:7687`，不使用宿主机映射端口。API 不发布宿主机端口；网页及数据库映射仅绑定 127.0.0.1。`.env` 由 Compose 注入选定配置，不挂载或复制到镜像。两份 `.dockerignore` 采用源码允许清单，增加业务模块时同步更新允许清单及 Dockerfile。

固定使用相同项目名，以保留该项目的 `pgdata`、`graphdata` 和 `uploads` 命名卷。上传卷挂载到后端 `/app/uploads`，后端配置 `UPLOAD_DIR` 指向它；原始 XLSX 按工作空间及随机批次 ID 分目录保存，文件名不决定存储路径。应用替换不会清除卷。

只重建、替换应用容器，再检查健康状态：

```sh
docker compose -p sensor --profile app build backend frontend
docker compose -p sensor --profile app run --rm --no-deps backend python -m alembic upgrade head
docker compose -p sensor --profile app up -d --no-deps --force-recreate backend frontend
docker compose -p sensor --profile app exec -T backend python -m alembic current
curl -i http://127.0.0.1:18080/health/ready
```

升级前确保同一项目的数据库已运行，并按该版本的备份要求处理。`alembic upgrade head` 应用迁移，`alembic current` 仅查询状态；当前包含 `0001_ontology_workflow` 和 `0002_graph_materialization`。Nginx 定期重新解析后端服务名，后端更换容器地址后可恢复代理。

```sh
# 停止后可用相同项目名和 profile 再次 up -d
docker compose -p sensor --profile app stop
# 若需删除容器与网络，以下命令保留命名卷
docker compose -p sensor --profile app down
```

HTTPS 在宿主机或现有入口网关终止：网关用自己的域名和证书监听 443，将请求转发到 `http://127.0.0.1:18080` 并保留 Host；容器间使用内部 HTTP。证书与私钥由网关管理，不放入构建上下文。网关若在另一台机器，需先设计受限的内部转发网络，当前回环地址不能直接远程访问。此步骤只验证本地 HTTP；真实域名、证书、发布与恢复演练留到 3.7。

配置语义参考 [Compose profiles](https://docs.docker.com/compose/how-tos/profiles/)、[Docker 构建上下文](https://docs.docker.com/build/concepts/context/)和 [Nginx 代理](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_pass)。

## 宿主机开发

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
docker compose -p sensor11test up -d
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

首次启动需等数据库初始化后再执行迁移，可用 `alembic current` 查询当前版本。测试项目使用独立卷，默认端口 15432、17687，若有冲突在 .env 更换。停止用 `docker compose -p sensor11test stop`。

另开终端启动前端，访问 Vite 输出的本地地址。

```sh
cd frontend
npm ci
npm run build
npm run dev
```

无网络且有基础包缓存时用 `npm ci --offline`、`npm run build:offline` 和 `npm run dev -- --mode offline`。离线模式只替换刷新按钮，仍请求真实接口。

```sh
curl -i http://127.0.0.1:8000/health/live
curl -i http://127.0.0.1:8000/health/ready
```

存活接口只检查 API。就绪接口分别执行 SELECT 1 和 RETURN 1，全部成功返回 200，否则返回 503 和各依赖的布尔状态。仅在独立测试项目中用 `docker compose -p sensor11test stop neo4j` 模拟单库掉线，复查两个接口后用 `docker compose -p sensor11test start neo4j` 恢复。

## 1.1 双库自动验收

安装后端依赖后，从根目录运行 `bash scripts/check-dbs.sh`。该命令只使用 Docker Compose。引擎不可达时直接失败。测试会创建独立项目并在退出时删除测试卷，不能用作部署命令。

默认入口只启动双库，与宿主机开发流程兼容；也可明确执行 `docker compose -p sensor11test up -d postgres neo4j`。`POSTGRES_HOST` 和 `NEO4J_HOST` 在宿主机模式默认为 127.0.0.1，容器模式由 Compose 注入服务名。

`bash scripts/check-local-dbs.sh` 仅用于 Apple Silicon Mac 本机排查，结果单独记录。

本地模式使用 127.0.0.1，PostgreSQL 默认 5432，可通过 PGPORT、PGUSER、PGPASSWORD 指定连接。当前用户须有建库权限。脚本新建随机命名的测试库，仅切换该库的连接许可，不停止共享 PostgreSQL 服务。Neo4j 使用临时数据目录、随机密码和 IPv4 端口 27688，停启仅作用于此临时实例。结束后删除本次测试库和临时目录。测试通过 FastAPI TestClient 调用接口，驱动连接真实数据库。本地结果不代表 Compose 镜像已验证。

## 1.1b 容器自动验收

已有 `.venv` 及后端依赖时，从根目录执行：

```sh
.venv/bin/python scripts/check-apps.py
# 如需在清理前用真实浏览器检查页面与刷新按钮，在交互终端执行：
.venv/bin/python scripts/check-apps.py --browser
```

脚本以随机项目名、随机密码和随机本地端口从零构建启动，验证 HTML 与静态资源、健康检查和 API 代理、双库逐个掉线及恢复、容器内测试及迁移连接。写入两库合成记录和上传样例后，仅重建替换应用容器，核对数据库容器未变且三份样例仍在，最后重跑 1.1 独立双库脚本。`--browser` 会打印本次网页地址并暂停，浏览器检查完成后回车清理。自动检查不代表已完成浏览器检查。

脚本无论成功失败都会尝试删除本次测试项目的容器、网络、三个命名卷及应用镜像标签。测试数据不能用于部署；已有项目不受影响。基础镜像保留 Python 3.13、Node 24 和 Nginx stable 系列名，并已固定索引摘要；数据库镜像同样固定，清单见 `ci/base-images.json`。依赖按现有锁文件安装，实际镜像和运行时版本记录在验收日志。

## 1.2 工作簿解析

安装更新后的 `backend/requirements.txt`，从项目根目录运行。位置参数可指定其他本地工作簿；省略时先使用 `SENSOR_WORKBOOK`（支持根目录 `.env`），再使用约定的相邻工作簿路径。

```sh
.venv/bin/python -m pip install -r backend/requirements.txt
.venv/bin/python -m backend.etl -o .local/etl/1.2
.venv/bin/python -m pytest -q backend
# 明确核对文档的四个目标：表、完整设备路径、ID、路径-ID 对
.venv/bin/python -m backend.etl -o .local/etl/1.2 --expect 7 71 190 208
```

解析器按表头别名定位字段，允许表头在前 50 行；不依赖 ID 列的字母位置。每个值只在其对应的纵向合并范围内取锚点，不跨未合并空白向下填充；空模块保留为 null。ID 仅按换行和顿号拆分，去首尾空白、空项与单独的斜杠占位，保持大小写、下划线和数值零。没有 ID 的设备行也完整保留。公式保留原文并只读取 Excel 已保存的缓存值，不计算公式；缓存缺失进入报告。

输出仅落在本地：默认 `.local/etl/1.2/`，包含 `records.jsonl`（210 行原始单元格与规范字段）、`catalog.json`（分别去重的路径、ID、关联对及所有来源）、`report.json`（表头、合并范围、问题、属性冲突及目标差异）和 `summary.json`。属性冲突保留所有候选值和源单元格，不擅自选定。输出目录在项目内时只允许使用已忽略的 `.local/`、`data/`、`imports/`、`exports/` 或 `reports/`，也可显式指定仓库外的本地目录；这些真实数据不能进入提交或构建上下文。

统计口径：`path_count` 是所有完整设备路径；`associated_path_count` 仅统计有关联测点的路径；`unlinked_path_count` 统计没有任何测点 ID 的设备路径。完整路径要求场站、机组、系统、设备非空，模块可空。路径用五字段元组区分，不按设备名字合并。

当前工作簿为 7 表、73 条完整路径、190 个 ID、208 个关联对；其中有关联测点的路径为 71 条，另有 2 条路径 ID 为空（第 2 张表第 18、21 行），全部原始行均已保留。因此上面的原目标命令会退出 1 并保存差异报告。退出 0 代表解析无结构错误且已提供的目标全部一致，退出 1 代表结构错误或目标不符，退出 2 代表输入、参数或输出路径错误。属性差异和空 ID 警告留给后续审核，不能被当作已审核数据。

参考项目为只读的 `../csv-graph/`。借鉴其别名与来源记录；未沿用无边界向下填充、按设备名合并节点或未拆分多 ID 的行为。其树结构静默保留首个属性值，图结构虽汇总不同值，但缺少逐值的单元格来源；本步骤改为显式报告。其 `input.xlsx` 与约定源文件内容不同，未替换验收输入。读取模式和公式缓存语义参见 [openpyxl 文档](https://openpyxl.readthedocs.io/en/stable/api/openpyxl.reader.excel.html)。

## 1.3 本体草稿与版本

在页面创建工作空间，上传 XLSX，切换工作表检查原值及规范字段；需要时调整映射并重新解析，再生成草稿。逐项选择属性冲突的候选值并填写理由，填写审核人后确认或退回。确认当前修订后才能发布；修改映射或冲突处理会使原审核失效。已发布版本保存独立快照和来源，再次发布生成新版本。

默认保留全部完整设备路径，包括没有测点 ID 的设备；73 条完整路径与 71 条有关联测点路径分别展示。真实工作簿的 20 处属性差异需要业务审核，不自动择一。模型定义和实例分开保存，空模块时系统直接包含设备。详细接口、状态与隔离约定见 [本体工作流](docs/ontology-workflow.md)。

```sh
# 默认测试使用独立内存数据库；真实 PostgreSQL 验收使用下面的隔离脚本
.venv/bin/python -m pytest -q backend
.venv/bin/python scripts/check-workflow.py
# 交互终端中暂停到浏览器检查完成后再清理
.venv/bin/python scripts/check-workflow.py --browser
```

脚本只在随机 Compose 项目和 `sensor13check_` 前缀的专用数据库运行迁移及真实测试，验证并发发布、数据库拒绝改写历史快照、HTTP 全流程与 API 容器替换后的数据保留。真实工作簿只用于本地未审核草稿检查，所有审批及发布示例使用合成数据。结束清理本次容器、网络、卷和应用镜像标签。浏览器模式的合成输入为 `.local/sensor-1.3-browser.xlsx`。

## 1.4 图谱实例化与查询

升级到最新迁移，在已发布版本区域选择版本，点击“实例化到 Neo4j”，成功后可设为当前空间的查询目标。可按系统、模块、设备名称查询；“仅空模块”明确匹配真实空模块。同名设备按完整路径分别展示，共享测点按版本内 ID 共享。测点和没有 ID 的设备都能回查该发布版本的原始来源。

图谱使用参数化 Cypher、唯一约束和批量 MERGE，同一版本重复执行不增加节点或关系。状态独立于不可变发布快照；失败可重试，旧成功版本保留。当前版本的图谱和空间查询目标在 API 容器替换后仍可读取。详见 [图谱实例化](docs/graph-materialization.md)。

```sh
.venv/bin/python -m pytest -q backend
.venv/bin/python scripts/check-graph.py
# 交互终端中暂停到合成浏览器检查结束，再回车清理
.venv/bin/python scripts/check-graph.py --browser
```

验收脚本仅创建随机独立项目和测试双库。真实输入的描述类冲突使用显式“保留全部候选”测试策略，候选及理由完整保存，不选择业务偏好；数值和单位冲突不允许此策略。该策略也可由审核表单手动选择。

现有工作簿实际生成 **73 个完整 Device，其中 71 个关联测点，190 个 Sensor，208 条 HAS_SENSOR**。两次写入数量不变，并保留两个无 ID 设备。因此脚本在功能检查通过后仍会因原文要求的“71 个 Device 总节点”与实际 73 不符而最终退出 1，详细差异保存到 `.local/sensor-1.4-counts.json`。此结果不能记作原节点数目标已通过；不会通过删除设备匹配目标。

## 1.5 模拟运行数据库

升级迁移后，通过 `POST /api/workspaces/{workspace_id}/versions/{version_id}/simulation-runs` 为已实例化版本创建独立模拟运行；正文可省略参数或指定 `seed`、`interval_seconds`（默认 5 秒）、`boundary`（默认 exclusive）。配置从该版本 Neo4j 复制，工作空间、版本和运行分别隔离。

使用返回的运行 ID 启动独立进程：

```sh
.venv/bin/python -m backend.simulator --run-id '<运行 ID>'
# 或使用同一 Compose 项目的独立服务
SIMULATION_RUN_ID='<运行 ID>' docker compose -p sensor --profile simulation up -d --build simulator
# 在随机独立双库中完整验收，结束清理本次资源
.venv/bin/python scripts/check-simulation.py
```

运行接口提供暂停、恢复、后续值覆盖、模拟缺测和单批注入；最新值、历史窗口及四级阈值比较均绑定该运行。零值保持为零，缺测保存 null；未来读数不能覆盖截止时点的历史，坏质量和过期读数明确标记。开关量按明确 0/1 逻辑展示状态，缺配置保留质量说明。全部数据带模拟标记，控制指令仅作用于本地模拟器。详见 [模拟运行接口与演示规则](docs/simulation.md)。

## 1.6 演示查询

选择已发布版本并完成实例化，在“模拟读数联调”区域刷新选项，创建或选择模拟运行，再依次选择系统、设备路径和参数。可以直接查询，也可输入模拟值并点击“注入模拟读数”。结果显示读数、单位、采集时间、质量、阈值、来源和模拟标记。同名设备须明确选路径；版本切换会清空旧运行和旧结果。

组合接口先从该版本 Neo4j 取测点配置，再按 ID 批查 PostgreSQL，按已发布配置比较阈值。没有读数、缺测、坏质量或过期均明确显示。默认有效期为 15 秒，可在页面调整。来源包括关联行与共享测点配置行，来自同一不可变发布版本。详见 [演示查询接口与复验](docs/demo-query.md)。

```sh
# 不依赖私有台账的真实双库全流程回归
.venv/bin/python scripts/check-query.py --synthetic-only
# 真实台账验收：明确提供本步指定测点，或设置 SENSOR_DEMO_ID
.venv/bin/python scripts/check-query.py --sensor-id '<指定测点 ID>'
# 在合成浏览器检查结束后回车，清理本次测试资源
.venv/bin/python scripts/check-query.py --synthetic-only --browser
```

脚本使用独立随机双库项目，所有导入、审核、实例化、模拟写入和查询都走真实接口，验证 38.2 ℃ / 高限 35 ℃ / 超出 3.2 ℃、无读数、同名路径及版本切换。支持实际双库掉线恢复和 API 容器替换检查，退出清理本次资源。真实数据只用于本地隔离验证。

## 1.7 持续集成与私有镜像发布

GitHub Actions 在 push / PR 时运行后端单元测试、工作流校验、前端干净构建、真实双库及 1.6 合成回归。数据库测试失败或跳过、任一阶段报告缺失都拒绝发布。只有本仓库受保护 main 或合规发布标签在全部检查成功后，才可通过 private-images 环境发布 GHCR 私有镜像；默认需显式启用 ENABLE_IMAGE_PUBLISH。

集成阶段导出实际测试过的镜像，发布阶段直接加载同一归档，使用完整提交 SHA 标签并记录镜像摘要、平台和迁移版本，再按摘要拉取核对。首次远端接入还需源码复核、提交及仓库保护配置的授权，当前不会自动公开或推送本地源码。

```sh
.venv/bin/python -m pip install -r ci/requirements.txt
.venv/bin/python scripts/install-actionlint.py
.venv/bin/python scripts/install-crane.py
.venv/bin/python scripts/check-ci.py
```

本地脚本使用独立真实双库和只绑定回环地址的临时认证 Registry，验证成功发布/拉取及故意失败、数据库 skipped 两条拒绝路径；退出清理本次资源。没有 Git 提交时记录 local_snapshot，不冒充提交 SHA 或远端发布。配置、启用步骤及结果边界见 [CI 与私有镜像发布](docs/ci-release.md)。

1.7 已完成真实远端验收：[受保护 main 的成功运行](https://github.com/BCTCB/sensor-controller/actions/runs/50959768198) 通过 74 项真实双库测试（0 跳过），将同次测试的前后端镜像发布到 GHCR 私有包，并按摘要完整认证下载核对；匿名读取被拒绝。固定验收版本、摘要及权限约定见上述发布文档。应用服务器部署留到后续阶段。

## 版本管理

仓库边界、候选基线清单、忽略规则验收及建议的首次提交和标签命令见 [Git 版本基线](docs/vibe-coding/GIT_BASELINE.md)。提交前重新复核候选文件和内容，原始资料与本地配置留在本地。
