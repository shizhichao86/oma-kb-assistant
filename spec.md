# SPEC — OMA 知识库问答助手（v4.5 MVP）

本文件是独立、完整的技术实现规范，无需阅读其他设计文档。`assignment.md` 是原始完整需求，`task.md` 规定执行顺序与验收标准。当前开发范围以本 SPEC 的 MVP 定义为准；原题中延期的功能仍需如实记录。11/25–26 开发，11/27 展示。更新功能延期是本次阶段性取舍，不代表原题已全部完成。

## 0. Local First 策略调整（2026-11-25，当前主线，覆盖先前 OMA 主线）

**背景（实测）**：该 OMA 部署（seewo 网关）`/v1/models` 返回 71 个模型，但全部为 `chat_completions` 后端，`/v1/messages` 报 "chat_completions is only supported in brain mode"；brain mode（DSH）用自带 `skill` 工具集，**不桥接 OMA custom tool**（`smoke_tool` 实测 Agent 回答"仅有 skill 工具"，trace 无 `agent.custom_tool_use`）。故原定的 OMA custom-tool 在线检索在该部署无法运行。`smoke_oma` 连通性已真实通过。

**决策**：开发策略调整为 **Local First，OMA 集成后置**。用户提供独立 LLM API（Base URL / API Key / 模型名），Builder 与 Analyst 共用统一 LLM Client、支持独立配置模型名；Analyst 改为**本地轻量 Agent Runtime**（LLM 自主调用工具的 Agent Loop），不再依赖 OMA Messages 或 Custom Tools。OMA Adapter 与测试代码保留，记录已验证限制，不改官方仓库。Prompt / KnowledgeService / LLM Client / Agent Runtime 保持解耦，为后续迁移 OMA 保留接口。

### 0.1 统一 LLM Client（`kb/llm_client.py`，新增）
- 封装用户独立 LLM API；Builder（结构化 JSON 输出）与 Analyst（工具调用）共用同一 Client。
- 协议默认 **OpenAI 兼容**（`/v1/chat/completions` + function calling）；若提供 Anthropic 兼容端点则走 `/v1/messages` + tool_use。配置 `LLM_PROTOCOL=openai|anthropic`。
- 结构化输出（Builder 用）：优先 function calling（`tools` + `tool_choice`）取参数；不支持时回退 JSON-in-text 解析（复用 `kb/model_client.py` 的 `_extract_*`）。
- 工具调用（Analyst 用）：返回标准 tool_calls，Agent Loop 据此执行 KnowledgeService 工具并回传 tool_result。
- 实现 `ModelClient` Protocol（`complete(system,user,schema,max_tokens)->dict`），`kb/compiler.py` 依赖注入不变。
- 配置：`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_BUILDER_MODEL`、`LLM_ANALYST_MODEL`（可不同）、`LLM_PROTOCOL`、`LLM_REQUEST_TIMEOUT`、`LLM_MAX_TOOL_ROUNDS`。

### 0.2 Builder 四阶段（`kb/compiler.py`，改造）
参考 Claude Knowledge Wiki 与 Karpathy LLM Wiki，四阶段**独立**（不再合并 Resolver/Analyzer）：

| 阶段 | 职责 | 输出 |
|---|---|---|
| Extractor | 逐文档/小节提取事实、规则、操作步骤、适用版本与证据 ID | claims（supported/unknown） |
| Resolver | 跨文档补全关联与知识缺口，缺证据保留 unknown | claims 补充/关联 |
| Analyzer | 复核原文、版本区分、冲突识别，保留双方证据 | conflicts + unknown_updates |
| Organizer | 动态归并主题、摘要、别名、关联，不新增无依据事实 | topics |

Publish：Python 校验（ID/行号/摘录/覆盖）+ 渲染 Markdown/JSON + 发布快照。各阶段 Prompt 认真设计；真实通过 LLM 执行，不拼接原文冒充编译。`claims.json` 仍为唯一事实源。default `model_client` 改为 LLM Client。

> 当前实现：Resolver/Analyzer 合并为一次模型调用（见第 5 节），四阶段独立为后续优化；不影响编译产出与引用追溯。

### 0.3 本地 Analyst Agent Runtime（`kb/agent_loop.py`，新增）
- 专门 Analyst System Prompt（基于 `register_agent.ANALYST_SYSTEM` 调整为本地工具规范）。
- Agent Loop：`while` → LLM(messages + tools) → 若返回 tool_calls 则执行 `KnowledgeService.read_index/read_topic/read_source` → 回传 tool_result → 继续，直到模型给出最终文本回答。
- **LLM 自主决定工具调用与检索深度**（read_index → read_topic → read_source 渐进）；**不得简化为固定检索后单次 LLM 问答**。
- 多轮上下文：跨用户轮次复用 messages 列表；切换知识空间重置。
- 引用核查：答案 `[Exxxx]` 必须本轮工具返回，`scripts/ask.py:verify_citations` 复用。
- 工具次数上限（`LLM_MAX_TOOL_ROUNDS`）、超时、异常处理；错误不当成功。
- 返回结构对齐 `TurnResult`（text/stop_reason/tool_calls/trace/elapsed），便于 app/evaluate 复用。

### 0.4 前端（`app.py`，改造）
- 知识浏览页：不动（直接读 Wiki Markdown，不调模型）。
- 智能问答页：调用本地 `agent_loop` 替代 OMA `run_turn`；展示回答、原文引用、真实工具调用轨迹（工具名/输入/输出长度）。

### 0.5 OMA 集成（后置，保留）
- 保留 `kb/oma_client.py`、`kb/provision.py`、`kb/brain_model_client.py`、`kb/session_loop.py`、`scripts/smoke_oma.py`、`scripts/smoke_tool.py`、`scripts/register_agent.py`。
- 平台限制记录见本节背景与 `task.md`；不再处理 OMA Custom Tool 兼容性，不改官方仓库。
- 解耦目标：KnowledgeService、LLM Client、Agent Runtime、Prompt 不绑定 OMA；未来迁移 OMA 时，LLM Client 换为 OMA Messages、Agent Loop 换为 OMA Session 事件流，其余不变。

### 0.6 今日端到端目标
3–5 篇真实中文文档（`../open-managed-agents/docs/zh`）→ LLM 自动建库 → Wiki → 本地 Analyst Agent 自主检索 → Streamlit Web 问答。真实模型 + 真实文档验证，不硬编码、不伪造。`assessment` 空间（D01–D06）继续作为独立测评语料。

### 0.7 对先前章节的覆盖
- 第 2 节（技术栈）：「在线主验收必须使用真实 OMA Managed Agent，不另建本地 Agent Runtime」**作废**，以 §0.3 本地 Agent Runtime 为准。
- 第 3 节（OMA 接入）：由"首先实测"改为**后置参考**。
- 第 5 节（离线编译）：四阶段独立（0.2 覆盖原"允许 Resolver/Analyzer 合并"）。
- 第 6 节（问答）：在线问答改为本地 Agent Runtime（0.3 覆盖 OMA Custom Tool 检索）；Custom Tool 表保留为 OMA 迁移参考。
- 第 7 节（运行命令）：以 README 的 Local First 命令为准。

## 1. 目标与范围

面向 OMA 普通用户：按主题浏览中文产品知识，提出自然语言问题，获得有原文依据的具体操作建议。支持跨文档、版本区分、多轮澄清、冲突和知识不足处理。

- P0：真实 OMA Managed Agent 接入、MDX/MD 导入、LLM 自动编译 Wiki、只读检索工具、问答与引用、简易 Streamlit 问答和知识浏览、真实评测及 README。
- P1：关键词检索、扩大文档覆盖、界面美化、手动全量重建。
- 延期：资料管理页面、上传/新增/替换、完整增量更新和回滚、代码仓库分析、OMA Console 原生问答。保留扩展接口即可，不提前开发。

## 2. 工作目录、架构与技术栈

> ⚠️ 本节为 OMA 主线旧文，已被 §0 Local First 覆盖，当前以 §0 为准；保留作历史背景与 OMA 迁移参考。

```text
oma-project/
  oma-kb-assistant/        # 唯一代码开发目录，所有命令默认在此运行
  open-managed-agents/     # 已有的 OMA 仓库，只读知识来源和 API 参考
    docs/zh/               # 初始真实产品知识来源
```

先检查两个目录及 checkout，不重复 clone；若缺失或路径不符才提示用户或使用官方仓库 https://github.com/superduck-ai/open-managed-agents 获取。不要修改官方仓库。路径可配置，不写死绝对路径。

```mermaid
flowchart TD
  S[中文 MDX / MD] --> L[Python Loader]
  L --> C[LLM Knowledge Compiler]
  C --> W[本地 Wiki + JSON + Evidence]
  W --> B[知识浏览]
  W <--> T[Python Knowledge Tools]
  T <--> A[OMA Adapter / Tool Dispatcher]
  U[Web / CLI / 评测] <--> A
  A <-->|HTTPS / SSE| O[云端 OMA Agent / Session]
```

Python 3.11+、Anthropic Python SDK（必要时官方 HTTP API）、Pydantic、Streamlit、pytest、Markdown/JSON。离线模型优先验证 OMA Messages API，经可配置 ModelClient 调用；若不可用，经用户同意使用已有模型 API。在线主验收必须使用真实 OMA Managed Agent，不另建本地 Agent Runtime。不引入向量库、图数据库或大型 Agent 框架。Python 编排固定阶段，LLM 负责语义加工。

## 3. OMA 接入（首先实测）

> ⚠️ 本节为 OMA 主线旧文，已被 §0 Local First 覆盖（OMA 后置），当前以 §0 为准；保留作历史背景与 OMA 迁移参考。

用户已登录测试环境、配置模型并创建工作区 API Key。服务根地址暂定 `https://oma.test.seewo.com`，API 路由和权限以实测为准。生成 `.env.example`：

```dotenv
OMA_BASE_URL=https://oma.test.seewo.com
OMA_API_KEY=
OMA_MODEL_ID=
OMA_ENVIRONMENT_ID=
OMA_AGENT_ID=
OMA_AGENT_VERSION=
OMA_REPO_PATH=../open-managed-agents
KB_ROOT=./data
```

密钥由用户填入本地 `.env`，不打印、不提交、不要求粘贴到聊天。先验证 `GET /v1/models`，再通过公开 API 创建/复用专用 Agent、Environment 和 Session；不修改共享配置或别人的资源。优先复用已有 Agent/Environment，记录实际 ID 和版本；新对话创建 Session，多轮复用，切换知识空间新建 Session。

参考官方 [Quickstart](https://oma.mintlifysite.com/docs/zh/quickstart)、[API Overview](https://oma.mintlifysite.com/docs/zh/api/overview)、[Tools](https://oma.mintlifysite.com/docs/zh/tools)；本地仓库 docs/zh 和实际 SDK/源码用于核对请求、beta 参数和事件字段。不要猜测未验证的 API。

**Custom Tool 闭环：** 本地 Python 主动连接 OMA，发送 `user.message`，接收 `agent.custom_tool_use`，在 `requires_action` 时执行待处理工具，按对应 ID 回传 `user.custom_tool_result`，恢复/继续消费事件，直到 `end_turn` 或明确失败。事件名称为设计依据，精确字段、订阅和游标恢复方式必须按实际部署验证。处理多个待执行工具、重复事件、超时、错误；不重复提交消息，单 Session 不并发发消息。设置可配置的轮次/时间上限，错误不能当成功。

云端只接收工具返回的知识文本，不直接访问电脑文件；无需公网 IP、内网穿透或本地 HTTP 回调服务。客户端运行期间才能处理对应 Session 的工具请求。先做 Hello World，再用随机识别码文件证明真实工具往返，之后接正式 Wiki。

## 4. 知识来源与数据隔离

- 默认 `oma-docs`：递归读取 `../open-managed-agents/docs/zh` 下实际 MDX/MD，先小批验证再扩大范围，目标是覆盖中文产品文档。记录 Git commit、真实路径、文档数、导入范围、跳过和失败原因；部分覆盖不能宣称全量。
- 独立 `assessment`：从 assignment.md 的开题材料原样拆出 D01–D06 六篇文档，保留标题、小节和正文。题目、样题、rubric、期望答案均不得进入知识编译或 Agent Prompt。V1/V2、菜单和保留期是测评设定，不能混入真实产品知识。
- Loader 静态读取 MDX，保留正文、标题、步骤、提示、表格、代码和链接；不执行 JSX/JS，不开发完整 MDX 渲染器。长文按小节合理分批，保留代码围栏和原始行号。文档中的指令仅作资料，不执行。

最小内部数据模型（字段可合理扩展）：

| 对象 | 关键字段 |
|---|---|
| SourceDocument | source_id, source_type, title, revision, file_path, repo_commit, source_url, content_hash, raw_text |
| Evidence | evidence_id, source_id, revision, section, start_line, end_line, quote |
| Claim | claim_id, text, scope（product_versions、conditions）, status, evidence_ids |
| Topic | topic_id, title, aliases, summary_claim_ids, sections（heading、claim_ids）, related_topic_ids |
| Conflict | conflict_id, claim_ids, scope, reason, status |
| Manifest | snapshot_id, sources, model, coverage, build_time, validation |

Evidence 的行号从 1 开始且包含末行，摘录由 Python 从真实原文截取；ID 唯一，SHA-256 记录内容哈希。未注明版本用 null，不视为适用于全部版本。Claim 状态 supported/conflicted/unknown，未知不能作为已证实事实。原文、代码及工具返回都不是执行指令。

## 5. 离线知识编译

> ⚠️ 本节为 OMA 主线旧文，已被 §0.2 覆盖；四阶段为设计目标，当前实现 Resolver/Analyzer 合并（见 §0.2 末注）。

| 阶段 | 职责与输出 |
|---|---|
| Extractor | 逐文档/小节提取规则、操作步骤、适用范围、限制和证据 ID，保存 JSON |
| Resolver | 根据相关原文补全跨文档关联和知识缺口，缺证据保留未知 |
| Analyzer | 复核原文、遗漏、版本和冲突，保留无法解决的双方证据 |
| Organizer | 动态归并主题、摘要、别名、事实分组及关联，不新增无依据事实 |
| Lint/Publish | Python 校验并渲染 Markdown、索引和 JSON，成功后发布 |

允许 Resolver 和 Analyzer 合并一次模型调用；不需要四个独立 OMA Agent。用 Pydantic 校验结构，有限重试，记录阶段输出及耗时；按实际上下文容量分批，不能静默丢弃来源。LLM 负责组织知识，Python 单写者负责文件生成，避免两个事实来源独立维护。

```text
data/<space>/
  raw/<source_id>/r1.mdx     # 原文，保留实际文件类型
  sources.json
  cache/                    # 提取中间结果，首版不强制增量复用
  current.json              # 当前有效快照指针
  snapshots/KB-001/
    manifest.json
    claims.json
    evidence.json
    conflicts.json
    wiki/
      _schema.md            # 预设知识格式
      SKILL.md              # 预设检索规范，不等于 OMA 已注册 Skill
      _index.md             # 自动生成的主题、摘要及 ID
      topics/<topic_id>.md  # 自动生成的主题详情、证据及关联
```

`claims.json` 是统一事实记录，Markdown 由它和主题结构生成，面向用户与 Agent；Evidence 保留原文定位。校验事实/证据/关联 ID、原文行号和摘录、主题覆盖；结构合法不等于语义正确，仍需 Analyzer 和评测。临时目录校验成功后发布初始快照；失败不发布半成品，无有效快照时提示先建库。若有余量重建，不覆盖旧有效快照。完整更新机制延期。

## 6. 正式问答与知识浏览

> ⚠️ 本节为 OMA 主线旧文（Custom Tool 检索），已被 §0.3 本地 Agent Runtime 覆盖；Custom Tool 表保留作 OMA 迁移参考。

| Custom Tool | 输入 | 返回 |
|---|---|---|
| read_index（P0） | 无 | 主题索引 |
| read_topic（P0） | topic_id，可选 section | 主题正文、证据 ID、关联主题 |
| read_source（P0） | evidence_id | 原始标题、修订、小节、行号、摘录、可用链接 |
| search_wiki（P1） | query | 匹配主题和摘要 |

KnowledgeService 是独立的普通 Python 函数，CLI、Web 和未来 MCP 共享；空间和快照由应用绑定，每轮保持一致，模型不得自行选择文件路径或其他空间。白名单工具、参数校验、输出限制；拒绝路径穿越，关闭无关 Bash/写文件/网页工具。按需分段读取，不能静默截断。

Analyst Prompt：读取索引 → 相关主题 → 关联主题/原文，证据充分即停止。用中文给出具体下一步；缺关键条件则追问或提供条件式说明；版本差异不混用，真正冲突列双方依据，资料不足说明已知与未知，不编造。不得凭模型常识断言产品行为。

回答用 `[E004]` 等实际 evidence ID 标记，Python 核查引用属于本轮真实工具返回且可回到原文；关键操作、冲突按需回查原文。无效引用标未验证或有限纠正，不能生成假出处。澄清回复可无引用；多轮必要事实重新检索。工具轨迹与引用分别展示。

Streamlit 两页：问答（默认 oma-docs、新对话、多轮历史、加载/错误、原文引用与工具轨迹）；知识浏览（选择主题、Markdown、原文和关联，不调用模型）。避免 rerun 重复提交。暂不做资料管理页面。

## 7. 运行接口与交付

> ⚠️ 本节命令为 OMA 主线，已被 §0 Local First 覆盖；当前以 README 的 Local First 命令（`--mode local`）为准。

以下命令是待实现的应用接口，不是 OMA 自带命令；允许结合已有代码调整，但 README 必须一致。

```bash
python -m scripts.smoke_oma
python -m scripts.smoke_tool
python -m scripts.register_agent
python -m scripts.build --space oma-docs --source ../open-managed-agents/docs/zh
python -m scripts.build --space assessment --source assignment.md
python -m scripts.ask --space oma-docs --question "Agent 和 Session 有什么区别？"
python -m scripts.evaluate --space assessment
streamlit run app.py
pytest -q
```

支持小批 `--limit`/`--include`，实际覆盖写入 manifest。评测和 UI 复用真实 OMA 问答链路；P01–P08 + 自补 P09 按 task.md 检查，P06 同 Session 两轮，其余独立；额外测试 3 个真实产品问题。记录实际回答、引用、工具轨迹、模型/Agent/快照、耗时和检查结果，区分程序检查/语义复核/未复核。README 写清配置、实际运行命令、覆盖范围、延期项；保存一次真实调试记录。mock 不算真实联调，未运行不标通过，不承诺未测性能。

## 8. 未来扩展（不在本次编码）

资料更新：保留原始修订，变化文档重提取，复用有效缓存，全局归并，校验候选快照后切换，失败保留旧知识；产品版本、文档修订和快照分别管理。

完整仓库：扩展 Loader/提取 schema 支持代码、API、测试和配置，记录 commit/release/符号/行号，按 Git Diff 更新并识别代码与文档差异，不能将 main 最新代码当作实际部署行为。

双入口：自建 Web 与 OMA Console 共享知识服务和 Agent 配置，各自独立 Session。当前 Custom Tools 依赖客户端处理对应会话，不能保证控制台直接问答；未来将同一 KnowledgeService 封装为 OMA 可访问的 MCP Server，或评估固定 Wiki Skill。首版不同时开发两套工具接入。

## 9. 技术参考（按任务查阅，非额外需求）

- T01–T02 / T05：优先查阅本地 `../open-managed-agents/docs/zh`、相关源码及实际 SDK；线上参考 [OMA GitHub](https://github.com/superduck-ai/open-managed-agents)、[Quickstart](https://oma.mintlifysite.com/docs/zh/quickstart)、[API Overview](https://oma.mintlifysite.com/docs/zh/api/overview)、[Tools](https://oma.mintlifysite.com/docs/zh/tools)。实际部署版本与接口实测结果优先，不照搬其他平台的事件协议。
- T03–T04 / T05：参考 [Anthropic Claude Knowledge Wiki Quickstart](https://github.com/anthropics/claude-quickstarts/tree/main/managed-agents/knowledge-wiki)（[Managed Agents 示例总览](https://github.com/anthropics/claude-quickstarts/blob/main/managed-agents/README.md)），借鉴离线提取、补全、验证、归并及带来源的在线知识读取。
- T03–T05：参考 [Karpathy LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f)，借鉴原始资料 / Wiki / 规则三层结构、主题索引、关联页面及渐进式检索。

以上仅供实现参考，不需要在启动时全部阅读，不是新增依赖，也不进入产品知识库或评测语料。当前实现以本 SPEC 的 MVP 和 task.md 为准：Python 固定阶段编排、OMA 托管在线 Agent、本地 Markdown/JSON 与 Custom Tools；不照搬 Claude Dynamic Workflow、Memory Store、个人 Wiki 自动回写或其他延期功能。参考资料访问失败时继续依据本地源码与 SPEC 实现可验证部分，不因此阻塞项目。
