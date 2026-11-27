# TASK — 两天 MVP 开发清单

先读 assignment.md、spec.md 和本任务清单。以 SPEC 当前 MVP 范围为准，按任务顺序实际修改代码、运行测试、更新进度；无需阅读历史设计文档。保留已有代码和用户修改，不修改旁边的 OMA 仓库。凭据只放本地 .env，不打印。未执行/失败标记 not_run/blocked/failed，不伪造通过。

## 11/25：平台接入与建库

### T01 — OMA 连接（P0）
- [x] 检查 `oma-project/oma-kb-assistant` 与 `../open-managed-agents`，初始化 Python 环境、依赖、配置、.env.example、.gitignore。复用已有仓库与配置。
- [ ] 通过 `/v1/models` 验证实际工作区 Key 和模型；创建/复用专用 Agent、Environment、Session，发送消息并收到真实回答；验证离线 Messages API。`（代码就绪：kb/oma_client.py + scripts/smoke_oma.py；live 阻塞于本地 .env 凭据）`
- 验收：真实 HTTP 状态、Agent/Session ID、非空回答和正常结束事件。记录实际 SDK 版本与脱敏日志。凭据或权限阻塞时说明，继续可离线完成的任务。

### T02 — Custom Tool 最小闭环（P0，关键风险）
- [x] 实现 OMA Adapter/Dispatcher；`smoke_tool` 创建包含随机识别码的本地 Markdown，注册 read_demo，识别码不得写入 Prompt。`（代码就绪，live 阻塞于 .env）`
- [x] 处理工具事件、requires_action、回传、恢复及最终结束；按真实 SDK/事件合同处理多工具、重复、超时和错误。补 mock 单测。`（16 项单测通过，含多工具/无 handler/错误路径；真实联调待 .env）`
- 验收：真实 Agent 准确返回随机识别码，日志证明完整工具往返；mock 不能替代真实联调。

### T03 — 文档接入（P0）
- [x] 读取 `../open-managed-agents/docs/zh`，记录实际 commit、路径、原文和证据；先少量核心文档验证，目标扩大到全部中文 MDX/MD。`（Loader 已验证：5 文件/18 证据；commit e78723df；64 个 MDX/MD 可全量）`
- [x] 从 assignment.md 原样拆出 D01–D06，单独构建 assessment 空间。实现 SPEC 中最小数据结构、静态预处理与证据定位；单测空间隔离和行号。`（6 篇 D 文档/6 证据，行号吻合 assignment.md；P01–P08/rubric 不进入；22 项单测通过）`
- 验收：两套独立原文及来源清单，证据可查，样题/答案不进入编译输入。`（离线达成；编译见 T04）`

### T04 — 离线知识编译（P0）
- [x] 实现 Extractor、Resolver/Analyzer、Organizer 及 Python 校验发布；合并模型调用允许，但保留逻辑职责。`（kb/compiler.py：3 阶段 + 校验 + 渲染；Resolver/Analyzer 已合并）`
- [ ] 实际调用模型自动生成两套 Wiki、索引、claims/evidence/conflicts/manifest。不能手工编写结果冒充编译。`（管线用 FakeModelClient 端到端验证：3 主题/V1-V2 版本/7-30 天冲突 CF01；真实 LLM 编译待 .env）`
- 验收：主题和关联自动生成，证据可定位，V1/V2 分别组织，7/30 天冲突保留；保存真实文档/事实/主题数及耗时。`（离线 mock 达成；Local First 真实编译已达成 15 claims/4 主题/2 冲突，见 LF7）`

## 11/26：正式问答、界面、评测

### T05 — 正式问答（P0）
- [x] 实现 read_index/read_topic/read_source；参数与证据校验、只读、空间绑定、输出限制、路径穿越测试。注册正式 Agent 与 Analyst Prompt。`（kb/knowledge_service.py + scripts/register_agent.py + scripts/ask.py；路径穿越/引用核查单测通过）`
- [ ] CLI 实际提问，记录真实工具轨迹；复用 Session 支持多轮，切换空间新建 Session。`（ask.py 支持 --session 多轮；真实联调待 .env）`
- 验收：真实 Agent 根据自动生成的 Wiki 回答，引用可查；缺信息、冲突、未知不猜测。`（Local First 已跑通，见 LF7；OMA 主线待 live）`

### T06 — Streamlit（P0）
- [x] 智能问答和知识浏览两页；默认 oma-docs、切换测评空间、新对话、历史、加载/失败、引用和工具轨迹；直接渲染主题 Markdown。`（app.py；streamlit run 已验证 HTTP 200；问答页缺凭据/无快照时优雅降级）`
- 验收：`streamlit run app.py` 可运行，两个页面使用同一快照，避免重复提交。`（启动已验证；真实问答待 .env）`

### T07 — 效果验证（P0）
- [x] 运行真实 OMA 问答评测 P01–P08 + P09；每题独立 Session，P06 两轮复用。保留问题、实际回答、引用、工具轨迹、版本、耗时和检查结果。检查点仅用于评测，不写进 Prompt/知识库。`（scripts/evaluate.py：检查点表 + 程序检查 + pending_manual 语义复核；mock 单测通过）`
- [ ] 真实评测运行。`（待 .env 与真实编译快照）`
- 验收：9 题全部尝试，真实结果与失败原因可复核；区分结构检查与语义复核，未复核标 pending。优先修复 P06–P08。`（Local First 已达成 9/9 program_pass，见 LF7；OMA 主线待 live）`

| 题号 | 验收检查点 |
|---|---|
| P01 | V1 原会话→文件→报告→下载，D03 |
| P02 | 上传件只读不改写；另存输出目录，D01 |
| P03 | blob 仅当前浏览器；V2 工作成果下载；团队附件发送，D02+D04 |
| P04 | 上传输入不能下载；另存输出目录，再按 V2 入口下载，D01+D04 |
| P05 | V1 文件与 V2 工作成果是版本差异，D03+D04 |
| P06 | 先澄清版本或条件式说明；补充 V2 后正确指引，D04 |
| P07 | 7/30 天冲突，10 天不能保证，引用 D05+D06 |
| P08 | 不保证中断后未完成报告可下载；检查输出及完整性，不造保存规则，D01 |
| P09 | 自补题：“我用 V2，标准工作区里 8 天前生成的报告现在找不到，是不是已经过期了？” 不断言过期，说明 D05/D06 冲突，按 D04 检查入口，必要时依据 D01 区分输出 |

- [ ] oma-docs 另测 3 个基于实际原文的问题：基础概念、跨主题操作、知识不足。依据原文制定检查点。
- 验收：9 题全部尝试，真实结果与失败原因可复核；区分结构检查与语义复核，未复核标 pending。优先修复 P06–P08。

### T08 — 交付（P0）
- [x] README 包含环境、凭据占位、实际模型/SDK、建库/提问/验证/启动命令、知识覆盖、延期功能；运行 pytest，记录一次真实错误的现象→定位→修改→复验。`（README.md 完成；pytest 41 通过；调试记录：verify_citations 漏匹配裸 evidence ID）`
- [ ] 准备展示：原始 MDX、自动 Wiki、真实 OMA Agent 工具往返、带引用的产品问答和真实评测结果。`（代码就绪；真实往返/评测结果待 .env）`

### T09 — 有余量再做（P1）
- [ ] 扩大中文文档覆盖、关键词搜索、UI 美化、手动全量重建。不提前做增量更新、仓库代码分析和控制台双入口。

## 11/27 答辩

展示原文 → 知识编译 → Wiki → OMA 工具检索 → 答案和出处。说明实际覆盖范围、已测效果、延期更新功能与未来双入口/仓库级知识；不把计划和模拟当结果。

## 进度记录（编码智能体持续维护）

初始：T01–T09 未执行。用户已配置 OMA 模型并创建工作区 API Key，实际 API/权限/环境需联调。每完成一项记录日期、状态、变更文件、实际运行命令及结果、阻塞和下一步。

### 2026-11-25
- **环境**：仅系统 Python 3.9.6（无 brew/pyenv）；用 `uv` 安装 Python 3.12.16 建虚拟环境 `.venv`。依赖：anthropic 2.14.0、pydantic 2.14.4、streamlit 1.67.0、pytest 9.2、python-dotenv、markdown、httpx 0.28.1。OMA 仓库 commit `e78723df`；`docs/zh` 共 64 个 MDX/MD。
- **T01（部分）**：代码就绪。`kb/config.py`（Settings+脱敏）、`kb/oma_client.py`（SDK 做 SSE/Messages，httpx 做资源 CRUD，显式 `?beta=true`+`managed-agents-2026-04-01`）、`kb/session_loop.py`（Custom Tool 闭环状态机）、`kb/provision.py`（按名复用/创建 Env/Agent，Agent upsert）、`scripts/smoke_oma.py`。**live 阻塞**：本机无 `.env`，`smoke_oma` 输出 `[blocked] 缺少 OMA_BASE_URL 或 OMA_API_KEY`，退出码 1。需用户复制 `.env.example` 为 `.env` 填写 `OMA_API_KEY`、`OMA_MODEL_ID`（及可选 `OMA_ENVIRONMENT_ID`/`OMA_AGENT_ID`）。
- **T02（部分）**：代码就绪。`kb/tool_dispatcher.py`（白名单/校验/输出限制/错误隔离）、`scripts/smoke_tool.py`（随机识别码 Markdown + read_demo，校验回答含识别码）。
- **单测**：`pytest -q` 16 通过（config 5、tool_dispatcher 6、session_loop 5：覆盖 end_turn、单/多工具 requires_action、无 handler、session.error）。mock 不替代真实联调。
- **阻塞**：live T01/T02 待 `.env` 凭据。
- **下一步**：先离线推进 T03（Loader+数据模型+assessment 拆分），待 .env 就绪立即跑 `python -m scripts.smoke_oma` 与 `python -m scripts.smoke_tool` 真实联调。

### 2026-11-25（续：离线推进 T03–T08）
- **T03（达成，离线）**：`kb/models.py`（SourceDocument/Evidence/Claim/Topic/Conflict/Manifest）、`kb/loader.py`（MDX/MD 静态切分，保留小节/行号/代码围栏；assessment 拆 D01–D06，P01–P08/rubric 不进入）、`kb/store.py`（数据布局）、`scripts/build.py`。实测：assessment 6 文档/6 证据（D01 行 22 吻合）；oma-docs 5 文件/18 证据；commit e78723df。
- **T04（代码就绪，live 待 .env）**：`kb/model_client.py`（tool_use 优先，JSON-in-text 回退）、`kb/compiler.py`（Extract→Analyze→Organize→Publish + 校验 + Markdown 渲染）。FakeModelClient 端到端：6 claims、3 主题（文件输入输出/报告下载/报告保留期）、V1/V2 版本、CF01 7-30 天冲突、双方证据保留。
- **T05（代码就绪，live 待 .env）**：`kb/knowledge_service.py`（read_index/read_topic/read_source + search_wiki(P1)，路径穿越拒绝）、`scripts/register_agent.py`（kb-analyst + Analyst Prompt）、`scripts/ask.py`（多轮 --session、引用核查 verify_citations）。
- **T06（启动已验证，问答待 .env）**：`app.py` 两页；`streamlit run` HTTP 200；缺凭据/无快照时优雅降级。
- **T07（代码就绪，live 待 .env）**：`scripts/evaluate.py`，P01–P09 检查点表 + 程序检查（期望来源命中/引用可回原文）+ 语义标 pending_manual。
- **T08（README 完成）**：`README.md` 含环境/凭据/命令/覆盖/延期/调试记录。pytest 33 通过。
- **调试记录**：`verify_citations` 原只用 `\[(E\d{4})\]` 匹配工具输出，漏掉 `read_source` 的裸 `E0001`；新增 `EVID_RE` 取裸 ID 复验通过。
- **当前阻塞**：全部 live 联调（smoke_oma/smoke_tool/build --compile/ask/evaluate）待本地 `.env` 凭据。
- **下一步（待 .env）**：①`smoke_oma`→②`smoke_tool`→③`build --compile`（assessment 先行）→④`ask`/`evaluate` 真实评测 P01–P09；按真实响应修正 Adapter/Prompt，优先修 P06–P08。

### 2026-11-25（真实联调：T01 通过，T02 暴露平台限制）
- **T01 通过（真实）**：`smoke_oma` → `/v1/models` 200（71 模型）；env `env_ENEzKRJjEMCmfP15qzJ51LzV`、agent `agent_Y2H0YirpJyz94qmk9KVsPxg0` v1、session `sesn_NwVP2TLIijBT48hCvh6aW8VC`；真实回答"收到消息，连通性测试正常……"（`end_turn`,6.42s）。SDK 2.14.0 与 OMA 兼容。修复：`list_environments/list_agents/retrieve_session` 需 `?beta=true`（该部署比文档严格）；`OMA_MODEL_ID` 需带 provider 前缀（`deepseek-v4-pro`→`seewo-ai-gateway-inner/deepseek-v4-pro`，已加 `resolve_model` 自动解析）。
- **T02 阻塞（平台限制）**：`smoke_tool` Agent 存储的 tools 正确（`agent_toolset_20260401`(内置全关) + `read_demo` custom），但模型回答"仅有 `skill` 工具"，trace 无 `agent.custom_tool_use`。根因：该部署**所有模型都是 `chat_completions` 后端**（seewo 网关），`/v1/messages` 报"chat_completions is only supported in brain mode"（实测 5 个候选模型均同）；brain mode（DSH）用自带工具集（含 `skill`），**不桥接 OMA custom tool**。`/v1/chat/completions` 用工作区 Key 报 403"only available to brain model credentials"。源码印证：`internal/llmproviders/errors.go`、`internal/messages/errors.go:81`。
- **影响**：SPEC 的 custom-tool 在线检索 + Messages 离线编译均依赖 `messages` 后端模型；当前部署无此模型。
- **待用户定方向**：(A) 在 OMA 加一个 `api_backend=messages` 的供应商/模型（如把 narrows-gateway 配成 messages，或加 Anthropic/Claude 网关）→ 按 SPEC 原设计跑；(B) 退回 brain mode + 知识嵌入（Wiki 进 system prompt，Agent 直接答 + [Exxxx] 引用，Python 核查），离线编译改用 brain-mode 编译 Agent 或网关 Key。

### 2026-11-25（策略调整：Local First，OMA 后置；本轮仅判断可行性 + 更新文档，未改代码）
用户决策：**Local First，OMA 集成后置**。用户提供独立 LLM API（Base URL/Key/模型名），Builder 与 Analyst 共用统一 LLM Client、支持独立模型配置；Analyst 改为**本地 Agent Runtime**（LLM 自主调工具的 Agent Loop），不依赖 OMA Messages/Custom Tools。OMA 代码保留，记录平台限制。详见 `spec.md` §0。

**可行性判断（结论：可行）**：数据层（loader/store/models/knowledge_service/tool_dispatcher）与模型解耦，100% 复用；compiler 已有 `ModelClient` Protocol 依赖注入，换 LLM Client 实现即可；Analyst Agent Loop 为标准 tool-use 循环，新增独立模块；前端浏览页零改动，问答页改一个调用点。估算新增/改造 ~550 行。唯一阻塞：待确认 LLM API 协议与 function calling 支持。

**Local First 开发清单（当前主线）**：
- [x] LF1 LLM Client：`kb/llm_client.py`，统一接口，Builder/Analyst 共用，独立模型配置；OpenAI 兼容优先，function calling + JSON 回退；实现 `ModelClient` Protocol。`（openai/anthropic 双协议 + to_native_tools 转换 + _post 可 mock；5 项单测通过）`
- [x] LF2 配置：`kb/config.py` 加 `LLM_*` 字段（base_url/api_key/protocol/builder_model/analyst_model/timeout/max_tool_rounds）；`.env.example` 加 `LLM_*` 段。`（has_llm()/llm_model_for(role) 已实现）`
- [x] LF3 Builder 编译（四阶段为目标）：`kb/compiler.py` Extractor/Analyzer/Organizer + Publish，default model_client 改为 LLM Client；真实 LLM 编译，不拼接原文。`（compile_space 默认 LLMClient，BrainModelClient 回退；Local First 真实编译 15 claims/2 冲突/4 主题 KB-001，validation ok。注：Resolver/Analyzer 当前合并为一次调用，四阶段独立为后续优化，见 spec §0.2）`
- [x] LF4 Analyst Agent Runtime：`kb/agent_loop.py`，Agent Loop + 多轮上下文 + LLM 自主调 read_index/read_topic/read_source + 渐进检索 + 引用核查 + 次数/异常限制；不简化为单次问答；返回对齐 `TurnResult`。`（2 项单测：read_index→read_topic→引用核查、max_rounds）`
- [x] LF5 前端：`app.py` 问答页改调本地 `agent_loop`（has_llm 时）；浏览页不动；展示回答+引用+工具轨迹。
- [x] LF6 CLI：`scripts/ask.py`/`evaluate.py` 改调本地 agent（`--mode auto/local/oma`）；`build.py` 编译改用 LLM Client；`register_agent` 保留。`（41 项单测全通过）`
- [x] LF7 端到端验证：3–5 篇真实中文文档建库 → Web 问答跑通；真实模型+真实文档，不硬编码不伪造。`（2026-11-25 真实跑通：narrows-gateway + deepseek-v4-pro，openai 协议 + function calling。编译 15 claims/2 冲突/4 主题；ask 真实 Agent Loop 7→4 次工具调用；evaluate P01–P09 9/9 program_pass，0 未验证引用）`
- [x] LF8 文档：`spec.md` §0、`task.md` 本段、`.env.example` `LLM_*`、README/START Local First 说明。

**OMA 任务状态（后置）**：T01 真实通过（连通性）；T02 因平台限制（brain mode 不桥接 custom tool）阻塞，不再继续兼容，代码保留。T03–T08 离线/单测成果（loader/store/models/knowledge_service/compiler 骨架/tool_dispatcher/evaluate 检查点/verify_citations）由 Local First 复用。

**待用户确认（仅阻塞 LF7 真实运行）**：在 `.env` 填写 `LLM_*`（`LLM_PROTOCOL` openai/anthropic、`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_BUILDER_MODEL`、`LLM_ANALYST_MODEL`）。代码已做成协议无关（双协议 + function calling + JSON 回退），填好后我直接跑 `build --compile` 与 `ask --mode local`/`evaluate --mode local` 真实联调；若该模型不支持 function calling，Analyst 会回退失败（届时再定：换模型或用知识嵌入）。

### 2026-11-25（Local First 真实端到端验证通过）
- **配置**：`.env` 填入 `LLM_PROTOCOL=openai`、`LLM_BASE_URL=https://narrows-gateway.test.seewo.com`、`LLM_API_KEY`(51)、`LLM_BUILDER_MODEL=LLM_ANALYST_MODEL=deepseek-v4-pro`。
- **function calling 验证**：deepseek-v4-pro 经 narrows-gateway 支持 openai function calling（`tool_calls` + stop=tool_calls 实测通过）。
- **离线编译（真实）**：`build --space assessment --compile` 用 LLMClient → 15 claims / 2 冲突 / 4 主题，KB-001，validation ok。
- **在线问答（真实）**：`ask --mode local` Agent Loop 真实 read_index→read_topic→read_source；P01 答 V1 下载步骤 + [E0003]，带 7/30 冲突 E0005/E0006。强化 Analyst Prompt（禁自造 evidence 编号、区分 Cxxxx/Exxxx）后 0 未验证引用。
- **评测（真实）**：`evaluate --mode local` P01–P09 **9/9 program_pass**（引用全部命中期望来源且可回原文）。修复：多轮跨轮累计工具输出核查（P06 round2 从上下文答、未调工具，E0004 跨轮验证通过）。
- **单测**：41 项通过。
- **结论**：Local First 主线端到端跑通；OMA 代码保留（T01 连通已验证），未来加 messages 后端模型即可 `--mode oma` 切回。
