# 验收记录

## 1.1 建立可运行的工程 · 2026-12-19 · 未通过，环境阻塞

首次执行，无前序记录，当前目录无 Git 仓库。仅执行 1.1。新增前端联调页、FastAPI 双探针、pytest、Alembic 骨架、Compose、环境模板、忽略规则和启动说明（根目录 README.md）。

只读检查相邻 Demo 的 backend/services/xlsx_schema_service.py。可复用表头别名字典、显式判断 None 和表名行号记录。上下文按上次非空值填充可能跨越未合并的空模块，首行固定表头也需核对。未移植或执行 ETL。

本机 Python 3.13.1、Node 24.14.0、npm 11.9.0。前端 React 19.2.5、TS 5.9.3、Vite 7.3.2。后端 FastAPI 0.136.3、Pydantic 2.13.4、SQLAlchemy 2.0.51、psycopg 3.3.10、neo4j 6.4.1、pytest 9.1.1。离线使用缓存 wheel 和本机已安装的 SQLAlchemy、pytz。Alembic 1.16.5 及迁移相关依赖仅固定版本，未完成全新环境安装验证。

从根目录复查，真实库测试需先按根目录 README 启动隔离服务。

```sh
.venv/bin/python -m pytest -qs backend
RUN_DB_TESTS=1 .venv/bin/python -m pytest -q backend -k real_databases
(cd frontend && npm ci --offline && npm run build:offline)
(cd frontend && npm run build)
```

- 默认测试 6 通过、1 跳过，TestClient 有 httpx 弃用警告。存活 200。替身覆盖双库成功和逐库失败。真实驱动访问断开端口返回 503，postgresql 和 neo4j 均 false，未暴露连接串。
- 单独启用真实双库测试 1 失败，期望 200 实际 503。无 docker 命令，本机 PostgreSQL 15.19 初始化被拒绝创建共享内存，回环端口 bind 同样被拒，无法启动独立服务。本机 Neo4j 2026.06.0 未启动。未验证 Compose、双库成功、真实单库掉线恢复或浏览器联调。
- 离线构建通过。标准构建 TS2307 缺少 antd。npm registry DNS 失败，缓存缺包。Ant Design 5.27.6 暂列可选依赖以支持离线安装，尚缺传递依赖锁。联网后按 README 安装为正式依赖，复查标准构建、迁移及双库测试后再判定。停在 1.1。

### 1.1 复验 · 尚待真实双库

npm 恢复，已安装并锁定 antd 5.27.6，前端 npm run build 从 TS2307 恢复为成功（1429 模块，Vite 忽略 use client 指令的警告）。后端默认 6 通过、1 跳过。Compose config -q 通过。新增 bash scripts/check-dbs.sh 在独立临时项目验证双库、逐库停启与恢复，退出删除该项目临时卷。bash -n 通过，实际执行在 docker info 处被沙箱拒绝访问 docker.sock，尚无真实通过记录。

### 1.1 权限变更后复查

docker info 仍被拒绝访问 docker.sock。独立本机实例也未启动，PostgreSQL initdb 创建共享内存被拒，Neo4j 临时实例无法绑定 127.0.0.1:27687。Alembic 1.16.5 已可用，.venv/bin/python -m alembic heads 和 .venv/bin/python -m pip check 通过。真实双库验收仍待完成。

### 1.1 客户端重启后复查

标准构建再次通过，后端 6 通过、1 跳过。desktop-linux 指向当前用户拥有的 socket，直接 connect 返回 EPERM。在 /tmp 新建独立 Unix socket 也在 bind 返回 EPERM，同进程本机 TCP 监听和连接成功。当前执行环境限制 Unix socket 操作，未取得 Docker 引擎响应，双库验收仍待完成。

### 1.1 最终验收通过 · 2026-12-19 · 本机双库

本条更新取代此前的环境阻塞状态。新增 scripts/check-local-dbs.sh，并让 scripts/check-dbs.sh 在本机 Docker 不可访问时自动选择独立本机测试库。使用已有 PostgreSQL 15.19 服务中的新建临时库，Neo4j 2026.06.0 使用临时目录及 JVM IPv4 优先配置，避免 IPv6 映射地址监听失败。两种本机入口均已运行成功。

- `(cd frontend && npm run build)` 标准构建通过。
- `bash scripts/check-dbs.sh` 自动切换成功，Alembic current 成功，pytest 7 passed、0 skipped、1 条 TestClient 弃用警告。FastAPI TestClient 调用真实驱动。存活始终 200。双库就绪 200，禁止临时 PostgreSQL 库新连接后 503 且仅 postgresql=false，恢复 200。停止临时 Neo4j 后 503 且仅 neo4j=false，重启后 200。响应严格匹配状态及依赖，无连接串。测试资源已清理。
- `POSTGRES_PASSWORD=placeholder NEO4J_PASSWORD=placeholder docker compose config -q` 通过。当前沙箱仍拒绝 Docker socket，Compose 容器启动和浏览器端到端未验证。未执行 1.2。

### 1.1 状态更正 · Docker 验收未通过

撤销上一条整体通过结论。原 7 项通过仅覆盖本机 PostgreSQL 15.19 和 Neo4j 2026.06.0。Compose 指定 Neo4j 5.26.0，镜像、容器和卷尚未实测。已取消自动切换。本机脚本只做显式诊断。复验命令 bash scripts/check-dbs.sh 在 docker info 处返回非零，当前会话无 Docker socket 连接权限，提权申请被执行策略拒绝。bash -n scripts/check-dbs.sh 和使用占位密码的 docker compose config -q 通过。保留原断言并增加存活状态码及响应完整字段检查。待真实 Docker 验收通过后再进入 1.2。

### 1.1 引擎运行时复验 · 仍阻塞

通过 Docker Desktop 的 Resume 恢复引擎，界面明确显示 Engine running。随即执行 bash scripts/check-dbs.sh，Docker Compose v5.8.1 可用，docker info 连接 desktop-linux 的 docker.sock 被拒绝，脚本退出码 1，未创建容器。此前只读引擎查询的提权申请也被执行策略拒绝。已排除引擎休眠作为本次失败的原因。前端 npm run build 与带占位密码的 docker compose config -q 通过，.venv/bin/python -m pytest -q backend 为 6 通过、1 跳过。未执行 1.2。

### 1.1 恢复 Docker Compose 方案 · 待下载镜像

上次引擎已可连接，直连 Docker Hub 超时。等待手动下载 postgres:15.19 和 neo4j:5.26.0 后运行 bash scripts/check-dbs.sh。原生库测试仅供诊断。未进入 1.2。

### 1.1 Docker 容器双库验收通过 · 2026-12-19

已由用户终端关闭 VPN 后通过 DaoCloud 下载 linux/arm64 Neo4j 5.26.0，镜像索引摘要 sha256:5a015e53de1895e7eee1574ae0325cf8c4b89587222778108c594bdd45a474b5 与此前官方仓库云端拉取记录一致。此前已通过 1ms 下载 PostgreSQL 15.19；两个镜像已分别标记为原 Compose 镜像名称，未改 Compose 配置。

当前执行环境 Docker socket 仍受限，使用用户终端执行 bash scripts/check-dbs.sh，并将实际标准输出和退出码写入 /tmp/sensor-1.1-verify.log 供复核。Docker Compose v5.8.1、Docker Engine 29.10.2，独立测试项目两容器与临时卷实际创建、启动、停止并清理成功，退出码 0。pytest 7 passed、0 skipped、1 条 TestClient 弃用警告。双库就绪 200；停止 PostgreSQL 后 503 仅 postgresql=false，恢复后 200；停止 Neo4j 后 503 仅 neo4j=false，恢复后 200。存活接口及完整响应断言通过。标准前端 npm run build、Compose config -q 成功。真实 Docker 双库验收完成。未执行浏览器端到端演示，尚未开始 1.2。

**1.1 已通过验收。**

### 规划更新 · 增加版本管理与部署流水线

保留 1.1 验收结果。新增 1.1a、1.1b、1.7、2.7 和 3.7，均未执行。当前已通过 1/23 项，下一步为 **1.1a 建立 Git 版本基线**，随后执行 1.1b 和 1.2。最终交付前先完成 3.7 隔离演练，再执行 3.6。本次仅更新规划。

### 1.1a 建立 Git 版本基线 · 2026-12-21 · 验收通过

执行前确认当前项目及父目录均无所属 Git 仓库，在 `sensor-controller/` 执行 `git init -b main`。仓库不包含相邻资料或 Demo。当前只有本地空仓库，未暂存、提交、创建标签或配置远端。

补充 `.gitignore`，排除本地凭据、Python 缓存、覆盖率与构建产物、数据库目录及备份、上传、追踪和报告等。仅根目录 `.env.example` 作为配置模板保留；两个密码字段为空。保留依赖锁文件、迁移骨架和源码。为 `tests/fixtures/synthetic/` 下经过复核的 CSV、XLSX、JSONL 留出例外，其密钥、配置与日志仍被忽略。当前没有新增合成数据，也未复制真实资料。

新增 [GIT_BASELINE.md](GIT_BASELINE.md)，列出全部 30 个候选基线文件、工程复现入口、可复制的忽略规则验收命令，以及尚未执行的首次提交和标签建议。根目录 README 添加入口。

实际验证：

- `git rev-parse --show-toplevel` 为当前项目根目录；`git status --short --branch --untracked-files=all` 显示 `No commits yet on main`，30 个候选文件均未跟踪，且与基线清单逐一相符。
- `git ls-files --stage` 和 `git diff --cached --name-only` 均为空；`git rev-parse --verify HEAD` 非零，确认无提交；`git tag --list`、`git remote -v` 均为空。
- 基线文档的 `git check-ignore` 验收通过：40 个排除路径全部命中规则，10 个保留路径均未被忽略；另查 20 个配置、证书、缓存和数据扩展名变体，也均被排除。检查使用虚拟路径，没有读取或输出密钥。
- 对 30 个候选文件做凭据模式检查，未发现疑似真实令牌、私钥或含密码的连接串；测试文件中明确的合成连接串例外已人工复核。模式检查不能证明完全脱敏。现有配置模板和规划文档仍包含业务文件名与测点示例，对外分享前须复核授权范围。
- 本步骤只修改版本管理与说明文档。此前本会话复查的前端标准构建通过，后端为 6 通过、1 跳过；1.1 真实 Docker 双库通过记录保留。本步骤未重跑应用及数据库验收。

**1.1a 已通过验收，首次提交和标签仍待明确授权。当前已通过 2/23 项，下一步为 1.1b 应用容器化。未执行 1.1b。**

### 1.1b 容器化前后端应用 · 2026-12-21 · 验收通过

新增后端 Dockerfile、前端 Node 构建 / Nginx 运行的多阶段 Dockerfile、两份 `.dockerignore` 和 Nginx 配置。后端以非 root 用户运行，通过配置的数据库主机名连接；宿主机默认地址仍为 127.0.0.1。Nginx 托管前端，原样代理健康检查与 `/api` 路径，定期重新解析后端服务名，保留后端状态码和 JSON 错误。

Compose 增加 `app` profile，默认仍只启动双库，启用后启动四个服务。后端在容器网络使用 `postgres:5432`、`neo4j:7687`，API 不映射到宿主机；网页默认映射 127.0.0.1:18080。两库卷与上传卷分离，上传卷挂载 `/app/uploads`。现阶段没有业务上传接口，持久化验收通过容器内写入合成文件完成。环境配置由 Compose 注入，未复制或挂载 `.env`。根目录 README 更新启动、仅更新应用、停止、保留卷、HTTPS 终止方式及验收说明。1.1a 基线清单注明保留历史快照。

新增 `scripts/check-apps.py`，使用随机项目名、随机密码和随机回环端口，成功或失败均清理本次项目；`--browser` 在清理前暂停以便浏览器核验。1.1 脚本明确只启动双库，并固定宿主机连接地址、关闭继承的 profile，保留原有掉线及恢复断言。

可复制的复验命令，从项目根目录执行：

```sh
.venv/bin/python -m pytest -q backend
POSTGRES_PASSWORD=placeholder NEO4J_PASSWORD=placeholder docker compose config --services
POSTGRES_PASSWORD=placeholder NEO4J_PASSWORD=placeholder docker compose --profile app config -q
bash -n scripts/check-dbs.sh
.venv/bin/python -m py_compile scripts/check-apps.py
.venv/bin/python scripts/check-apps.py
# 浏览器演示：交互终端运行以下命令，打开打印的地址，检查三项状态并点击刷新，完成后回车。
.venv/bin/python scripts/check-apps.py --browser
```

实际结果：

- 先加 PostgreSQL 服务名配置回归用例，修复前 1 失败、1 通过，失败原因为主机固定为 127.0.0.1。修复后宿主机测试 8 通过、1 跳过；真实容器内启用双库测试为 9 通过、0 跳过、1 条 TestClient 弃用警告。容器内 `pip check`、`alembic current`、`nginx -t` 通过。新建 Linux 环境按固定依赖版本及 npm 锁文件安装成功，前端标准构建通过；保留 Ant Design 的 `use client` 构建警告。
- 默认 Compose 配置只列出 PostgreSQL、Neo4j，启用 app 后为四服务；配置及脚本语法检查通过。用真实 Docker 的 scratch 构建导出上下文核对，后端只有 8 个允许文件，前端只有 11 个允许文件，未包含本地配置、依赖缓存、日志或真实资料。
- 在独立项目从零使用 `--no-cache` 构建并启动，HTML、生成的 JS/CSS 资源均为 200；未知静态资源和隐藏配置路径为 404；未知 `/api/` 路径返回 FastAPI JSON 404，确认没有落到前端页面。经 Nginx 检查双库就绪 200，停 PostgreSQL 时 503 且仅 postgresql=false，恢复 200；停 Neo4j 时 503 且仅 neo4j=false，恢复 200，存活接口始终 200。
- 写入一条 PostgreSQL 合成记录、一个 Neo4j 合成节点和一个上传样例。仅重建、替换前后端容器，验证两个应用容器 ID 均改变，两库容器 ID 均未变，三份样例内容仍一致，健康代理恢复 200。随后重跑独立的 1.1 双库验收，9 通过、0 跳过、1 条弃用警告，逐库掉线及恢复仍通过。
- 浏览器控制工具连接超时，改用已有 Playwright 驱动本机 Chrome 159.0.8154.112 的临时无头会话。在 1440×900 下检查真实渲染及刷新：API 为运行中，两库为已就绪；点击重新检查后两接口重新请求成功、按钮退出加载状态、三项状态正常，控制台错误为 0。已查看实际截图。浏览器记录为 `.local/sensor-1.1b-browser.json`，截图为 `.local/sensor-1.1b-browser.png`。
- 完整验收日志为 `.local/sensor-1.1b-verify.log`，实际退出码 0。Compose 清理时出现未使用的 jobs 扩展未就绪警告，但容器、网络、三个卷及应用镜像标签删除均成功。另按项目标签复查本次三次尝试和嵌套 1.1 项目，确认这些测试资源均无残留；保留基础镜像缓存和诊断日志。

环境与中途修正：本次通过受控权限访问 Docker Engine 29.10.2 / Compose v5.8.1。首次构建在 Docker Hub 授权请求处超时，使用此前的 DaoCloud 通道下载三个公共基础镜像，逐一核对 Docker Hub 官方索引摘要与 linux/arm64 平台后添加本地官方名称标签，未改镜像配置。实际容器 Python 3.13.18、构建 Node 24.24.0 / npm 11.21.3、Nginx 1.30.9，数据库镜像仍为 PostgreSQL 15.19 / Neo4j 5.26.0。本次核对的基础镜像索引为：

```text
python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7
node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202
nginx:stable-alpine@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce
```

第二次尝试在应用替换后仍查询旧的随机网页端口，已中断并清理；修复为替换后重新获取映射端口，最终完整重跑通过。Docker 构建上下文也已收紧为文件允许清单并实测核对。首次浏览器检查因加载图标附加可访问名称而使精确按钮定位超时，改为按按钮标签匹配并等待加载状态退出，实际页面行为正常。首次与第二次诊断日志分别保留在 `.local/sensor-1.1b-attempt1.log` 和 `.local/sensor-1.1b-attempt2.log`。

尚未验证真实 HTTPS 网关、域名证书或远端部署；本步记录了终止 TLS 的方式，只完成本地 HTTP 验收。基础镜像系列标签可变，发布摘要固定留到 1.7。未提交、创建标签、推送或发布镜像。

**1.1b 已通过验收。当前已通过 3/23 项，下一步为 1.2 解析七张表并保留来源。未执行 1.2。**

### 1.2 解析七张表并保留来源 · 2026-12-21 · 实现完成，路径验收口径待确认

按用户指定，只读评估 `../csv-graph/graph_visualization_files_v3/extract_xlsx_schema_to_tree_v3.py`、该目录 README 和 `xlsx_extractor_v3_outputs/` 中相同的脚本。复用其三组 ID 表头别名、规范字段和来源行记录的设计，保留零值的显式 None 判断。未执行参考脚本或改写参考文件。原实现对上下文字段无边界向下填充、未拆分多 ID；图节点按设备名合并会跨路径，树属性保留首值，图属性异值没有逐值单元格来源，均未直接移植。参考项目的 `input.xlsx` 与约定工作簿校验值不同，验收仍使用约定的相邻工作簿。

新增 `backend/etl.py`，可独立通过 `python -m backend.etl` 运行，支持位置参数和 `SENSOR_WORKBOOK` 覆盖输入；输出默认位于忽略目录 `.local/etl/1.2/`。固定新增依赖 openpyxl 3.1.5 / et-xmlfile 2.0.0，默认环境因 PyPI DNS 不可用安装失败，受控权限安装成功；未升级其他依赖。更新后端 Docker 构建允许清单和 README。

解析行为：在前 50 行按别名识别表头及列位置；仅在对应的纵向合并范围内读取锚点，保留未合并空模块和空行边界，不任意向下填充。ID 按换行与顿号拆分、去空项与单独斜杠占位，保持大小写、下划线、内部文本和数值零。分别按完整五字段路径、ID、路径-ID 对去重，来源仍保留每一行。没有 ID 的设备也进入完整路径目录，结构不完整的行保留原文并报错。公式保留表达式，仅采用 Excel 已保存的缓存，不执行或重算公式。所有单元格原值、表头、坐标、数据类型、合并范围和锚点均可追溯；未映射列也保留。相同 ID 或路径的属性异值进入报告并保留所有候选与来源。

新增 26 个合成测试，覆盖三组别名及移动列、空模块与合并边界、未合并空白、横向合并、ID 拆分及零值、共享 ID、同名设备与完整路径去重、逐值冲突来源、前置标题、缺表头与重复别名、公式原文及缓存、未知列、私有输出目录、损坏文件、环境变量和 CLI 目标不符时的非零退出。先运行确认模块缺失，再实现；损坏文件用例先复现异常堆栈，再修复为退出码 2 的输入错误。

从项目根目录复验：

```sh
.venv/bin/python -m pip install -r backend/requirements.txt
.venv/bin/python -m pytest -q backend
.venv/bin/python -m pip check
.venv/bin/python -m backend.etl -o .local/etl/1.2
# 原验收：严格比较全部完整设备路径，目前预期退出 1，保留差异报告
.venv/bin/python -m backend.etl -o .local/etl/1.2 --expect 7 71 190 208
git check-ignore .local/etl/1.2/records.jsonl .local/etl/1.2/catalog.json .local/etl/1.2/report.json .local/etl/1.2/summary.json
```

实际结果：

- 宿主机 34 passed、1 skipped、1 条 TestClient 弃用警告；其中新增 ETL 用例 26 项全部通过，跳过项仍是未启用的真实双库测试。`pip check` 通过。另构建随机命名的独立后端镜像，禁网运行相同测试，同为 34 passed、1 skipped；只读挂载真实工作簿运行 ETL，与宿主机计数一致。临时容器和镜像标签已清理。容器验证日志 `.local/sensor-1.2-container.log` 的退出码 0 表示打包、合成测试、只读解析和正确报告目标差异均通过，不表示原 71 条完整路径目标已通过。
- 实际读取 7 表、210 条非空数据行，全部输出到 `records.jsonl`。完整路径 **73**、其中有关联测点路径 **71**、无测点路径 **2**、全局 ID **190**、路径-ID 对 **208**。原 `--expect 7 71 190 208` 退出码 **1**，唯一计数差异为 `path_count: expected=71, actual=73`，没有按目标删行或更改输入。独立按纵向合并和表头定位计算的计数也一致。
- 两条无测点路径均来自第 2 张工作表，第 **18**、**21** 行的 **I18、I21**；原 ID 为空。它们有完整设备层级，因此作为独立路径保留。详细路径名称、全部原值和源单元格留在本地 `report.json` 的 `unlinked_paths` 及 `records.jsonl`。`associated_path_count=71` 单独报告，不替代 `path_count=73`。
- 结构错误 0；9 条空 ID 行警告均保留原始行，其中只有上述两条路径完全没有其他测点关联。识别 20 处文本属性差异：设备功能 8、仪表功能 11、仪表名称 1；未自动统一或择一覆盖。4 个公式单元格都有已保存的缓存，原公式和缓存值同时保留。2 条真实空模块路径仍为 null。
- 导出 `catalog.json`、`report.json`、`summary.json` 和 `records.jsonl`，真实数据全部落在已忽略的 `.local/etl/1.2/`。输出报告、运行日志、临时编译产物均经 `git check-ignore` 确认不进入候选清单。参考项目两份脚本、参考输入及约定源文件执行前后 SHA-256 均一致；校验记录为 `.local/sensor-1.2-integrity.json`。约定工作簿校验值为 `cfdd674766f86d7bb861a6776d13192edb77857bfb57d6b5f7c22d06be44e2c2`。

原目标运行日志为 `.local/sensor-1.2-etl.log`；详细问题及差异见 `.local/etl/1.2/report.json`，表结构诊断和独立计数分别在 `.local/etl-profile.json`、`.local/etl-independent-counts.json`。未改写真实数据，未写入数据库，未实现或执行后续建模、图谱与问答步骤。

已向用户请求确认：文档中的 71 条路径是否指有关联测点的路径，同时保留全部 73 条完整路径及来源。**在获得口径答复前，1.2 不记为通过；当前仍为 3/23 项，停在 1.2，未进入 1.3。**

### 1.3 生成本体草稿与发布版本 · 2026-12-21 · 验收通过

用户本轮明确要求继续执行 1.3，按此指令推进，不再以 1.2 的口径问题阻塞本步。保留 73 条完整路径 / 71 条有关联测点路径两项统计及全部来源，没有将 1.2 原目标改记为通过，也没有删去无 ID 设备。

新增配置与数据库模块、本体规则模块、工作流 API、最小审核表单、首个 Alembic 迁移及隔离验收脚本。使用 PostgreSQL 的工作空间、导入批次、草稿、修改记录、发布版本五张业务表保存 JSONB 数据；上传原件使用独立上传卷。新增并固定 python-multipart 0.0.37，其他依赖保持现有固定版本。

- API 完成创建空间、上传、按表分页预览、字段映射、重新解析、生成及重算草稿、冲突候选选择、退回、确认审核、发布、版本及来源回查。原始单元格、公式缓存、锚点和行来源保留；映射不改写原件，原件改变或丢失时阻止重算与发布。无效上传和无效修改不留下已提交的半成品。
- 类型定义与实例分开，规则生成 Station、Unit、System、Module、Device、Sensor 六类，限制 CONTAINS / HAS_SENSOR 的端点类型。设备按完整路径区分，测点按版本内 ID 共享；空模块由系统直接包含设备。真实输入生成 73 个 Device、190 个 Sensor、208 条 HAS_SENSOR，保留两个无 ID 设备和全部 210 行。
- 所有修改校验当前修订号，并锁定关联批次与草稿；发布按工作空间行锁分配版本号。改映射会标记关联草稿过期、撤销审核，重算清空旧冲突选择；修改冲突处理同样撤销审核。解析结构错误、未解决冲突、过期映射、未审核或修订不符均拒绝发布。
- 发布创建新行，快照包含模型、映射、审核、冲突候选及处理理由、源文件校验值和完整来源记录。旧版本不依赖可变草稿，即使重算改了字段，也能独立回查旧选择。PostgreSQL 触发器拒绝发布版本和修改记录的 UPDATE、DELETE、TRUNCATE；API 无发布版本修改或删除入口。
- 每个空间有独立访问凭据，后端只存摘要；所有资源按凭据及空间绑定查询，跨空间凭据返回 403，当前空间请求其他空间资源返回 404。复合外键也限制跨空间关联。当前为本地演示访问方式，审核人是人工填写标签；正式账号、角色及生产审批仍需后续发布配置。
- 页面支持工作空间选择、上传、切表预览、改映射、查看六类实例数量、逐项处理冲突、填写审核人及理由、退回确认、查看历史版本与来源。切换空间清理旧显示，刷新后从 API 重新加载。Vite 开发代理增加 `/api`，容器继续使用已有 Nginx 代理。

可复制验证命令：

```sh
.venv/bin/python -m pip install -r backend/requirements.txt
.venv/bin/python -m pytest -q backend
.venv/bin/python -m pip check
.venv/bin/python -m alembic heads
(cd frontend && npm run build:offline && npm run build)
.venv/bin/python scripts/check-workflow.py
# 交互终端中，使用脚本生成的合成 XLSX 检查浏览器流程，回车后清理
.venv/bin/python scripts/check-workflow.py --browser
```

实际结果：

- 默认回归 **42 passed、3 skipped**，跳过为真实双库探针及两项 PostgreSQL 专用验证；1 条 TestClient 弃用警告，`pip check` 通过。新增工作流用例 10 项，覆盖审核门禁、映射失效、重算、退回、冲突修改、过期请求、重复发布、不可变历史、来源指纹及所有资源的空间隔离。首次用例确认模块尚缺，随后完成实现。
- 隔离项目应用 `0001_ontology_workflow` 迁移成功，`alembic current` 指向 head，`alembic check` 为 No new upgrade operations detected。真实 PostgreSQL 与双库可用条件下重跑全部后端测试，最终 **45 passed、0 skipped**；直接 SQL 更新及删除发布版本被数据库拒绝，两个并发发布获得不同且递增的版本号。
- 本机 HTTP 经 Nginx 完成合成工作簿上传、解析、生成草稿、冲突选择、审核、发布 v1；改映射后审核失效，重算并重新审核后发布 v2，v1 完整内容不变，零值及逐行来源保留。只替换 API 容器后，两个版本和旧快照仍可读取。
- 真实工作簿仅在本机隔离环境生成未审核草稿：210 行、73 条路径（71 条有关联测点）、190 ID、208 对均保留，20 处真实属性冲突阻止确认审核；未替用户作业务属性选择或发布真实本体。原工作簿及参考代码 SHA-256 均未改变。
- 前端标准及离线构建均通过，最终恢复标准构建产物。Chrome 159.0.8154.112、1440×900 下，以合成工作簿完成上传、冲突处理、退回确认、发布 v1、改映射、重算、重新审核及发布 v2；旧快照不变，切换空间清理数据、刷新保留当前空间均通过，控制台错误为 0，已查看实际截图。首次浏览器检查因嵌套 label 文本定位超时，读取实际可访问名称后改用 combobox 角色定位，完整复验通过，未借此跳过操作。
- 发布快照最后补齐冲突候选定义，增加旧版本候选及字段保持不变的断言后，再次创建独立环境复验，仍为 45 passed、0 skipped，HTTP 与数据保留检查均通过，完整验收退出码 **0**。两次测试项目均已按标签只读复核，容器、网络、数据库及上传卷、应用镜像标签全部无残留。

日志与资料：首次完整验证 `.local/sensor-1.3-verify.log`，最终验证 `.local/sensor-1.3-final-verify.log`；前端构建日志 `.local/sensor-1.3-frontend-build.log`、`.local/sensor-1.3-offline-build.log`；浏览器结果 `.local/sensor-1.3-browser.json`、截图 `.local/sensor-1.3-browser.png`。真实原件、导入内容、日志、合成浏览器输入及浏览器测试辅助脚本均未进入候选提交或构建上下文。使用方法与接口约定见 [本体工作流](../ontology-workflow.md)。

**1.3 已通过验收。当前已通过 4/23 项；1.2 原统计口径结论单独保留待确认。下一步为 1.4 将发布版本实例化到 Neo4j，尚未执行。未提交、推送或部署到远端。**

### 1.4 将发布版本实例化到 Neo4j · 2026-12-21 · 功能与集成验证完成，原设备总数指标未通过

按用户本轮指令执行 1.4，沿用已审核发布的不可变快照。新增 `backend/graph_store.py`、`backend/graph_api.py`、迁移 `0002_graph_materialization`、页面查询表单及隔离验收脚本；未新增依赖。发布内容、映射、审核和来源快照保持不可变，实例化状态、尝试记录及空间查询目标另表保存。

- Neo4j 建立实体、版本标记和两类关系的四项唯一约束，以空间、发布版本及稳定 ID 隔离。设备按完整路径区分，测点在版本内按原 ID 共享；六种标签和两种关系使用内部白名单，所有输入值使用参数。每批 200 项 UNWIND / MERGE，全部数据批次、来源引用、计数核对和提交标记位于同一个图事务。
- 状态区分已发布、实例化中、成功、失败。先在 PostgreSQL 认领并提交，再执行图事务；五分钟租期与执行 ID 防止并发和旧执行覆盖。按工作空间优先锁定，避免与发布、目标切换交叉锁定。跨库不使用分布式事务，图已提交而状态未完成时，可在租期后重复执行恢复；重复写入不增加节点或关系。
- 仅当前成功且实际图标记、计数通过核验的版本可切为查询目标；目标变更检查修订号，失败保留旧目标。重复尝试失败仍保留该不可变版本此前的成功图谱，数据库掉线明确返回 503。当前目标查询和显式旧版本查询均绑定空间与版本，不允许通过额外查询参数覆盖当前目标的版本。
- 提供系统、模块、设备名称及完整设备 ID 筛选、真实空模块筛选、分页和逐行来源回查。共享测点不合并同名设备路径，来源从同一发布版本的原始记录读取；只有设备 ID 时也能查看无测点设备的来源。页面支持实例化、重复执行、查看状态、设置目标、查询和来源展开，刷新后从服务端恢复状态。
- 为完整保留真实工作簿的 20 处描述差异，冲突处理增加显式“保留全部描述候选”，只允许仪表名称、仪表功能、设备功能三个文本字段，保存全部候选和理由。数值、单位及其他配置仍必须选择具体候选。隔离真实数据验证明确使用保留全部描述候选的测试策略及本地测试审核标签，不代表业务偏好或生产审批；测试发布版本随本次专用环境清理。

从根目录复验：

```sh
.venv/bin/python -m pytest -q backend
.venv/bin/python -m pip check
.venv/bin/python -m alembic heads
(cd frontend && npm run build:offline && npm run build)
.venv/bin/python scripts/check-graph.py
# 交互终端中暂停，以生成的合成工作簿检查页面，完成后回车清理
.venv/bin/python scripts/check-graph.py --browser
```

实际结果：

- 默认回归 **47 passed、6 skipped**；真实 PostgreSQL / Neo4j 隔离环境开启全部测试后为 **53 passed、0 skipped**，均有 1 条原有 TestClient 弃用警告。新增覆盖重复写入、发布与目标门禁、租期与执行隔离、跨空间和版本绑定、参数限制、真实事务中途失败回滚、真实并发认领及旧版本来源。`pip check` 通过。迁移实际升级至 `0002_graph_materialization (head)`，`alembic check` 为 No new upgrade operations detected。
- 真实 HTTP 经 Nginx 完成发布 v1、双次实例化、选择目标和查询。实际停止本次专用 Neo4j，v2 实例化返回 503，不能替换旧目标；重启后旧版本可读，v2 重试及重复写入成功，切换后仍可显式读取 v1 及其来源。仅替换 API 容器后，查询目标和图谱仍可读取。实际图事务中途故障用例确认未提交半批节点，重试恢复。
- 真实工作簿在本地独立测试空间发布并执行两遍，两遍均为 **294 个实体，其中 Device 73、Sensor 190；CONTAINS 103、HAS_SENSOR 208；关联测点的 Device 71**。两条无 ID 设备及来源均保留，可按设备反查。原目标要求 Device 总数 71，实际为 73，因此脚本在功能检查通过后明确报告 COUNT DIFFERENCE，并以 **1** 退出；没有删节点或改分类以满足数量。差异仍来自第 2 张表第 18、21 行的 I18、I21，详细路径只保存在忽略目录。
- 前端标准构建与离线构建通过，最终恢复标准产物；Ant Design 的 `use client` 警告仍在。Chrome 159.0.8154.112、1440×900 实测双次实例化数量不变、设置并刷新保留目标、系统/模块/设备过滤、空模块、共享测点、同名设备分路径、零值来源及无 ID 设备来源，控制台错误为 0，已查看实际截图。
- 真实原件 SHA-256 仍为 `cfdd674766f86d7bb861a6776d13192edb77857bfb57d6b5f7c22d06be44e2c2`，参考解析脚本 SHA-256 仍为 `4326fa05ffe63799971606bef5f38abdac98dd5510068644e7d73c5ad352e169`。真实数据、合成浏览器输入、日志、结果和截图均在已忽略的 `.local/`，构建允许清单只包含所需源码。
- 本次项目 `sensor14check41d583a93422` 的容器、网络、三个卷和应用镜像标签已清理，并按项目标签及镜像名称只读复核，无残留。保留基础镜像缓存与本地诊断资料，没有清空已有数据库。

资料：完整日志 `.local/sensor-1.4-verify.log`；真实计数与差异 `.local/sensor-1.4-counts.json`；浏览器结果 `.local/sensor-1.4-browser.json`、截图 `.local/sensor-1.4-browser.png`；前端标准与离线构建日志 `.local/sensor-1.4-frontend-build.log`、`.local/sensor-1.4-offline-build.log`。接口、状态及复验约定见 [图谱实例化](../graph-materialization.md)。

**1.4 功能及真实双库、浏览器验证完成；原“71 个 Device 总节点”指标未通过，保留差异，不记为整步验收通过。当前严格通过数仍为 4/23 项，1.2 与 1.4 的数量口径问题分别保留。未执行 1.5，未提交、推送或部署到远端。**

### 1.5 建立模拟运行数据库 · 2026-12-21 · 验收通过

用户明确要求继续执行 1.5，按此指令推进，保留 1.2 / 1.4 的设备数量差异结论。新增模拟规则服务、运行 API、独立模拟进程、三张 PostgreSQL 表、迁移 `0003_simulation` 及独立双库验收脚本。未新增依赖，沿用既有固定 Python 3.13 后端依赖、PostgreSQL 15.19 和 Neo4j 5.26.0。

- 通过受空间凭据保护的 API 为已实例化版本创建运行，核验图谱标记和计数，再从 Neo4j 复制测点配置与来源。运行固定工作空间、发布版本、快照校验值及配置；多个运行的数据和随机序列分开，之后切换查询目标不改变已有运行。所有查询及复合外键均限制空间、版本、运行及测点范围。
- 独立 `python -m backend.simulator --run-id ...` 进程默认每 5 秒提交一批，可指定运行种子及采样间隔、单批执行或固定批数退出。Compose 增加显式启用的 `simulation` profile，默认双库和 app 行为不变。模拟进程锁定运行行，一次事务提交全部读数、批次计数和下次时间；并发进程不能重复提交同一个到期批次，失败回滚，重启不丢序号。持续模式在数据库异常时重试，输出安全错误码。
- 模拟量按原配置量程生成，保留零值和常量量程；开关量只生成 0/1，并按原逻辑的明确映射展示状态，多测点说明按原 ID 选段，不执行文本逻辑。必要配置缺失或无效时写入明确的质量和 null，不根据阈值补造量程。接口支持暂停、恢复、后续指定值、缺测、坏质量、恢复自动生成及单批手工模拟注入，控制修改校验修订号。暂停不补造历史，恢复立即开始新批次。
- 读数表保存范围、原测点 ID、NUMERIC 值、带时区的采集及入库时间、质量、原因和固定 true 的模拟标记；建立范围时间、范围加测点时间及读数 ID 索引。数据库拒绝跨范围关联、质量/值不一致和非模拟标记。零与 null 分开保存。
- 批量最新值先过滤采集时间不晚于截止时点，再按每个测点独立排序；时间相同时以递增读数 ID 的后写入者优先。未来读数不覆盖历史，最新坏质量或缺测不回退成旧 good 值。无记录返回 null，超过过期秒数才标记 stale，相等时尚未过期。历史保留零值、缺测及重复时间，窗口最长 7 天，分页最多 1000 条；最新值最多 100 个互异测点。
- 阈值使用固定配置和 Decimal 比较，支持 LL/L/H/HH；默认严格越界，可创建 inclusive 运行以使边界相等也触发。校验已有阈值次序，明确返回缺失项；部分限值未越界只表示在已配置限值内。开关量返回状态文字、不套用模拟量阈值；坏质量、缺测、过期、缺配置均单列状态，不输出故障根因或实际设备指令。

从根目录复验：

```sh
.venv/bin/python -m pytest -q backend
.venv/bin/python -m pip check
.venv/bin/python -m alembic heads
(cd frontend && npm run build)
.venv/bin/python scripts/check-simulation.py
```

使用流程、正文示例、独立进程及容器启动命令见 [模拟运行数据库](../simulation.md)。创建运行、控制和查询均使用 `/api/workspaces/{workspace_id}/versions/{version_id}/simulation-runs` 下的接口；本步没有新增 1.6 的联调查询页面。

实际结果：

- 默认回归最终 **63 passed、7 skipped**；完整隔离环境开启真实双库和 PostgreSQL 专用验证，最终 **70 passed、0 skipped**，均有 1 条原有 TestClient 弃用警告。新增 17 项模拟相关用例，覆盖随机种子重放、量程/逻辑/配置不足、四级及边界阈值、零值、共享配置、时间相同、未来记录、坏质量、缺测、过期临界、历史分页、空间及版本隔离、输入校验、暂停恢复、覆盖、真实事务回滚与并发写入。
- 首次测试确认模拟规则模块尚不存在，随后完成实现。补充原始 JSON NaN / 正负 Infinity 用例时，实际复现默认错误响应二次序列化失败；改为数值校验直接返回安全的 422，未回显非法数值。最终默认与容器全量测试、经 Nginx 的实际 HTTP 请求均通过，非法批次没有留下数据。批次故障用例显式 flush 部分真实写入后抛错，验证回滚后行数和 tick 均不变。
- 专用 PostgreSQL 应用迁移至 `0003_simulation (head)`，`alembic check` 为 No new upgrade operations detected；实际检查两项读数索引及 observed_at / received_at 的带时区类型。真实并发事务只提交一个到期批次；不同 UTC 偏移表示的同一时点按后写入 ID 正确选值，数据库范围、质量及模拟标记约束实际拒绝非法 SQL。
- 在真实独立模拟容器中连续采样，最终记录前两批间隔 **5.200982 秒**；暂停后跨过采样周期 tick 不增加，恢复后指定值、缺测 null、开关状态正确。相同种子在新运行的独立进程中重放第一批值一致。逐级阈值、截止时间、重复时间、坏质量不回退、未来记录不覆盖、过期及零值均由真实 HTTP 断言。分别替换 API 和模拟容器后，读数、运行状态、覆盖和暂停均保留；暂停运行的单批执行写入 0 条。
- 真实工作簿只在本地隔离测试空间，以保留全部描述候选的明确测试策略发布并实例化，未选择业务偏好。独立模拟进程读取全部 **190** 个测点并写入一批显式模拟记录：**118 个 good、72 个 config_missing**；后者 **64 个缺量程、8 个信号类型缺失或无法识别**，值均为 null。缺配置没有被伪造为零或正常值。图谱仍为 73 个完整设备、71 个关联测点设备、190 个测点、208 条关联；原 71 总设备指标仍单独未通过。
- `pip check`、前端标准构建、Compose 配置及脚本语法检查通过；前端未改动，未新增浏览器交互。本步使用真实 API 和独立进程验证，不将其称作 1.6 的界面联调验收。Ant Design 的 `use client` 构建警告保持原状。
- 原工作簿 SHA-256 仍为 `cfdd674766f86d7bb861a6776d13192edb77857bfb57d6b5f7c22d06be44e2c2`，参考解析脚本仍为 `4326fa05ffe63799971606bef5f38abdac98dd5510068644e7d73c5ad352e169`。源码候选共 61 个，均未暂存或提交；日志、真实导入和模拟结果均留在忽略目录，构建允许清单只增加所需源码。
- 三次项目 `sensor15checkf00c68639559`、`sensor15check4fbcff2cec32`、`sensor15check8f6e0bf6857c` 均已结束清理；另按标签及镜像名称只读复核，容器、网络、三个卷和应用镜像标签均无残留。保留基础镜像缓存和本地诊断资料，未清空已有数据库。

日志：首次 `.local/sensor-1.5-verify.log`、事务补强后 `.local/sensor-1.5-transaction-verify.log`、最终 `.local/sensor-1.5-final-verify.log`；三次完整脚本均退出 0，最后一次包含 NaN / Infinity 修复验证。最终计数与缺配置原因 `.local/sensor-1.5-result.json`；前端构建 `.local/sensor-1.5-frontend-build.log`。这些结果只描述本地模拟验证，不是生产读数或生产审批。

**1.5 已通过验收，当前严格通过 5/23 项。1.2 / 1.4 的数量口径差异保持未通过结论。未执行 1.6，未提交、推送或部署到远端。**

### 1.6 打通第一条可演示查询 · 2026-12-21 · 验收通过

按用户本轮指令完成 1.6。新增组合查询 API、联调页系统/设备/参数选择器、模拟注入与结果展示、独立双库全流程验收脚本及说明文档。复用 1.4 图谱隔离、1.5 运行数据与规则，没有新增依赖、数据表或迁移，当前迁移仍为 `0003_simulation`。

- 服务端核验空间凭据、发布版本、运行及校验值，实际查询 Neo4j 取得测点及配置，再按选定测点 ID 一次批查 PostgreSQL。运行保存的配置与实际版本图谱、实体 ID 不一致时拒绝组合。直接用 Decimal 读数比较固定配置，不将浮点显示值重新用于计算，不调用 LLM 或外部模型。
- 同名设备先返回完整候选路径及空读数，调用者必须选择路径；按选定设备检查测点成员，不能仅凭共享 ID 查询其他路径。系统、设备、参数选择项来自相应版本图谱，空模块保留；配置来源保留共享测点的全部行，关联来源保留选定设备的行，原始记录从同一不可变发布快照读取。
- 结果包含版本、运行、设备路径、读数、单位、采集时间、质量、阈值与比较状态、原始单元格、文件及快照校验值、审核信息和模拟标记。无记录、坏质量、缺测、过期及缺配置均单列状态，不回退成正常值或零值。图谱或运行库不可用明确报错，不用旧缓存或空结果替代。
- 页面支持创建或明确选择该版本的模拟运行、模拟值/缺测/坏质量注入，注入后自动查询。有效期默认 15 秒，可显式调整。先确认实例化状态再请求选择项，未实例化阶段显示操作指引。切换系统、路径、参数或运行清空旧结果并取消过期请求；版本切换先卸载旧面板，不能复用其他版本的运行。刷新后保留空间，版本与运行需重新选择。
- 限制图谱选择项最多 2000 条路径、单次候选 100 条、测点 100 个、来源行 200 行、来源引用 1000 项，超限明确拒绝。接口不接受客户端提供的 Cypher、单位或阈值。两份构建允许清单同步加入所需模块。

从根目录复验：

```sh
.venv/bin/python -m pytest -q backend
.venv/bin/python -m pip check
.venv/bin/python -m alembic heads
(cd frontend && npm run build:offline && npm run build)
# 不需要私有台账的完整真实双库回归
.venv/bin/python scripts/check-query.py --synthetic-only
# 本地真实台账的指定测点；也可用 SENSOR_DEMO_ID 提供 ID
.venv/bin/python scripts/check-query.py --sensor-id aTIA4X51
# 交互终端中检查合成浏览器流程，回车后清理
.venv/bin/python scripts/check-query.py --synthetic-only --browser
```

实际结果：

- 新接口先由测试复现尚未注册路由的 404，再实现。新增 4 项组合查询用例，覆盖路径澄清、图谱配置加批量读数、共享来源、无读数、原始单元格、版本及空间隔离、测点成员、配置不一致、重复参数、零值、未来记录和坏质量。默认回归 **67 passed、7 skipped**；启用真实 PostgreSQL、Neo4j 及所有专用测试后 **74 passed、0 skipped**，1 条原有 TestClient 弃用警告。没有将默认跳过的用例当作真实集成结果。
- 独立环境实际迁移至 `0003_simulation (head)`，`alembic check` 为 No new upgrade operations detected，`pip check` 通过。新空间从导入、生成草稿、审核、发布、实例化、创建运行、模拟注入到组合查询全部经 Nginx 的真实 HTTP API 完成，未直接写数据库代替业务流程。未审核发布被拒绝，未实例化不能加载选择项。
- 合成数据注入 **38.2 ℃**，返回高限 **35 ℃**、级别 **H**、超出 **3.2 ℃**；同路径未写入测点明确无读数。同名设备两条路径未自动合并；共享测点区分当前关联来源和全部配置来源。发布 v2 后其高限为 40 ℃、新运行初始无读数，不能读取 v1 的运行；注入相同值后 v2 未越界，显式读取 v1 仍按 35 ℃ 比较。
- 实际停止本次专用 Neo4j 时组合查询为 503，而单独运行数据接口仍可读；恢复后实际停止专用 PostgreSQL，组合查询明确报错，存活探针仍为 200。逐库恢复并替换 API 容器后，两版配置、运行、读数和来源仍可读取。首次脚本在恢复后用当前时间继续断言越界，因超过默认 15 秒而正确返回过期；将持久化检查改为明确的历史截止时点后通过，没有更改默认过期规则或忽略过期状态。
- 真实台账在本地隔离测试空间使用“保留全部描述候选”的明确测试策略审核，未选择业务偏好。对 **aTIA4X51** 经接口注入 **38.2 ℃**，实际组合结果为高限 **35 ℃**、超出 **3.2 ℃**、H 级，来源原始行含对应 ID 及高限 35，读数与结果均标明模拟。注入前同一测点明确无读数。图谱仍保留 73 个完整设备、71 个关联测点设备、190 个测点和 208 条关联；前序 71 总设备指标差异未被改记为通过。
- 本机 Chrome **159.0.8154.112**，在 **1440×900、1280×800** 下完成合成 UI 全流程：导入、审核、发布、实例化、创建运行、明确选择同名路径、参数查询、无读数、模拟注入、查看阈值与来源、发布和切换版本、刷新和切换空间。实际拦截并延迟旧查询响应，切换参数或版本后再释放，旧响应没有恢复旧结果。版本运行不能混选，旧版本可显式读取；页面无横向溢出，控制台错误 0，已查看两份实际截图。测试手动场景显式设置有效期为 3600 秒，未修改页面默认 15 秒。首次浏览器定位超时后读取可访问树，改为按 combobox 实际名称定位，完整重跑通过。
- 前端标准与离线构建通过，最终保留标准产物；既有 Ant Design `use client` 警告仍在。另将 `SENSOR_WORKBOOK` 指向不存在的文件，运行 `--synthetic-only`，仍通过 **74 项真实双库测试** 和全部 HTTP / 故障恢复流程，完整退出 **0**，确认可重复入口不依赖私有资料。真实模式及浏览器完整验证同样退出 **0**。
- 原工作簿 SHA-256 仍为 `cfdd674766f86d7bb861a6776d13192edb77857bfb57d6b5f7c22d06be44e2c2`，参考解析脚本仍为 `4326fa05ffe63799971606bef5f38abdac98dd5510068644e7d73c5ad352e169`。66 个源码候选中没有真实导入、日志或截图，未暂存、提交或配置远端；真实结果只落在已忽略的 `.local/`。
- 项目 `sensor16check07bf037885fd`（首次诊断）、`sensor16checkd9868942c9bb`（真实及浏览器验收）、`sensor16check98dd98feac3a`（无私有资料合成验收）均已清理，并按标签及镜像名称只读核实：容器、网络、三个命名卷和应用镜像标签无残留。没有清空已有数据库，保留基础镜像缓存及本地诊断资料。

资料：首次诊断 `.local/sensor-1.6-attempt1.log`，最终真实及浏览器环境 `.local/sensor-1.6-verify.log`，无私有台账的完整回归 `.local/sensor-1.6-synthetic-verify.log`；真实结果 `.local/sensor-1.6-result.json`，合成结果 `.local/sensor-1.6-synthetic.json`；浏览器记录 `.local/sensor-1.6-browser.json`，截图 `.local/sensor-1.6-browser.png`、`.local/sensor-1.6-browser-1280.png`；构建日志 `.local/sensor-1.6-frontend-build.log`、`.local/sensor-1.6-offline-build.log`。接口及演示操作见 [第一条演示查询](../demo-query.md)。

**1.6 已通过验收，当前严格通过 6/23 项。1.2 / 1.4 的原数量口径差异继续保留。未执行 1.7，未提交、推送、发布镜像或部署到远端。**

### 1.7 持续集成与镜像发布 · 2026-12-21 · 实现及本地验收完成，远端接入待授权

用户要求继续下一项，按顺序执行 1.7；随后指定现有仓库 `https://github.com/BCTCB/sensor-controller`。通过 GitHub 连接器核对该仓库为空、公开、默认 main，当前连接具备仓库管理及推送权限，rulesets 为空。将用户提供的地址登记为本地 origin；本地仍无提交、暂存文件或标签，没有向 GitHub 写入源码、修改可见性或触发远端发布。GitHub CLI 另查为凭据失效，后续远端操作可使用已有连接或在需要时恢复 CLI 登录，不把 CLI 失效误记作仓库不可访问。

新增 `.github/workflows/ci.yml`、CI CODEOWNERS、门禁与镜像证据工具、干净前端构建记录、原生镜像发布工具、本地完整演练、固定工具及基础镜像清单、33 项 CI 测试和说明文档。应用运行依赖保持原样，仅新增 CI 专用 PyYAML 6.0.3；actionlint 1.7.12、crane 0.22.1 从官方发布下载并核对固定校验值。

- push、pull_request 和手工触发运行 backend / frontend / integration；三个上游成功后才可能进入 publish。默认 token 仅 contents: read，checkout 不保留凭据，只有发布 job 获得 packages: write，且绑定 private-images 环境。发布还需本仓库、受保护 main 或合规受保护版本标签、ENABLE_IMAGE_PUBLISH=true；Python 再核验提交与 checkout 一致，标签提交属于 origin/main。PR、fork、普通分支及手工触发不能发布。
- backend 运行单元及 CI 门禁，frontend 经 npm ci 后标准构建并记录源码版本。integration 使用独立真实双库和完整 1.6 合成 HTTP 回归，不访问私有台账。JUnit 不只看汇总数字，还逐个检查用例、状态和七个必需真实数据库验证项；单元阶段仅允许这七项延期，其他 skipped 拒绝。真实双库阶段任何失败、跳过、空报告或缺项均拒绝导出发布证据。
- 在实际测试容器上读取镜像身份并导出同一 Docker archive，发布阶段不重新构建。归档绑定单元 / 集成 JUnit、前端与合成结果、源码版本、平台、镜像及文件校验值、迁移 head。区分运行引擎索引 ID 与可移植配置摘要，支持 legacy / containerd，拒绝匹配平台不唯一；原生客户端从已测试归档推送，再按仓库摘要完整拉取、核对配置及 Docker 加载。源码无干净提交时仅记录 local_snapshot，这种包只能进入 127.0.0.1 演练仓库，不能冒充提交 SHA 发布到 GHCR。
- 目标包为 `ghcr.io/bctcb/sensor-controller-backend` 和 `ghcr.io/bctcb/sensor-controller-frontend`，正式标签为 `sha-<完整提交 SHA>`。发布前拒绝已公开包及内容不同的同 SHA 标签；新 GHCR 包按默认私有创建，之后核验可见性并确认匿名访问被拒绝。凭据仅在发布步骤注入，经 stdin 登录，临时配置结束删除。工作流暂未送入远端，ENABLE_IMAGE_PUBLISH 只写启用条件，未修改仓库实际变量或环境。
- Python、Node、Nginx、PostgreSQL、Neo4j 及本地 Registry 的基础镜像全部固定索引摘要，官方 HTTP API 核对六个索引及 linux/amd64、linux/arm64 条目。Actions 固定官方最新发布对应的完整提交 SHA。当前本地镜像为 linux/arm64，GitHub Ubuntu CI 配置为 linux/amd64，后者尚未实际运行，不记作多架构发布通过。

从根目录复验：

```sh
.venv/bin/python -m pip install -r backend/requirements.txt -r ci/requirements.txt
.venv/bin/python scripts/install-actionlint.py
.venv/bin/python scripts/install-crane.py
.local/bin/actionlint .github/workflows/ci.yml
.venv/bin/python -m pytest -q backend tests/test_ci.py
.venv/bin/python scripts/check-ci.py
```

实际结果：

- CI 门禁测试先确认模块不存在，再完成实现；最终 **33 passed**，覆盖失败、真实数据库跳过、汇总伪零、报告缺失/损坏、漏真实用例、合成证据不符、归档改动、源码不一致、不受信任事件/分支、配置摘要与索引差异、工作流权限和镜像固定。actionlint 实际退出 0。最终单元及门禁合计 **100 passed、7 skipped**，七项仅为随后在真实环境重跑的数据库专用用例；完整真实双库 **74 passed、0 skipped**，均保留 1 条既有 TestClient 弃用警告。
- 最终完整本地演练使用干净 npm ci + 标准构建、pip check、迁移 current / check、真实双库及 1.6 全部 HTTP / 故障恢复回归。迁移为 `0003_simulation (head)`，无模型差异，源文件及构建阶段一致性检查通过。原测试脚本新增真实 JUnit 严格门禁，不能凭 pytest 的成功退出码忽略 skipped。
- 在仅绑定回环地址、随机凭据的实际私有 Registry 中，通过额外真实 pytest 进程生成故意失败与 skipped 报告，合并保留原 74 项真实覆盖后交给同一发布工具。两种情况均退出 **2**、没有推送任何仓库，认证查询 catalog 始终为空。随后成功证据实际推送两个镜像，匿名读取被拒绝，认证后按摘要下载完整归档，配置摘要与测试产物一致，Docker 加载成功。最终完整脚本退出 **0**。
- 最终本地源码标识为 `local-f9e2f94b54de4676968520c4828f8d0f1f567a4f40635be9a5454c9e071b1365`，明确不是 Git 提交。临时私有仓库的后端摘要为 `sha256:918ed31ee583e7bfea08eff17cba6499c7129ab2402a6304e583944db2b4ccf1`，前端摘要为 `sha256:216343652a644e3663dad36dd39ed5b7b9695351d45b42789a2e0190c158edaa`；迁移为 0003，平台均 linux/arm64。它们只表示本地演练结果，不能替代 GHCR 摘要或 Actions 日志。
- 环境修正：Docker / Buildx 访问官方镜像端点出现错误 IPv6 地址超时，改用官方 HTTP API 完成摘要核对；仅为 Registry 预取校验值一致的公共镜像站副本，未修改 TLS 或全局 Docker 配置。Docker Desktop 守护进程无法访问终端侧回环端口，最初 Docker login 演练失败；改为官方原生 crane 客户端。随后发现 Docker containerd 索引 ID 与配置摘要不是同一标识，增加归档平台解析及针对性回归后通过。复用旧已验证归档的中途尝试仅作互通诊断，最终从最新源码重新完整验证。
- 本次双库项目 `sensor16check3f55bd7bf868`、`sensor16check1866b0ebb2be`，五次临时 Registry 项目及其卷均已清理；另按标签、名称和源码标识只读复核，测试应用镜像及原生拉取产生的镜像引用无残留。基础镜像缓存和忽略目录的证据归档保留；凭据目录删除，没有清空已有数据库。
- 候选源码 **79 个**，不含原件、导入、日志、镜像 tar 或截图。凭据模式检查未发现疑似真实令牌/私钥，不能证明完全脱敏；其中 **9 个文件**仍有已存在的业务文件名或任务示例，公开提交范围须确认。清单为 `.local/sensor-1.7-publish-review.json`。本地 origin 已设置，但仍没有首次提交、推送或 Git 标签。

资料：首次完整日志 `.local/sensor-1.7-verify.log`、登录诊断 `.local/sensor-1.7-registry-diagnostic.log`、原生互通诊断 `.local/sensor-1.7-crane-diagnostic.log`、最终完整日志 `.local/sensor-1.7-final-verify.log`；最终摘要 `.local/sensor-1.7-result.json`，证据包位于 `.local/ci/runs/96e0b0dfd988/`，含原始 JUnit、前端与合成结果、manifest 及镜像归档。官方基础镜像核对为 `.local/sensor-1.7-base-images.json`。启用与权限约定见 [CI 与私有镜像发布](../ci-release.md)。

**待验：经确认的首次源码提交/推送、公开范围或仓库可见性、远端分支/标签及环境保护、GitHub Actions 成功/故意失败日志、GHCR 实际私有镜像摘要与拉取结果。本地实现及演练通过，不记为 1.7 整步验收通过；严格通过数仍为 6/23。1.2 / 1.4 的原数量差异保留，未执行 2.1，未部署远端服务。**

用户随后明确选择“授权当前清单提交到公开仓库并试跑”，确认 79 个源码文件（含上述 9 个文件的已有业务元数据）可提交到公开的 BCTCB/sensor-controller，授权配置保护规则并试跑 GHCR 私有镜像发布。开始远端接入；以上本地验收记录保留，远端验收以实际运行结果补充。

#### 远端接入断点（按用户要求暂停）

公开仓库再次核对仍为空。首次尝试通过 GitHub 连接器创建 `.gitignore`，API 返回 HTTP 403 `Resource not accessible by integration`，未生成提交；账户显示 admin/push 权限不代表连接器具备相应写权限。浏览器备用通道初始化及建页超时，未进入可操作的仓库页面。原有 GitHub CLI 凭据失效问题仍待恢复。

用户因剩余 token 要求在合适位置暂停，故停在源码仍完整保留于本地、未暂存/提交/推送、未配置远端规则、未触发 Actions 或 GHCR 发布的位置。授权持续有效，下次无需再次确认同一公开范围及试跑授权。恢复时先解决可用的 GitHub 写入与管理通道，再进行首次提交、保护规则/环境/变量配置，以及真实 Actions 和私有镜像发布验收；不跳过远端验收，不推进 2.1。

本地续接清单为 `.local/sensor-1.7-resume.json`。严格通过数仍为 **6/23**，1.7 为本地通过、远端待验。

#### 恢复远端接入

用户要求从断点继续并完成提交、推送及私有镜像试发布。重新检查时 GitHub CLI 已自动刷新现有登录，BCTCB 账户的 repo / workflow 权限有效，仓库管理接口、Actions 权限和环境读取正常。改用 CLI 作为连接器写入 403 的替代通道，无需扩大现有授权；保持公开源码和私有镜像范围。仓库仍为空，Actions 默认令牌只读且不能批准 PR，尚无环境、变量或保护规则。开始首次源码基线和远端验收；实际结果随后补充。

2026-12-22 远端阶段：79 个复核文件已建立源码基线 `50d16c96bc4f82973fccb4a623ca3f65c49f7754` 并推送 main。首次 Actions [50919770745](https://github.com/BCTCB/sensor-controller/actions/runs/50919770745) 成功：100 项单元通过（7 项数据库用例随后重跑）、前端构建成功、真实双库 74 通过 / 0 跳过，合成 HTTP 回归通过。规则集 30166470 要求 main 经 PR、backend / frontend / integration 三项严格检查、线性历史且禁止删除和强推，无绕过者；目前只有仓库所有者，未虚构第二位审核人，必需批准数为 0。规则集 30166472 限制 v* 标签创建 / 更新 / 删除，仅仓库管理员可执行批准的标签操作。private-images 环境仅接受 main 分支和 v* 标签；默认令牌只读且禁止批准 PR。

故意失败分支 [50920040385](https://github.com/BCTCB/sensor-controller/actions/runs/50920040385) 实际 1 failed / 100 passed / 7 skipped，集成及发布未运行。真实数据库跳过分支 [50920040031](https://github.com/BCTCB/sensor-controller/actions/runs/50920040031) 实际 73 passed / 1 skipped，严格 JUnit 门禁抛出 test_evidence_rejected，发布未运行；两份临时工作树已清理，验收分支与日志保留。

受保护标签 v0.1.0-ci.1 的 [50920423125](https://github.com/BCTCB/sensor-controller/actions/runs/50920423125) 上游检查均成功，但发布被 private_package_required 拒绝。随后通过仓库临时包读取令牌核对：后端包在 23:03:51Z 首次创建为 public，匿名 manifest 可读取；前端未发布。此处实际行为与“新包默认私有”的预期不符，不能记为成功。立即将 ENABLE_IMAGE_PUBLISH 设为 false；[50922555568](https://github.com/BCTCB/sensor-controller/actions/runs/50922555568) 按创建时间、关联仓库、唯一版本及精确 SHA 标签校验后，仅软删除本次后端试验包，随后匿名访问被拒绝。

修复分支收紧发布前门禁：两份目标包必须已经存在且为 private，应用镜像不能用于探测新包默认可见性。增加 6 项直接执行发布入口的回归，覆盖缺失、public、internal、第二个包不符及两个 private 放行，现有 33 项与新增 6 项合计 **39 passed**。待确认无应用代码的包初始化与私有性，再经受保护 PR 和真实发布复验；1.7 仍未整步通过。

#### 当前续接状态：私有镜像目标待配置

[修复 PR #1](https://github.com/BCTCB/sensor-controller/pull/1) 的 push / PR 检查均成功，下载的实际报告为单元 **106 passed / 7 skipped**，真实双库 **74 passed / 0 skipped**；7 项单元跳过仍为在双库阶段执行的已知用例。PR 经普通 squash 合并进入 main，未使用管理员绕过，合并提交 `1c9cd36cdc56efbc2ea681a64fd8acf44c9c3d5f`；本地已同步。

合并后 main 的 [50923676707](https://github.com/BCTCB/sensor-controller/actions/runs/50923676707) 也已成功，backend / frontend / integration 三项全部通过；publish 因发布开关关闭而未运行。

随后两次不含应用代码的空白包初始化 [50923160701](https://github.com/BCTCB/sensor-controller/actions/runs/50923160701)、[50923286207](https://github.com/BCTCB/sensor-controller/actions/runs/50923286207) 仍实际得到 public，均在按唯一版本和精确 ci-private-bootstrap 标签校验后立即软删除并返回失败。第二次提交还补齐证据目录，但失败原因同样为实际可见性不符。未再次推送任何应用镜像。临时初始化工作流已确认为 disabled_manually，正式 ci.yml 为 active；独立无凭据检查确认后端应用试验标签与前端空白试验标签均被拒绝访问。

个人 CLI 的既有 repo / workflow 权限已足以提交、推送、管理保护规则并运行 CI，最初 403 阻塞已解决；包读取和清理使用仓库现有的临时 Actions 令牌，没有扩大个人令牌权限。已确认现有 REST / GraphQL 管理面没有包可见性变更入口；浏览器备用通道仍不可用。发布保持 **ENABLE_IMAGE_PUBLISH=false**，等待提供已配置为 private 且允许本仓库 Actions 写入的两个 GHCR 包地址，或另一个已授权的私有镜像目标。

远端证据集中在忽略目录 `.local/ci/remote/`：首次和修复后的 JUnit、前端/合成结果、故意失败/跳过日志、首次发布私有性拒绝日志、精确清理日志、两次空白初始化日志、服务器有效保护规则及工作流启停状态。最终续接清单仍为 `.local/sensor-1.7-resume.json`。**源码提交、推送、保护规则及远端检查已完成；成功私有镜像摘要和认证拉取仍待验。严格通过数保持 6/23，不记 1.7 整步通过，未执行 2.1。**

#### 个人账号初始化完成后恢复私有发布

用户按手动步骤，通过个人账号将空白占位镜像上传到 `ghcr.io/bctcb/sensor-controller-private-backend:bootstrap` 和 `ghcr.io/bctcb/sensor-controller-private-frontend:bootstrap`。本机使用现有 Docker 登录独立核对：两个 manifest 都能认证读取，摘要均为 `sha256:3ebf3bb2bd0cae351b68e8e603ddf944571193d7394e9c9700ec782852363500`，文件系统层数为 0；独立空凭据配置的匿名访问均被拒绝。原始资料与应用源码没有进入占位包。用户随后确认已在包页面完成 Private 与本仓库 Actions Write 设置。

正式发布工具改用这两个新目标，本地临时 Registry 演练仍使用原 rehearsal 路径；保留推送前两个包已为 private、同次测试镜像归档、严格双库零跳过、不可覆盖不同内容 SHA 标签、推送后私有性复核、匿名拒绝和完整摘要拉取等检查。正式结果新增实际 API visibility 字段。开始只读 Actions 权限核验和受保护发布复验，结果随后追加；此时仍不记整步通过。

只读 Actions 核验 [50958832910](https://github.com/BCTCB/sensor-controller/actions/runs/50958832910) 已成功：仓库临时令牌能读取两个新目标，API visibility 均为 private，两个包都只有初始化版本。修改后的本地门禁测试 **39 passed**，证据为 `.local/ci/remote/new-target-ci-gates.xml`、`manual-targets-actions-run.json`、`manual-targets-actions-private.json` 及对应日志。开始受保护 PR 检查，随后从合入 main 的提交试发布。

### 1.7 最终验收通过 · 2026-12-22 · GHCR 私有应用镜像发布

本条取代此前 1.7 的远端待验结论。用户确认已完成两个新私有包的 Actions Write 设置后，改用新目标的 [PR #2](https://github.com/BCTCB/sensor-controller/pull/2) 通过 push / PR 全部必需检查，以普通 squash 合入受保护 main，未使用管理员绕过。发布开关在检查成功后启用，合并提交 `2a80d29083200fdaf64095ac92155bbe9374b4af` 自动触发正式运行 [50959768198](https://github.com/BCTCB/sensor-controller/actions/runs/50959768198)。

- backend、frontend、integration、publish 四个 job 全部成功。单元及门禁 **106 passed / 7 skipped**；7 项是随后在真实双库执行的已知用例。正式真实双库 **74 passed / 0 skipped**，干净前端构建、pip check、迁移检查、合成导入至查询及故障恢复回归均通过。迁移为 `0003_simulation`，发布平台为 `linux/amd64`；不将 Mac 本地 arm64 演练称为远端多架构发布。
- 发布阶段加载同次集成测试导出的两份镜像，没有重新构建。后端仓库摘要为 `sha256:84d2e6bcec3c23fea08921b89b3b08e4e2bd512db1f2e9d5a0beee67e54567e1`，前端为 `sha256:2cca85d3e613c9ff46a8ce58c19e7500c337334e892183d66577f446fe4e5e55`。目标分别是 `ghcr.io/bctcb/sensor-controller-private-backend`、`ghcr.io/bctcb/sensor-controller-private-frontend`，标签均为 `sha-2a80d29083200fdaf64095ac92155bbe9374b4af`。
- 两个应用包推送前后 API visibility 均为 **private**；匿名读取均被拒绝。发布进程用临时仓库凭据按摘要实际完整下载镜像归档，配置摘要与被测试镜像一致，Docker 加载成功。正式结果 `release.json` 的 authenticated_pull / anonymous_pull_denied 均为 true，并保留实际 visibility 字段。
- 在本机再次独立读取正式标签及仓库摘要，配置、源码标签、迁移标签和平台均与报告一致；独立空凭据配置访问两个正式摘要均被拒绝。这里只读校验元数据，完整冷拉取证据来自发布 job，不混淆二者。
- 故意失败 [50920040385](https://github.com/BCTCB/sensor-controller/actions/runs/50920040385) 和真实数据库跳过 [50920040031](https://github.com/BCTCB/sensor-controller/actions/runs/50920040031) 的远端拒绝证据保留；目标切换未修改这些门禁。临时核验工作流已停用、干净工作树已清理，正式 ci.yml 和主分支 / 标签 / 镜像环境保护仍启用。没有将个人初始化 Token 写入源码或流水线，发布使用现有临时 GITHUB_TOKEN。

实际远端验收摘要为 `.local/sensor-1.7-remote-result.json`；原始证据位于 `.local/ci/remote/private-release-final/`，包含 JUnit、前端与合成 JSON、原始 release.json、完整发布日志、运行元数据以及 independent-registry-check.json。本地旧的 `.local/sensor-1.7-result.json` 继续单独保留，不将本地摘要当作 GHCR 摘要。

**1.7 已通过验收，当前严格通过 7/23 项。1.2 / 1.4 的原设备数量口径差异继续保留，不因本次发布更改结论。下一项为 2.1 检索评测基线，尚未执行；本次没有部署测试或生产应用。**
