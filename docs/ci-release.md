# 持续集成与私有镜像发布 · 1.7

目标仓库为 `BCTCB/sensor-controller`。工作流使用 GitHub Actions，镜像目标为 `ghcr.io/bctcb/sensor-controller-backend`、`ghcr.io/bctcb/sensor-controller-frontend`。没有服务部署步骤；测试环境更新留给 2.7。

## 检查和发布

push、pull_request 及手工触发均执行检查。四个 job 分工如下：

| Job | 行为 | 镜像仓库权限 |
|---|---|---|
| backend | 固定依赖、actionlint、后端单元测试与发布门禁测试、pip check | 无写权限 |
| frontend | npm ci 后进行标准构建并记录源码版本及 Node/npm 版本 | 无写权限 |
| integration | 独立真实 PostgreSQL/Neo4j、全部后端测试、1.6 合成 HTTP 回归、双库故障恢复、导出实际测试的镜像 | 无写权限 |
| publish | 校验同次归档、私有性、提交及标签范围，推送并按摘要拉取核对 | 仅此 job 获得 packages: write |

默认 token 只有 contents: read。checkout 不保留 Git 凭据；Actions 全部固定完整提交 SHA。基础镜像固定经过官方索引核对的摘要，清单为 `ci/base-images.json`；两种架构的镜像存在性须在更新时重新核对。当前 CI 的 Ubuntu runner 发布 linux/amd64，Mac 本地演练记录实际 linux/arm64；没有将单架构验证称作多架构发布。

发布须同时满足：

- 三个上游 job 均成功，且所有报告和合成回归证据齐全；真实数据库报告中每个用例均成功、零 skipped，并包含七个必需的真实数据库验证用例。单元测试阶段只允许这七个已知数据库用例延期执行，其他 skipped 同样拒绝。
- 事件为本仓库的 push，分支为受保护的 main，或受保护的语义版本标签 vX.Y.Z / vX.Y.Z-预发布号；标签提交还必须属于 origin/main 历史。PR、fork、普通分支和手工触发只运行检查。
- 仓库变量 ENABLE_IMAGE_PUBLISH 为 true，使用 private-images 环境；该环境应限制部署来源为 main 和授权发布标签，并由仓库管理员配置保护。
- checkout 的完整提交 SHA 与流水线及归档一致；发布标签使用 `sha-<完整提交 SHA>`，不使用 latest，不覆盖内容不同的同 SHA 标签。

镜像在集成阶段仅构建一次；HTTP 验证完成后从实际运行容器取得 image ID，导出 Docker archive。发布阶段加载同一归档，不重新构建。归档记录 unit / integration JUnit、前端构建与合成回归 JSON、文件校验值、源码版本、平台、镜像配置 ID 和 Alembic head。发布前重新检查文件校验值、逐个测试状态、配置标签和镜像 ID；推送后记录仓库摘要，再按摘要实际拉取并核对配置 ID。两个 GHCR 包必须在推送应用归档前已经存在，且 API 可见性均为 private；不存在、公开或 internal 都拒绝。首次包初始化只允许不含应用代码的占位产物，并在确认私有后再启用发布。推送后再次核对 API 可见性及匿名拉取被拒绝。网络错误不能被当成私有性证明。

GITHUB_TOKEN 仅在发布步骤注入进程环境，通过 stdin 登录；Docker 登录配置保存在临时目录，步骤结束删除。无需在聊天、源码或 .env 中填写个人访问令牌。镜像包含源码允许清单，不包含上传卷、原件或私有回归结果。上传的 CI artifacts 使用明确文件清单，只包含合成验证和镜像证据；镜像归档保留 1 天，发布元数据保留 30 天。

归档分别记录 Docker 运行引擎 ID 和可移植的 config_digest。containerd 存储下的引擎 ID 可能指向包含构建证明的索引，因此先从归档按实际平台解析到配置文件；完整拉取后核对同一配置字节及其根文件系统引用，再通过 Docker 加载验证。源运行索引、配置摘要和发布仓库摘要都有独立记录。

目标仓库为 `https://github.com/BCTCB/sensor-controller`，已登记为本地 origin。

## 启用前的仓库配置

首次接入前核对目标仓库为空且公开。完成本地验收及 79 个文件的复核后，用户明确授权：“授权当前清单提交到公开仓库并试跑”。授权范围包括这批源码首次提交与推送、配置保护规则和 GHCR 私有镜像试发布。

原始工作簿、企业文件、真实导入和凭据均已忽略；9 个现有规划文档、进度记录及配置模板含业务文件名或指定测点示例，已列入用户确认的公开范围。仓库保持公开，应用镜像按私有包发布。

授权远端接入后，先完成源码复核和首次提交，再配置：

1. main 分支保护 / ruleset：要求 backend、frontend、integration 检查成功，限制直接写入，并启用相应审核及 CODEOWNERS 规则。
2. 发布标签规则：限制 v* 标签的创建和更新，避免任意分支创建发布入口。
3. private-images 环境：仅允许 main 和批准的版本标签，按团队实际人员设置环境保护；核对仓库 Actions 默认只读权限及允许 packages 写入的发布 job。
4. 先以不含应用代码的占位产物初始化 GHCR 两个包，核对私有性及与此仓库的 Actions 访问关联，再启用 ENABLE_IMAGE_PUBLISH。应用发布工具拒绝任何尚不存在的包，不依赖平台的默认可见性。
5. 在授权范围内执行成功和故意失败的试跑，保留 Actions URL、提交 SHA、两个镜像摘要、私有性和实际拉取结果。此步骤不部署应用。

远端授权前可使用 workflow_dispatch 检查路径的配置作为复核对象，但实际运行仍需要先将经授权的源码送入仓库。缺少保护规则、变量或有效凭据时保持发布关闭，不将本地演练记作远端发布通过。

## 本地复验

安装应用依赖及独立 CI 校验依赖，需要 Docker、Node/npm、htpasswd；Mac 的系统 htpasswd 可用，Linux 可准备 apache2-utils。

```sh
.venv/bin/python -m pip install -r backend/requirements.txt -r ci/requirements.txt
.venv/bin/python scripts/install-actionlint.py
.venv/bin/python scripts/install-crane.py
.local/bin/actionlint .github/workflows/ci.yml
.venv/bin/python -m pytest -q tests/test_ci.py
.venv/bin/python scripts/check-ci.py
```

完整演练在 `.local/ci/runs/<随机值>/` 保留证据。先运行与 CI 相同的单元门禁、干净前端构建及真实双库回归，严格检查零数据库跳过，再导出已测试的两份镜像。随后仅绑定回环地址创建带随机凭据的临时私有 Registry，实际生成故意失败及 skipped 的 pytest 报告，把它们送给同一个发布工具，确认发布被拒绝且仓库为空；成功证据才允许推送，匿名拉取必须失败，认证后按摘要拉取的配置 ID 必须与测试镜像相同。

本地工作区没有干净 Git 提交时，以明确的 local_snapshot 标识源码，不伪造提交 SHA；这种标识只允许推送到 127.0.0.1 的演练仓库，无法发布到 GHCR。临时 Registry、卷、登录配置和应用镜像引用在退出时清理，保留基础镜像缓存及忽略目录的报告。`--bundle <已有验证包>` 仅用于诊断本地 Registry 互通，仍会重新检查全部门禁；最终代码变更后需重新完整演练。

最终摘要为 `.local/sensor-1.7-result.json`，明确区分本地镜像摘要与尚未执行的 GitHub / GHCR 结果。本地网络无法访问官方镜像端点时，只有在官方索引摘要已核对后才可预取相同摘要的公共镜像站副本，不修改 TLS 校验或 Docker 全局配置。

Registry 推送与拉取统一使用固定版本、校验官方发布摘要的原生 crane 客户端，直接从同一主机访问仓库；Docker 负责已测试镜像的归档及拉取归档的加载核对。这样在 Docker Desktop 的宿主机 / 虚拟机网络分离情况下，回环演练仍与远端使用相同发布路径。按摘要拉取会实际下载完整镜像归档，核对其中配置文件摘要后再加载，不靠已有本地层冒充拉取成功。

设计参考：[GitHub Actions 最小权限与完整 SHA 固定](https://docs.github.com/en/actions/reference/security/secure-use)、[Docker 跨 job 传递已构建镜像](https://docs.docker.com/build/ci/github-actions/share-image-jobs/)、[GHCR 权限、默认私有与摘要拉取](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)、[原生 Registry 客户端 crane](https://github.com/google/go-containerregistry/tree/main/cmd/crane)。
