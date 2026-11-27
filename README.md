# OMA 知识库问答助手（MVP）

面向 OMA 普通用户：按主题浏览中文产品知识，提出自然语言问题，获得有原文依据的具体操作建议。
离线阶段用 LLM 把中文 MDX/MD 自动编译为主题 Wiki（claims + evidence + conflicts）；在线阶段由本地 Analyst Agent Runtime（LLM 自主调 `read_index/read_topic/read_source` 的 Agent Loop）检索回答。
当前为 **Local First**：Builder 与 Analyst 共用统一 LLM Client，不依赖 OMA；OMA 集成后置（平台限制见 `spec.md` §0）。

> 本 MVP 范围以 `spec.md` 为准：真实 OMA 接入、MDX/MD 导入、LLM 自动编译 Wiki、只读检索工具、问答与引用、Streamlit、真实评测。
> 资料更新、仓库代码知识、Console 原生双入口延期（保留接口，不提前开发）。

> **2026-11-25 策略调整（Local First，当前主线）**：因 OMA 部署平台限制（所有模型为 `chat_completions` 后端，brain mode 不桥接 custom tool，`smoke_tool` 实测不通），开发改为 Local First——用户提供独立 LLM API，Builder 与 Analyst 共用统一 LLM Client，Analyst 改为**本地 Agent Runtime**（LLM 自主调 `read_index/read_topic/read_source` 的 Agent Loop，非单次问答）。OMA 集成后置，代码保留。详见 `spec.md` §0。
>
> **凭据**：Local First 主用 `LLM_*` 变量（`LLM_BASE_URL`/`LLM_API_KEY`/`LLM_BUILDER_MODEL`/`LLM_ANALYST_MODEL`/`LLM_PROTOCOL`），见下方凭据配置；`OMA_*` 仅作后置迁移参考。

## 设计思路

### 为什么用 LLM Wiki

题目难点：回答所需信息分散在使用手册、FAQ、不同版本发布说明里，且要**版本区分、冲突处理、可追溯、可浏览**。方案对比：

| 方案 | 取舍 |
|---|---|
| 原文直接问答 | 快，但重复阅读，无可浏览的主题沉淀 |
| Chunk-RAG | 召回成熟，但主题组织/版本/冲突管理需额外设计 |
| 人工 FAQ | 可控，但持续人工归并成本高 |
| **LLM Wiki** | **提前把跨文档资料编译成可浏览、可复用、可追溯的主题知识层** |

借鉴 [Karpathy LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f)（原始资料 / Wiki / 规则三层 + 主题索引 + 渐进检索）与 Claude Knowledge Wiki（分阶段编译 + 溯源 + 验证）。核心：**离线编译成主题 Wiki，在线 Agent 渐进式检索**——不是一次性 RAG 召回，而是 Agent 自主决定读什么、读几次。

### 两阶段 + 三层

```
离线建库（Builder）                         在线检索（Analyst）
中文 MDX/MD                                 用户问题
   │                                           │
   ▼                                           ▼
Loader（切分 + 证据行号）                    Agent Loop（自主调工具）
   │                                           │
   ▼                                           ▼
LLM 编译（Extract→Analyze→Organize）         read_index → read_topic → read_source
   │                                           │
   ▼                                           ▼
本地 Wiki（claims + evidence + topics）      带引用回答 + 工具轨迹
   │                                           ▼
   └──────────────────────────────────→ KnowledgeService（只读工具，读 Wiki）
```

三层结构：
1. **原文层**：`raw/<source_id>/r1.<ext>` + `evidence.json`（原文 + 行号定位）
2. **知识层**：`claims.json`（唯一事实源）+ `topics.json` + `conflicts.json` + `wiki/*.md`
3. **检索层**：`KnowledgeService` 三工具（`read_index / read_topic / read_source`）

### 建库流程（离线 Builder）

`scripts/build.py --compile` → `kb/compiler.py:compile_space`

1. **Loader**（`kb/loader.py`）：静态读取 MDX/MD，按小节切分，**保留原始行号**，不执行 JSX。产出 `SourceDocument` + `Evidence`，写入 `raw/` + `sources.json` + `staging/evidence.json`
2. **LLM 编译**（`kb/compiler.py`，经 `LLMClient.complete` 用 `tool_choice` 强制结构化 JSON 输出）：
   - **Extractor**：逐文档提取事实/规则/步骤，每条 claim 挂 evidence_id，标版本 + 状态
   - **Analyzer**：复核全部 claims，识别冲突（**保留双方证据**）、证据不足标 `unknown`
   - **Organizer**：归并主题，生成摘要/分节/关联
   - **Publish**：Python 校验（ID/行号/摘录）+ 渲染 Markdown + 发布快照
3. **快照**：`claims.json` 是**唯一事实源**，Markdown 由其生成（避免双事实源）；冲突保留双方，未知不作为已证实事实

### 检索流程（在线 Analyst）

`app.py` / `scripts/ask.py --mode local` → `kb/agent_loop.py:run_agent_turn_stream`

1. 绑定空间 + 加载当前快照（`KnowledgeService`）
2. 注册三个只读工具（白名单 + 参数校验 + 路径穿越拒绝）
3. **Agent Loop**：`LLM.stream_chat` → 若返回 `tool_calls` 则执行工具并回传 → 继续；无 `tool_calls` 则终轮流式回答。**LLM 自主决定调什么、调几次**（实测 `read_index → read_topic → read_source` 渐进）
4. **引用核查**（`kb/citations.py`）：答案 `[Exxxx]` 必须本轮工具返回，否则标未验证；Prompt 约束禁自造编号、区分 `Cxxxx`/`Exxxx`
5. **流式展示**：回答逐字流出（真 SSE）+ 引用 + 工具轨迹

每一层可追溯：回答 `[E0003]` → `read_source` 查原文出处 → 行号回到 `raw/` 原始行。

### 题目要求映射

| 题目要求 | 实现 |
|---|---|
| 资料整理（导入 + 主题浏览 + 原文追溯 + 版本） | LLM 编译主题 Wiki + evidence 行号 + 版本标注 |
| 用户问答（下一步 + 多轮 + 冲突 + 不足不编造） | Agent Loop 渐进检索 + 引用核查 + 多轮 history + 冲突保留双方 |
| 资料更新（添加/替换） | 全量重建（`build --compile` 重跑），增量延期 |
| 效果验证（可重复 + 保留结果） | `evaluate --mode local` 9 题 + 程序检查 + 语义复核 |

## 环境要求

- Python 3.11+（本机用 uv 安装的 3.12.16，见下）
- **Local First 主线**：一个支持 function calling 的 LLM API（OpenAI 兼容 `/v1/chat/completions` 或 Anthropic 兼容 `/v1/messages`）
- OMA 部署（后置参考，可选）：已配置的模型与工作区 API Key
- 依赖：`anthropic`、`pydantic`、`streamlit`、`pytest`、`python-dotenv`、`markdown`、`httpx`、`mcp`、`uvicorn`（后两个用于 OMA MCP server）

```bash
# 本机仅有系统 Python 3.9 时的安装方式（无需 brew）
python3 -m pip install --user uv
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt

# 激活虚拟环境（后续所有命令默认在激活后运行；不想激活可全程用 .venv/bin/python、.venv/bin/streamlit 代替 python、streamlit）
source .venv/bin/activate
```

## 凭据配置

复制 `.env.example` 为 `.env`，填入本机凭据（**不要提交、不要粘贴到聊天**）：

```bash
cp .env.example .env
```

**Local First（主用）**：

| 变量 | 说明 |
|---|---|
| `LLM_PROTOCOL` | `openai`（`/v1/chat/completions` + function calling）或 `anthropic`（`/v1/messages` + tool_use） |
| `LLM_BASE_URL` | LLM API 地址（自动补 `/v1`） |
| `LLM_API_KEY` | LLM API Key |
| `LLM_BUILDER_MODEL` | 离线编译（Extractor/Analyzer/Organizer）用模型 |
| `LLM_ANALYST_MODEL` | 在线问答 Analyst Agent 用模型（可与 Builder 不同） |
| `LLM_MAX_TOOL_ROUNDS` | Analyst Agent Loop 工具调用轮次上限，默认 12 |

**OMA（后置参考，Local First 下可不填）**：

| 变量 | 说明 |
|---|---|
| `OMA_BASE_URL` | OMA 部署地址（如 `https://oma.test.seewo.com`） |
| `OMA_API_KEY` | 工作区 API Key（控制台「API 密钥」页获取） |
| `OMA_MODEL_ID` | `/v1/models` 返回的模型 ID（需带 provider 前缀，如 `seewo-ai-gateway-inner/deepseek-v4-pro`） |
| `OMA_ENVIRONMENT_ID` / `OMA_AGENT_ID` | 可选；留空则按 `OMA_ENVIRONMENT_NAME`/`OMA_AGENT_NAME` 创建/复用 |
| `OMA_REPO_PATH` | OMA 仓库路径，默认 `../open-managed-agents` |
| `KB_ROOT` | 数据根目录，默认 `./data` |

## 快速开始（3 步验证）

```bash
cp .env.example .env                       # 1) 填 LLM_* 凭据（至少 LLM_BASE_URL/API_KEY/BUILDER_MODEL）
python -m scripts.build --space assessment --source assignment.md --compile   # 2) 编译测评语料
python -m scripts.ask --space assessment --mode local \
  --question "我用 V1，昨天生成的报告去哪里下载？"          # 3) 提问验证（应见 read_index→read_topic 调用 + [Exxxx] 引用）
streamlit run app.py                        # 4) Web 界面（智能问答 + 知识浏览）
```

## 前端测试（Streamlit 页面操作）

启动后浏览器打开 http://localhost:8501（通常自动打开），按页测试：

**智能问答页**（默认）：
1. 侧边「页面」选「智能问答」；「空间」选 `assessment`（`oma-docs` 需先 `build --compile`）
2. 底部输入框输入问题，例如：
   - `我用 V1，昨天生成的报告去哪里下载？`
   - `标准工作区的报告留十天再下载，来得及吗？`（冲突题）
   - `我在原会话里了，点哪里下载？` → 再输入 `我用的是 V2。`（多轮澄清）
3. **流式输出**：回答逐字流出（真流式 SSE）；Agent 先 `read_index → read_topic → read_source` 渐进检索再回答
4. 回答下方看：引用 `[Exxxx]`（cited / verified / 未验证）、耗时；展开「工具轨迹」看每次工具名 / 输入 / 输出长度
5. 「新对话」按钮清空多轮上下文（`llm_history`）

**知识浏览页**：
1. 侧边「页面」选「知识浏览」；「空间」选 `assessment`
2. 选主题（如 T03 报告下载方式）→ 渲染主题 Markdown（事实 / 版本 / 证据 / 冲突）
3. 底部「证据核验」输入 `evidence_id`（如 `E0003`）→ 显示原文出处（标题 / 修订 / 小节 / 行号 / 摘录）

> 提示：问答页是 Local First 本地 Agent Loop（`--mode local` 同链路），首次提问会创建 `LLMClient` 并按 `LLM_MAX_TOOL_ROUNDS` 限制工具轮次；多轮上下文在同一会话内复用，切换空间或点「新对话」即重置。

## 命令

> Local First 主命令在前（`--mode local`，用 `.env` 的 `LLM_*`）；OMA 命令后置参考（平台限制见 spec §0）。

```bash
# —— Local First（当前主线）——
# 1) 编译知识库（assessment 测评语料 / oma-docs 真实产品文档）
python -m scripts.build --space assessment --source assignment.md --compile
python -m scripts.build --space oma-docs --source ../open-managed-agents/docs/zh --limit 20 --compile
#    oma-docs 选项：
#      --limit N        控制篇数（docs/zh 共 64 个 mdx/md，默认取前 N）
#      --include agent-setup authentication   仅接入匹配文件名片段的文档
#      去掉 --limit     全量接入（64 个）
#      去掉 --compile   只接入（生成 raw/sources/evidence），不调 LLM 编译
#      --force-reextract 忽略 Extract 缓存，全量重新提取（换模型/改提示词时用）
#    增量：默认走 Extract 缓存（按 content_hash+model+prompt_version），未变文档不重提取
#    来源：../open-managed-agents/docs/zh（官方仓库，只读不改），Loader 复制原文副本到 data/oma-docs/raw/，
#    记录 git commit + 原始路径到 sources.json，生成 evidence 摘录

# 2) 提问（本地 Agent Loop；--mode auto 时有 LLM_* 即走 local）
python -m scripts.ask --space assessment --mode local --question "我用 V1，昨天生成的报告去哪里下载？"
python -m scripts.ask --space oma-docs --mode local --question "Agent 和 Session 有什么区别？"
python -m scripts.ask --space oma-docs --mode local --stream --question "如何创建智能体？"  # --stream 逐 token 流式打印
#    多轮澄清在 Streamlit Web（新对话/多轮历史）；CLI 为单轮，P06 两轮由 evaluate 自动跑

# 3) 评测（P01–P09 assessment / Q01–Q03 oma-docs 真实产品题）
python -m scripts.evaluate --space assessment --mode local
python -m scripts.evaluate --space oma-docs --include-oma --mode local

# 4) 界面（智能问答 + 知识浏览两页）
streamlit run app.py

# 5) 单测
pytest -q

# 资料更新：重新跑 1) 的 build --compile 即全量重建（增量缓存见 --force-reextract 说明）

# —— OMA 连通测试（后置参考）——
python -m scripts.smoke_oma       # 验证 /v1/models + Agent/Session 连通
python -m scripts.smoke_tool      # Custom Tool 闭环 smoke（brain mode 限制，预期不通）

# —— OMA 云端部署（MCP 连接器方案，见下方「OMA 云端部署」章节）——
# 终端① MCP Server
.venv/bin/python -m kb.mcp_server --space oma-docs --port 8000
# 终端② localtunnel（公网暴露）
npx --cache /tmp/.npx-cache localtunnel --port 8000
# 终端③ 部署 Agent
.venv/bin/python -m scripts.deploy_oma --mcp-url https://xxxx.loca.lt/mcp
# 然后在 OMA 控制台（https://oma.test.seewo.com）找「kb-oma-analyst」→ 创建会话 → 提问
#
# 停止/重启 MCP server + localtunnel（进程断了就重跑终端①②）：
#   pkill -f 'kb.mcp_server'; .venv/bin/python -m kb.mcp_server --space oma-docs --port 8000 &
#   pkill -f 'localtunnel'; npx --cache /tmp/.npx-cache localtunnel --port 8000 &
```

## 架构

```
中文 MDX/MD → Loader → LLM Compiler(Extract→Analyze→Organize→Publish) → 本地 Wiki + claims/evidence/conflicts
                                                                              ↓
            Web/CLI/评测 → LLMClient → Analyst Agent Loop(自主调 read_index/read_topic/read_source) → KnowledgeService
            （OMA 后置：--mode oma 走 OMA Adapter + Custom Tool 闭环，见 spec §0.5）
```

- `kb/llm_client.py`：统一 LLM Client，OpenAI/Anthropic 双协议，function calling + JSON 回退；Builder 与 Analyst 共用。
- `kb/agent_loop.py`：本地 Analyst Agent Runtime，LLM 自主调工具的 Agent Loop + 多轮上下文 + 引用核查。
- `kb/compiler.py`：固定阶段编排（Extractor/Analyzer/Organizer + Publish），`claims.json` 为唯一事实记录。
- `kb/knowledge_service.py`：只读白名单工具（read_index/read_topic/read_source），空间/快照绑定，路径穿越拒绝。
- `kb/citations.py`：引用核查，答案 `[Exxxx]` 必须本轮工具返回。
- `kb/store.py` / `kb/models.py` / `kb/loader.py`：数据布局、数据模型、MDX 静态切分。
- OMA 后置（保留）：`kb/oma_client.py`、`kb/session_loop.py`、`kb/provision.py`、`kb/brain_model_client.py`。

## 代码结构与模块说明

```
oma-kb-assistant/
├── app.py                      Streamlit 前端（智能问答流式 + 知识浏览两页）
├── kb/                         核心库
│   ├── config.py               配置加载（.env → Settings，LLM_* + OMA_*，含脱敏）
│   ├── logging_util.py         日志脱敏（RedactingFilter，API key 永不进日志）
│   ├── models.py               数据模型（SourceDocument/Evidence/Claim/Topic/Conflict/Manifest）
│   ├── loader.py               原文接入（MDX/MD 静态切分，保留小节/行号；assessment 拆 D01–D06）
│   ├── store.py                数据存储（data/<space>/{raw,sources,staging,snapshots} 布局 + 快照发布）
│   ├── llm_client.py           统一 LLM Client（OpenAI/Anthropic 双协议；complete 结构化 + stream_chat 真流式）
│   ├── model_client.py         ModelClient Protocol + OmaModelClient（OMA Messages，后置）+ JSON 解析工具
│   ├── compiler.py             离线编译（Extractor→Analyzer→Organizer→Publish，claims.json 唯一事实源）
│   ├── knowledge_service.py    只读工具（read_index/read_topic/read_source + search_wiki，白名单/校验）
│   ├── tool_dispatcher.py      工具分发（白名单/参数校验/输出限制/错误隔离）
│   ├── agent_loop.py           本地 Analyst Agent Runtime（tool-use Loop + 多轮 + 引用核查，流式）
│   ├── citations.py            引用核查（答案 [Exxxx] 必须本轮工具返回）
│   ├── oma_client.py           OMA 适配层（SDK 做 SSE/Messages，httpx 做 CRUD）           [后置]
│   ├── session_loop.py         OMA Custom Tool 闭环状态机                                   [后置]
│   ├── provision.py            OMA 资源供给（按名复用/创建 Env/Agent）                      [后置]
│   └── brain_model_client.py   brain-mode 编译 Agent（OMA 无 messages 模型时的回退）        [后置]
├── scripts/                    CLI 脚本
│   ├── build.py                建库（load + --compile 编译发布快照）
│   ├── ask.py                  提问（--mode auto/local/oma；引用核查 + 日志）
│   ├── evaluate.py             评测（P01–P09 + oma-docs Q01–Q03；程序检查 + 语义标 pending）
│   ├── register_agent.py       注册 OMA kb-analyst Agent（仅 OMA 模式）                      [后置]
│   ├── smoke_oma.py            OMA 连通性 smoke（验证 /v1/models + Agent/Session）
│   └── smoke_tool.py           OMA Custom Tool 闭环 smoke（随机识别码）
├── tests/                      单测（41 项，全 mock）
├── data/                       数据根（按空间隔离）
│   ├── assessment/             测评语料（D01–D06，来自 assignment.md）
│   └── oma-docs/               真实 OMA 文档（来自 ../open-managed-agents/docs/zh）
├── spec.md / task.md / assignment.md / design-v4.5.md   规范 / 任务 / 题目 / 设计
├── .env.example                配置模板（LLM_* 主用 + OMA_* 后置）
└── requirements.txt / pyproject.toml
```

**Local First 主线模块**（当前使用）：

| 模块 | 作用 |
|---|---|
| `kb/llm_client.py` | 统一 LLM Client，Builder 与 Analyst 共用；OpenAI/Anthropic 双协议，`complete` 用 `tool_choice` 强制结构化 JSON，`stream_chat` 用 SSE 真流式（忽略 `reasoning_content`） |
| `kb/compiler.py` | 离线编译四阶段（当前 Resolver/Analyzer 合并），`claims.json` 唯一事实源，Markdown 由其生成 |
| `kb/agent_loop.py` | 本地 Analyst Agent Runtime，LLM 自主调工具的 Agent Loop + 多轮上下文 + 流式输出 + 引用核查 |
| `kb/knowledge_service.py` | 三个只读工具（read_index/read_topic/read_source），空间/快照绑定，白名单 + 路径穿越拒绝 |
| `kb/loader.py` / `kb/store.py` / `kb/models.py` | 原文切分 + 数据布局 + 数据模型（与模型解耦，100% 复用） |
| `kb/citations.py` | 引用核查，答案 `[Exxxx]` 必须本轮工具返回，防幻觉 |
| `kb/config.py` / `kb/logging_util.py` | 配置加载（LLM_*/OMA_*）+ 日志脱敏（API key 不泄露） |

**OMA 后置模块**（保留，未来迁移用，当前不依赖）：

| 模块 | 作用 |
|---|---|
| `kb/oma_client.py` | OMA SDK（SSE 事件流 + Messages）+ httpx（资源 CRUD，`?beta=true`） |
| `kb/session_loop.py` | OMA Custom Tool 闭环状态机（`agent.custom_tool_use → requires_action → 回传 → end_turn`） |
| `kb/provision.py` | OMA 资源供给（按名复用/创建 Environment/Agent） |
| `kb/brain_model_client.py` | OMA 部署无 messages 模型时的 brain-mode 编译回退 |
| `kb/model_client.py` | `ModelClient` Protocol + `OmaModelClient`（OMA Messages API）+ JSON 解析工具函数 |
| `scripts/smoke_oma.py` / `smoke_tool.py` / `register_agent.py` | OMA 连通/工具闭环 smoke + Agent 注册 |

**前端与脚本**：

| 文件 | 作用 |
|---|---|
| `app.py` | Streamlit 两页：智能问答（流式 + 引用 + 工具轨迹 + 多轮）+ 知识浏览（主题 Markdown + 证据核验）；`has_llm()` 时走本地 Agent Loop |
| `scripts/build.py` | 建库入口，`--compile` 触发 LLM 编译并发布快照 |
| `scripts/ask.py` | CLI 问答，`--mode auto/local/oma`，引用核查 + 日志落盘 |
| `scripts/evaluate.py` | 评测 P01–P09（assessment）+ Q01–Q03（oma-docs），程序检查 + 语义标 `pending_manual` |

> 解耦目标：`KnowledgeService` / `LLMClient` / `Agent Runtime` / `Prompt` 不绑定 OMA。未来迁移 OMA 时，`LLMClient` 换 OMA Messages、`agent_loop` 换 OMA Session 事件流，其余不变（见 `spec.md` §0.5）。

## 数据布局

```
data/<space>/raw/<source_id>/r1.<ext>        原文副本
data/<space>/sources.json                    来源清单（commit/路径/哈希/小节）
data/<space>/staging/evidence.json           Loader 证据
data/<space>/snapshots/KB-001/
  manifest.json  claims.json  evidence.json  conflicts.json  topics.json
  wiki/{_index.md, _schema.md, SKILL.md, topics/T01.md ...}
data/<space>/current.json                    当前有效快照指针
```

## 知识覆盖

- `assessment`：`assignment.md` 原样拆出 D01–D06（题目/样题/rubric 不进入编译）。
- `oma-docs`：`../open-managed-agents/docs/zh` 仓库共 64 个 MDX/MD；本次 `--limit 5` 接入 5 篇（智能体定义/认证/创建智能体/创建会话/列出智能体），编译后写入 `manifest.coverage`。部分覆盖不宣称全量。

## 评测与结果

`python -m scripts.evaluate --space assessment` 对 P01–P09 逐题记录问题、实际回答、引用、工具轨迹、耗时与检查结果（`data/eval/evaluate_*.json` 与 `.md`）。
- **程序检查**：引用是否命中期望来源（如 P01 命中 D03）、引用是否全部可回到原文。
- **语义复核**：标 `pending_manual`，不自动判定。

> **真实结果（2026-11-25，Local First）**：`evaluate --mode local` 经 narrows-gateway + deepseek-v4-pro（openai 协议 + function calling）跑通 P01–P09，**9/9 program_pass**（引用全部命中期望来源且可回原文，0 未验证）；P06 两轮复用同一上下文。报告：`data/eval/evaluate_*.json` 与 `.md`。语义复核仍标 `pending_manual`（不自动判定）。mock 不算真实联调，未运行不标通过。

## 单测

`pytest -q`：覆盖 config、llm_client（双协议/工具转换）、agent_loop（read_index→read_topic→引用核查/max_rounds）、tool_dispatcher、session_loop（多工具/无 handler/错误路径）、loader（D01–D06 拆分与隔离）、compiler（冲突识别与快照发布）、knowledge_service（路径穿越与引用核查）、evaluate（程序检查）。当前 41 项通过。

## 调试记录（真实）

**现象**：`tests/test_knowledge_service.py::test_citation_verification` 失败——答案中 `[E0003]` 被判为「未验证」，但 E0003 确实来自本轮 `read_source` 工具返回。

**定位**：`scripts/ask.py` 的 `verify_citations` 用 `\[(E\d{4})\]`（带方括号）匹配工具输出。`read_topic` 的渲染用 `[E0001]`（带括号），但 `read_source` 的输出是 `证据 E0001`（裸 ID，无括号），故 `read_source` 返回的证据 ID 被漏掉。

**修改**：新增 `EVID_RE = re.compile(r"E\d{4}")`，对工具输出取裸 ID，与答案引用（`CITATION_RE` 已捕获裸 ID）比较。

**复验**：`pytest -q` 通过；该测试断言 `E0003`、`E0005` 进入 `verified`，`E9999` 进入 `unverified`，`all_valid=False`。触发条件：Agent 通过 `read_source`（而非 `read_topic`）核验引用时，旧逻辑会误判未验证。

---

**调试记录 2（Local First 真实联调：引用幻觉）**

**现象**：`ask --mode local` 答案出现未验证引用——模型把事实编号 `Cxxxx` 当作证据编号 `Exxxx` 引用，或自造不存在的 evidence ID。

**定位**：`kb/agent_loop.py` 的 `ANALYST_SYSTEM` 未明确区分 C/Exxxx，模型从 `read_topic` 返回的「C0001 [...]」里误取编号当引用。

**修改**：`ANALYST_SYSTEM` 加约束——「严禁自造 evidence 编号；只能引用本轮工具返回字面出现的 `[Exxxx]`；区分事实编号 Cxxxx 与证据编号 Exxxx」；并加「证据充分即停止，不检索无关主题」。

**复验**：强化后 `evaluate --mode local` P01–P09 **0 未验证引用**，9/9 program_pass。触发条件：模型混淆事实/证据编号时，旧 Prompt 不约束会产出假引用。

## 延期功能（不在本次 MVP）

资料更新（增量/回滚）、完整仓库代码知识。保留接口，不提前开发。

---

## OMA 云端部署（MCP 连接器方案）

> **已验证**：OMA brain mode 不支持 custom tool（实测 `smoke_tool` 不通），但 **MCP 连接器可用**——通过 MCP 协议把本地知识库暴露给 OMA 云端 Agent，实现"OMA 控制台里跑我们的知识问答 Agent"。

### 架构

```
本地知识库（data/oma-docs/KB-003）
  ↑
MCP Server（kb/mcp_server.py，port 8000）        ← 包装 KnowledgeService 为 MCP 工具
  ↑                                               （read_index / read_topic / read_source / search_wiki）
localtunnel（公网暴露）
  ↑
https://xxxx.loca.lt/mcp                         ← OMA Agent 的 mcp_servers URL
  ↑
OMA 云端 Agent（kb-oma-analyst）                  ← brain mode + MCP toolset
  ↑
OMA 控制台对话界面                                ← 用户提问
```

### 工作原理

1. **MCP Server**（`kb/mcp_server.py`）：独立进程，把 `KnowledgeService` 的四个只读工具注册为 MCP 工具（streamable HTTP 协议，stateless + JSON 响应）。OMA 云端 Agent 通过 MCP 协议调用这些工具，从本地知识库检索。
2. **公网暴露**：用 `localtunnel`（`npx localtunnel --port 8000`）把本地 MCP server 暴露为公网 URL，OMA 云端可达。
3. **OMA Agent 创建**（`scripts/deploy_oma.py`）：创建带 `mcp_servers` + `mcp_toolset` 的 OMA Agent，指向公网 MCP URL。
4. **OMA 控制台问答**：用户在 OMA 控制台创建会话 → Agent 自主调 MCP 工具（`read_index → read_topic → read_source`）→ 从本地知识库检索 → 回答。

### 两条独立路径

| | 本地前端（Streamlit） | 云端（OMA 控制台） |
|---|---|---|
| **Agent** | 本地 `agent_loop`（LLMClient + tool-use Loop） | OMA 托管 Agent（brain mode + MCP toolset） |
| **知识库连接** | 直接读本地快照（Python 函数调用） | 经 MCP 协议 + localtunnel 连本地 MCP server |
| **检索工具** | `KnowledgeService` Python 函数 | MCP 工具（同一个 `KnowledgeService`，经 MCP 协议暴露） |
| **引用展示** | `[Exxx]` → 前端后处理成 `[1]` + 可点击出处 | 不显示 `[Exxx]`（云端专用 prompt 指示不显示 ID） |
| **Prompt** | `agent_loop.ANALYST_SYSTEM`（646 字，含 [Exxx] 引用 + 防幻觉） | `deploy_oma.CLOUD_ANALYST_SYSTEM`（542 字，唯一差异：引用那行改为"不显示 [Exxx]"） |
| **流式** | 真 SSE 逐 token 流 | OMA 控制台原生流 |
| **互相影响** | ❌ 完全独立 | ❌ 完全独立 |

### 部署步骤（3 个终端）

```bash
# 终端 ① — MCP Server（本地知识库服务，保持运行）
.venv/bin/python -m kb.mcp_server --space oma-docs --port 8000

# 终端 ② — localtunnel（公网暴露，保持运行）
npx --cache /tmp/.npx-cache localtunnel --port 8000
# 看到 "your url is: https://xxxx.loca.lt" → 记下 URL

# 终端 ③ — 部署 OMA Agent（一次性）
.venv/bin/python -m scripts.deploy_oma --mcp-url https://xxxx.loca.lt/mcp
# 成功后打印 Agent ID + 控制台使用说明

# 然后在 OMA 控制台（https://oma.test.seewo.com）找到「kb-oma-analyst」→ 创建会话 → 提问
```

### 注意事项

- MCP server + localtunnel **必须保持运行**，否则 OMA Agent 无法检索。
- 知识库更新（重编译）后，MCP server 自动用最新快照（每次工具调用读当前快照）。
- `deploy_oma` 用**云端专用 prompt**（`CLOUD_ANALYST_SYSTEM`）：和本地唯一差异是引用行——云端不显示 `[Exxx]`，其余（检索流程/防幻觉/版本冲突/结构）完全一致。
- MCP 协议用 **streamable HTTP**（stateless + JSON 响应），不是 SSE（OMA 的 MCP 连接器 POST 到 `/mcp`，SSE 的 POST `/sse` 返回 405）。
- OMA 的 custom tool（`agent_toolset_20260401` + custom tools）在 brain mode 下**不通**（Agent 看不到 custom tool）；**MCP 连接器是另一条机制**（平台侧连接 MCP server），brain mode 下可用。

### 涉及的文件

| 文件 | 作用 |
|---|---|
| `kb/mcp_server.py` | MCP Server，包装 KnowledgeService 为 MCP 工具（streamable HTTP，stateless） |
| `scripts/deploy_oma.py` | 部署 OMA Agent（mcp_servers + mcp_toolset + 云端专用 prompt） |
| `kb/knowledge_service.py` | KnowledgeService（本地和云端共用，MCP server 从 `tool_schemas()` 读 description） |

---

## OMA 云端部署（文件挂载方案，推荐）

> **已验证**：无需 MCP server、无需 localtunnel、无需本地常驻进程。把知识库 JSON 文件上传到 OMA，Agent 用内置 `read`/`grep` 工具在沙箱内直接读文件检索。完全运行在 OMA 平台上。

### 架构

```
本地编译知识库 → 5 个 JSON 文件
    ↓
上传到 OMA Files API（一次性）
    ↓
OMA 沙箱 /kb/ 目录（文件挂载）
    ↓
OMA Agent（kb-files-agent）用内置 read/grep 读文件
    ↓
OMA 控制台对话界面 ← 用户提问
```

### 沙箱内目录结构

```
/kb/
  ├── topics.json       主题索引（51 主题，含 topic_id/title/aliases/claim_ids/关联）
  ├── claims.json       全部事实（933 条，含 text/status/scope/evidence_ids）
  ├── evidence.json     原文摘录（369 条，含 source_id/section/行号/quote）
  ├── sources.json      来源文档（含 source_id/title/source_url/revision）
  └── conflicts.json    冲突记录（含 claim_ids/reason/scope）
```

Agent 的操作方式：
- `read /kb/topics.json` → 看主题索引（等价 `read_index`）
- `grep "会话" /kb/claims.json` → 关键词搜索事实（等价 `search_wiki`）
- `read /kb/evidence.json` → 查原文出处（等价 `read_source`）
- `read /kb/conflicts.json` → 检查冲突

### 工作原理

1. **上传文件**（`scripts/deploy_oma_files.py`）：把快照里的 5 个 JSON 文件通过 OMA Files API 上传，获得 file_id。
2. **创建 Agent**：开启 OMA 内置工具集（`agent_toolset_20260401`，不禁用任何工具），system prompt 教 Agent 如何读 `/kb/*.json`。
3. **创建 Session**：把文件挂载到沙箱 `/kb/` 目录（`resources: [{type:"file", file_id, mount_path:"/kb/xxx.json"}]`）。
4. **OMA 控制台问答**：Agent 在沙箱内用内置 `read`/`grep` 读 JSON 文件，自主检索 + 回答。

### 部署命令（1 条命令）

```bash
# 部署 oma-docs 空间（上传 5 文件 + 创建 Agent + 创建 Session）
python -m scripts.deploy_oma_files --space oma-docs

# 部署 assessment 空间
python -m scripts.deploy_oma_files --space assessment

# 部署 + 直接提问测试
python -m scripts.deploy_oma_files --space oma-docs --ask "Agent 和 Session 有什么区别？"

# 然后在 OMA 控制台找「kb-files-agent」→ 创建会话（确保挂载 /kb/*.json）→ 提问
```

### 三种 OMA 部署方案对比

| | 本地前端 | OMA MCP | OMA 文件挂载（推荐） |
|---|---|---|---|
| **Agent** | 本地 `agent_loop` | OMA `kb-oma-analyst` | OMA `kb-files-agent` |
| **知识库位置** | 本地快照 | 本地（经 MCP server 读） | **上传到 OMA 沙箱内** |
| **检索工具** | `KnowledgeService`（Python 函数） | MCP 工具（我们写的 4 个） | **OMA 内置 read/grep** |
| **需要本地进程** | 否 | **是**（MCP server + localtunnel） | **否** |
| **需要公网暴露** | 否 | **是**（localtunnel） | **否** |
| **部署命令** | `streamlit run app.py` | 3 个终端 | **1 条命令** |
| **稳定性** | 高 | 中（依赖隧道） | **高（全在 OMA 内）** |
| **知识更新** | 重编译即可 | 重编译即可（MCP 自动读最新） | **需重新上传文件** |
| **互相影响** | ❌ | ❌ | ❌ |

### 验证结果

- **oma-docs**："如何创建智能体？" → 准确回答必填字段（beta/name/model）+ API 示例 ✅
- **assessment**："报告留十天来得及吗？" → 识别 7/30 天冲突 + 不选边 + 建议当天下载 + V1/V2 分别给步骤 ✅

### 涉及的文件

| 文件 | 作用 |
|---|---|
| `scripts/deploy_oma_files.py` | 上传 5 个 JSON 文件 + 创建 Agent（内置工具）+ 创建 Session（挂载文件） |
| OMA Files API | `POST /v1/files` 上传文件，返回 file_id |
| OMA Session resources | `resources: [{type:"file", file_id, mount_path}]` 挂载到沙箱 |

---

## OMA 云端建库（Builder 脚本在沙箱执行）

> **已验证**：把我们的 Python 编译脚本（`kb/` + `scripts/build.py`）打包上传到 OMA 沙箱，Agent 用内置 `bash` 工具执行脚本，在沙箱内完成完整的 Extract→Analyze→Organize→Publish 编译流程。与本地编译完全相同的代码、提示词和校验。

### 架构

```
本地打包 builder.zip（kb/ + scripts/ + requirements.txt）
本地打包 docs.zip（源 MDX 文档）
    ↓
上传到 OMA Files API
    ↓
OMA 沙箱（Agent 用 bash 执行）
  ├── unzip builder.zip + docs.zip
  ├── pip install -r requirements.txt
  ├── 写 .env（LLM_BASE_URL / LLM_API_KEY / LLM_BUILDER_MODEL）
  └── python -m scripts.build --space oma-docs --source docs --limit 5 --compile
        ↓
      我们的编译脚本在沙箱里跑：
        Loader（Python 切分 MDX）
        → Extractor（LLM 调 narrows-gateway，流式模式）
        → Analyzer（找冲突 + unknown 降级）
        → Organizer（归并主题）
        → Publish（Python 校验 + 写 JSON 快照）
        ↓
      产出：claims.json / topics.json / evidence.json / conflicts.json
      写在沙箱 /workspace/builder/data/oma-docs/snapshots/KB-001/
```

### 工作原理

1. **本地打包**：把 `kb/` 目录 + `scripts/` + `requirements.txt` 打成 `builder.zip`，把源文档打成 `docs.zip`。
2. **上传到 OMA**：通过 Files API 上传两个 zip，获得 file_id。
3. **创建 Builder Agent**：开启 OMA 内置工具集（`agent_toolset_20260401`，含 `bash`/`read`/`write`），system prompt 指示 Agent 按步骤执行编译命令。
4. **创建 Session**：挂载 builder.zip + docs.zip 到沙箱 `/mnt/session/uploads/`。
5. **Agent 执行 bash**：
   ```bash
   unzip builder.zip -d builder && unzip docs.zip -d docs
   cd builder && pip install -r requirements.txt
   printf 'LLM_PROTOCOL=openai\n...' > .env
   python -m scripts.build --space oma-docs --source /workspace/docs --limit 5 --compile
   ```
6. **编译脚本在沙箱内运行**：Loader 读 MDX → Extractor/Analyzer/Organizer 调 narrows-gateway（LLM）→ Publish 校验并写 JSON 快照。
7. **产出**：JSON 快照在沙箱文件系统内，可直接被同一沙箱的 Analyst Agent 读取，或下载后重新上传。

### 沙箱环境验证（已实测）

| 验证项 | 结果 |
|---|---|
| Python 版本 | ✅ 3.13.14（> 3.11 要求） |
| pip install | ✅ 成功安装 anthropic/pydantic/httpx/json-repair |
| 网络访问 narrows-gateway | ✅ 可达（HTTP 401 = 网络通，需要 Key） |
| bash 工具 | ✅ Agent 可执行任意命令 |

### 关键修复：流式模式绕开网关超时

narrows-gateway 非流式路径有 **15 秒硬性超时**（长生成请求返回 502）。Extractor 每篇 4-8 秒在超时线内通过；Analyzer（79 条 claim 一起送）必然超 15 秒 → 502。

**修复**：`kb/llm_client.py` 的 `complete()` 从非流式 `chat_turn()` 改为流式 `stream_chat()`（同文件已有实现，SSE 解析 + 工具调用增量合并）。流式路径不受 15 秒限制（实测 36 秒正常返回）。

### 验证结果

5 篇文档（agent-setup / budgets / cloud-sandboxes-reference / compatibility / concepts）：

| 指标 | 数量 |
|---|---|
| claims | **80**（supported 39 / unknown 41 / conflicted 0） |
| topics | **12** |
| evidence | **31** |
| conflicts | **0** |
| validation | ✅ ok（Python 校验通过，0 问题） |
| 编译耗时 | ~107 秒（含 5 次 Extract + Analyze + Organize） |

### 部署命令

```bash
# 1. 本地打包
zip -r /tmp/builder.zip kb/ scripts/ requirements.txt -x "*/__pycache__/*" "*.pyc"
cd ../open-managed-agents/docs/zh && ls *.mdx | head -5 | zip -@ /tmp/docs.zip

# 2. 上传到 OMA Files API
python -c "
import httpx
from kb.config import get_settings
s = get_settings()
for name, path in [('builder.zip', '/tmp/builder.zip'), ('docs.zip', '/tmp/docs.zip')]:
    with open(path, 'rb') as f:
        r = httpx.post(f'{s.oma_base_url}/v1/files',
            headers={'X-Api-Key': s.oma_api_key, 'anthropic-version': s.anthropic_version},
            files={'file': (name, f, 'application/zip')}, timeout=60)
    print(f'{name}: {r.json()[\"id\"]}')
"

# 3. 在 OMA 控制台创建 Builder Agent（开启 bash 工具）
#    或用 API 创建 + Session 挂载 zip + 发送编译指令

# 4. Agent 在沙箱里执行：
#    unzip → pip install → 写 .env → python -m scripts.build --compile
```

### 涉及的文件

| 文件 | 作用 |
|---|---|
| `kb/` + `scripts/build.py` + `requirements.txt` | 编译脚本（打包成 builder.zip 上传） |
| `kb/llm_client.py` | `complete()` 改为流式（绕开网关 15 秒非流式超时） |
| OMA Files API | 上传 builder.zip + docs.zip |
| OMA Agent（bash 工具） | 执行 unzip/pip install/python build |
