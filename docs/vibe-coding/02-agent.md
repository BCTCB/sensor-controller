# 02 · 技术复现

按顺序复制下方代码块。每一步都包含独立的验收要求。

## 2.1　先固定检索评测基线

~~~text
在 sensor-controller 根目录执行 2.1「先固定检索评测基线」。先读 docs/vibe-coding/README.md 的共同约定及已有进度，沿用前序成果。
在 evaluations 中独立生成按完整路径分组的参考 ID 集合，保留来源以便抽查。预测端实际查询 Neo4j，A 只传设备名，B 传系统和设备名，不能把参考路径泄漏给预测端。逐组计算集合完全相等、误返、漏返及差集，输出本地 JSON 和可读报告。
验收：71 组中 A 命中 53、误返 55 项，B 命中 67、误返 10 项，两组漏返均为零。检查剩余四组主电机轴承的子模块差异。把增加模块或澄清作为独立策略 C，保留 A/B 原口径，不能将此指标称为问答准确率。
实际执行验收，更新 docs/vibe-coding/PROGRESS.md，报告结果后停止。
~~~

## 2.2　实现本体检索 MCP Server

~~~text
在 sensor-controller 根目录执行 2.2「实现本体检索 MCP Server」。先读 docs/vibe-coding/README.md 的共同约定及已有进度，沿用前序成果。
在 mcp_servers/ontology_server 使用 MCP Python SDK 建立独立只读进程。复用图谱服务，暴露 get_schema、search_entities、get_entity_properties、get_neighbors、find_paths、aggregate_entities、get_device_sensors。定义 JSON Schema、结构化结果、空结果和错误，限制跳数、条数、超时和属性白名单。由服务端绑定工作空间和版本，禁止传任意 Cypher。
验收：真实 MCP Client 经 stdio 初始化、列出七项工具并逐个调用。检查非法参数、过深遍历、同名候选和隔离，不能用直接调用 Python 函数代替协议测试。
实际执行验收，更新 docs/vibe-coding/PROGRESS.md，报告结果后停止。
~~~

## 2.3　实现智能问答数据 MCP Server

~~~text
在 sensor-controller 根目录执行 2.3「实现智能问答数据 MCP Server」。先读 docs/vibe-coding/README.md 的共同约定及已有进度，沿用前序成果。
在 mcp_servers/qa_server 建立第二个独立 MCP 进程，提供 get_latest_readings、get_history_readings、get_reading_statistics、check_thresholds、get_abnormal_sensors。复用第一阶段服务，从可信配置读取阈值，限定批量大小与时间窗口。统一实现客户端连接、工具发现、路由、超时、关闭和只读重试。
验收：同一客户端实际发现两个服务的 12 个工具，串联设备查询、最新读数和阈值判断。模拟一个进程退出，另一服务仍可用，错误不能被返回为正常读数。
实际执行验收，更新 docs/vibe-coding/PROGRESS.md，报告结果后停止。
~~~

## 2.4　编排 LangGraph 问答流程

~~~text
在 sensor-controller 根目录执行 2.4「编排 LangGraph 问答流程」。先读 docs/vibe-coding/README.md 的共同约定及已有进度，沿用前序成果。
用 LangChain 对接可切换的 Gemini、DeepSeek 适配器，另提供确定性测试替身。用 LangGraph 管理问题、意图、范围、候选路径、已选实体、时间窗口、工具结果、证据和重试次数。模型结构化提取条件，按需选用动态发现的工具。静态问题只查图谱，动态问题先定位再查读数。多候选暂停澄清，通过会话 ID 恢复，固定查询版本。限制调用预算，缺证据禁止补造。
验收：覆盖静态、动态、历史、同名澄清、无数据、模型超时和会话隔离。用脱敏样例验证外部请求内容。分别列出替身测试及具备凭据时真实模型的结果。
实际执行验收，更新 docs/vibe-coding/PROGRESS.md，报告结果后停止。
~~~

## 2.5　提供问答 API 和 Traces

~~~text
在 sensor-controller 根目录执行 2.5「提供问答 API 和 Traces」。先读 docs/vibe-coding/README.md 的共同约定及已有进度，沿用前序成果。
提供会话、提问、澄清续答、运行详情 API。每轮生成 trace_id，记录各节点耗时、工具名、脱敏参数、结果摘要、错误、重试、数据版本和证据引用。不要保存模型隐式思维过程、密钥或整批原始读数。回答中的数值和来源必须可以回查工具结果。
验收：通过 API 提问“润滑油油箱现在温度多少，超限了吗？”，核对第一阶段的固定样例。再验证无匹配、需要澄清、服务断开、重复请求和追踪隔离。
实际执行验收，更新 docs/vibe-coding/PROGRESS.md，报告结果后停止。
~~~

## 2.6　验证技术闭环

~~~text
在 sensor-controller 根目录执行 2.6「验证技术闭环」。先读 docs/vibe-coding/README.md 的共同约定及已有进度，沿用前序成果。
建立独立的端到端问答用例集，涵盖设备定位、单位、阈值、时间、缺测、同名歧义与拒绝无依据的诊断。分别评估实体定位、工具选择、数值正确性、证据完整性和澄清行为。记录模型、版本、样本数和失败样例，禁止复用检索分数作为模型成绩。
验收：提供一条命令启动隔离测试并运行第一阶段回归、真实双 MCP 集成和问答测试。分别报告通过、失败、跳过原因及可复现命令。
实际执行验收，更新 docs/vibe-coding/PROGRESS.md，报告结果后停止。
~~~

## 2.7　自动部署测试环境

~~~text
在 sensor-controller 根目录执行 2.7「自动部署测试环境」。先读 docs/vibe-coding/README.md 的共同约定及已有进度，沿用前序成果。
将双 MCP 服务和问答流程纳入 Compose 与持续集成。1.7 流水线通过且主分支镜像发布后，按摘要自动更新独立测试服务器。隔离网络、凭据、卷和项目名，串行执行迁移与更新，防止旧任务覆盖新版本。只用合成数据。
验收：在授权测试环境验证连续两个版本更新、数据保留、健康探针、双 MCP 和端到端问答。模拟新版本不就绪，验证停止推广、告警及恢复上一兼容版本。记录部署日志和版本，确认未操作生产环境。
实际执行验收，更新 docs/vibe-coding/PROGRESS.md，报告结果后停止。
~~~
