# 1.1a Git 版本基线

2026-12-21，仓库边界为 `sensor-controller/`，不包含同级资料或 Demo。本地已初始化 `main`，尚无提交、标签、已跟踪文件或远端。以下是 1.1 工程及本步骤文档的候选基线，共 30 个文件。

本页保留 1.1a 验收时的清单快照。后续步骤新增或修改的文件以 `git status` 为准；本页末尾建议的首次提交命令仅覆盖此快照，提交后续成果时需另行复核并纳入其文件。

```text
.env.example
.gitignore
README.md
alembic.ini
backend/__init__.py
backend/main.py
backend/migrations/env.py
backend/migrations/script.py.mako
backend/migrations/versions/.gitkeep
backend/requirements.txt
backend/test_health.py
compose.yaml
docs/vibe-coding/01-business.md
docs/vibe-coding/02-agent.md
docs/vibe-coding/03-product.md
docs/vibe-coding/GIT_BASELINE.md
docs/vibe-coding/PROGRESS.md
docs/vibe-coding/README.md
frontend/index.html
frontend/main.tsx
frontend/offline.tsx
frontend/package-lock.json
frontend/package.json
frontend/style.css
frontend/tsconfig.json
frontend/tsconfig.offline.json
frontend/ui.tsx
frontend/vite.config.js
scripts/check-dbs.sh
scripts/check-local-dbs.sh
```

`.env.example` 的两个密码字段为空；后端固定依赖版本及前端锁文件保留。当前没有合成数据文件；未来生成并复核的 CSV、XLSX、JSONL 样例只允许在 `tests/fixtures/synthetic/` 中进入候选清单。该目录仍排除 `.env`、密钥、日志等文件。合成内容是否脱敏需要人工检查，Git 只能按路径判断。

忽略范围覆盖本地配置与凭据、依赖及构建输出、数据库目录和备份、上传及导入导出、报告、追踪日志，以及原始工作簿、PDF、CSV、Parquet。原始资料仍留在仓库边界之外。`.env.example` 和规划文档含已有业务文件名与测点示例；对外分享前需按授权范围复核这些文字。忽略规则不会移除已跟踪文件，后续须持续检查 `git ls-files`。本步骤的候选检查未发现疑似真实凭据，不能替代后续内容复核。

从项目根目录复查候选和跟踪状态：

```sh
git rev-parse --show-toplevel
git status --short --branch --untracked-files=all
git ls-files --others --exclude-standard
git ls-files --stage
git remote -v
```

检查应排除的路径，下面使用不存在的样例路径，不创建或读取秘密文件。输出应为每个路径对应的忽略规则：

```sh
git check-ignore -v --stdin <<'PATHS'
.env
.env.local
.aws/credentials
secrets/example.txt
private.pem
private.key
client.p12
.venv/bin/python
backend/__pycache__/main.pyc
.pytest_cache/v/cache/nodeids
frontend/node_modules/react/index.js
frontend/dist/index.html
frontend/build/index.html
frontend/coverage/index.html
frontend/tsconfig.tsbuildinfo
.local/state.json
data/postgresql/PG_VERSION
volumes/neo4j/data/neostore
pgdata/PG_VERSION
graphdata/neostore
uploads/original.xlsx
imports/raw.json
exports/readings.json
logs/api.log
traces/session.json
reports/evaluation.json
backups/database.sql
local.sqlite3
local.sqlite3-wal
database.dump
database.backup
original.xlsx
original.xlsm
original.pdf
original.csv
original.parquet
readings.jsonl
tests/fixtures/synthetic/.env
tests/fixtures/synthetic/private.key
tests/fixtures/synthetic/session.log
PATHS
```

检查应保留的模板、锁文件、代码和合成样例路径。以下命令应无输出并返回退出码 1，表示这些路径没有被忽略；样例路径不代表文件已经存在：

```sh
git check-ignore --stdin <<'PATHS'
.env.example
backend/requirements.txt
backend/migrations/versions/.gitkeep
backend/migrations/versions/example.sql
frontend/package.json
frontend/package-lock.json
tests/fixtures/synthetic/devices.csv
tests/fixtures/synthetic/workbook.xlsx
tests/fixtures/synthetic/readings.jsonl
tests/fixtures/synthetic/nested/devices.csv
PATHS
```

工程复现使用根目录 README 的安装与启动说明。已有环境的验收入口如下，真实双库测试创建独立 Compose 项目并在结束时清理本次测试资源；当前会话的 Docker socket 权限限制及既有通过日志见 PROGRESS.md：

```sh
.venv/bin/python -m pytest -q backend
(cd frontend && npm ci && npm run build)
bash scripts/check-dbs.sh
```

以下首次提交与标签命令仅为建议，尚未执行。获得提交授权后，先重新核对候选清单、排除项与内容，再按上列文件逐一暂存，避免包含之后产生的额外文件。`baseline-1.1` 标记工程基线，标签说明应注明其中包含版本管理文档。

```sh
git add -- .env.example .gitignore README.md alembic.ini compose.yaml \
  backend/__init__.py backend/main.py backend/requirements.txt backend/test_health.py \
  backend/migrations/env.py backend/migrations/script.py.mako backend/migrations/versions/.gitkeep \
  frontend/index.html frontend/main.tsx frontend/offline.tsx frontend/ui.tsx frontend/style.css \
  frontend/package.json frontend/package-lock.json frontend/tsconfig.json \
  frontend/tsconfig.offline.json frontend/vite.config.js \
  scripts/check-dbs.sh scripts/check-local-dbs.sh \
  docs/vibe-coding/README.md docs/vibe-coding/01-business.md \
  docs/vibe-coding/02-agent.md docs/vibe-coding/03-product.md \
  docs/vibe-coding/GIT_BASELINE.md docs/vibe-coding/PROGRESS.md
git diff --cached --stat
git diff --cached --check
# 在本地编辑器复核已暂存内容，避免将秘密复制到日志或聊天中。
git commit -m "chore: establish sensor controller engineering baseline"
git tag -a baseline-1.1 -m "Validated 1.1 engineering baseline with 1.1a version control documentation"
```
