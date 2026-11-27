# OMA 产品文档知识库问答助手
**技术设计方案 · v4.5（两日 MVP）**  
2026-11-25｜25—26 日开发，27 日展示答辩

本方案采用 LLM Wiki 离线知识编译、主题知识表示与渐进式检索，结合 OMA 托管运行平台。详细编码规范见 `spec.md`，开发任务见 `task.md`。

## 1. 需求理解

面向 OMA 普通用户，提供独立产品帮助入口，用户能够按主题浏览知识、提出自然语言问题并获得有原文依据的操作指导。问答 Agent 从首版即注册并运行在 OMA 平台，而不是先开发独立 Agent Runtime 再迁移。当前知识来源为真实 OMA 中文 MDX/MD；测评资料独立建库。未来可扩展至整个代码仓库。

| 原题要求 | 本次 MVP 范围 |
|---|---|
| 资料整理 | 批量读取、自动编译主题 Wiki，标注版本和原文出处 |
| 用户问答 | OMA Managed Agent + Custom Tools；跨文档、操作指引、多轮、冲突与未知处理 |
| 资料更新 | 保留设计；本次优先初次建库，新增/替换和完整更新机制延期，有余量实现手动全量重建 |
| 效果验证 | 运行公开样题与自补题，记录真实回答、引用及检查结果 |

首版以单机、少量并发为目标，记录真实建库、问答耗时及效果。**本次为阶段性 MVP，不声称已完整覆盖原题资料更新要求。**

## 2. 方案选型与设计要点

### 2.1 为什么选择 LLM Wiki

| 方案 | 本项目取舍 |
|---|---|
| 原文直接问答 | 快速原型，但重复阅读，缺乏可浏览的主题沉淀 |
| 基础 Chunk-RAG | 原文召回成熟，主题组织、版本及冲突管理需额外设计 |
| 人工 FAQ | 内容可控，但持续人工归并和维护成本较高 |
| GraphRAG | 适合复杂关系与全局问题，首版图构建和检索链路成本较高 |
| **LLM Wiki** | **提前形成可浏览、可复用、可追溯的跨文档主题知识层**，承担前期编译和校验成本 |

LLM Wiki 与 RAG 并非互斥。首版采用主题索引与 Agent 渐进式读取，暂不引入向量库；后续根据评测扩展混合检索。选择依据是题目和时间约束，不预设准确率优势。

### 2.2 核心设计要点

| 核心问题 | 设计方案 |
|---|---|
| 跨文档知识组织 | 离线 LLM 编译为主题 Markdown，保留事实及证据 |
| OMA 平台打通 | **Runtime 与 Knowledge Service 解耦**：OMA 托管推理、会话与工具选择，Python 执行本地知识工具 |
| 版本与知识边界 | 显式标注适用范围，冲突保留双方，缺少证据不猜测 |
| 多轮与操作指引 | Agent 渐进式检索，复用 OMA Session，按需澄清 |
| 资料维护与未来知识扩展 | 保留快照更新设计和统一来源数据模型、source_type、commit、原文位置 |
| 可复现验证 | 评测通过真实 OMA Session 执行，保留实测证据 |

## 3. 方案描述

### 3.1 总体架构

```mermaid
flowchart TD
  A[OMA 中文 MDX / 独立测评资料] --> B[文档接入与来源登记]
  B --> C[Python + LLM 知识编译]
  C --> D[校验并发布本地 Wiki]
  D --> E[知识浏览]
  D <--> F[Python 只读知识工具]
  F <--> G[OMA Adapter / Tool Dispatcher]
  G <--> H[OMA Managed Agent / Session / Events]
  I[Streamlit 问答] <--> G
  J[评测 CLI] --> G
```

**知识在本地构建，Agent 在 OMA 上运行。** Python 接入层执行 Custom Tools，将本地知识返回 OMA；前端与评测共享接入层。首版复用团队测试部署，不修改 OMA 源码。由本地客户端主动建立 HTTPS/SSE 连接，接收工具请求、读取本地文件、回传结果；无需内网穿透或云端挂载本地目录。客户端需在会话执行期间保持运行。

### 3.2 原始资料接入

项目实际布局为 `oma-project/oma-kb-assistant`（开发项目）与 `oma-project/open-managed-agents`（只读参考仓库）并列。以开发项目为工作目录，静态读取 `../open-managed-agents/docs/zh` 的 MDX/MD，保留标题、表格、步骤、提示、代码、链接及原始行范围，不执行 JSX/JS。记录文档 ID、路径、修订、哈希、Git commit 和来源类型；长文按小节分批。真实 OMA 文档与 D01–D06 测评资料分开存储、编译和检索，样题不参与建库。首版先小批验证，逐步扩大覆盖范围，实际导入范围写入 manifest。

### 3.3 离线知识编译

```mermaid
flowchart LR
  A[Extractor] --> B[Resolver] --> C[Analyzer] --> D[Organizer] --> E[Lint / Publish]
```

| 阶段 | 职责与输出 |
|---|---|
| Extractor | 提取单文档规则、步骤、范围、证据，保存结构化结果 |
| Resolver | 按需补全跨文档关联及知识缺口，无证据保留未知 |
| Analyzer | 对照原文复核事实、版本、遗漏与冲突 |
| Organizer | 归并主题、去重、组织摘要、关联与事实引用 |
| Lint / Publish | Python 验证后生成 Markdown、索引、JSON，并发布初始快照 |

**固定阶段、动态执行。** 首版允许 Resolver 与 Analyzer 合并为一次调用，不改变逻辑职责；离线模型优先验证 OMA Messages API，Python 编排；在线问答使用 OMA Managed Agent。无需创建四个独立托管 Agent 或运行时生成工作流程序。

### 3.4 本地知识表示

```text
data/<space>/
  raw/<source_id>/r1.md
  sources.json
  cache/
  current.json
  snapshots/KB-001/
    manifest.json
    claims.json
    evidence.json
    conflicts.json
    wiki/
      _schema.md
      SKILL.md
      _index.md
      topics/<topic_id>.md
```

**Markdown 面向人和 Agent，JSON 面向程序校验与维护。** 事实记录统一存储，Python 渲染主题 Markdown；证据链接至原文修订、小节、行范围。主题动态生成。首版仅要求首次成功快照，保留来源清单和原文；失败不发布不完整知识。完整增量更新及回滚延期。

### 3.5 资料更新及未来仓库级知识（后续设计）

采用增量提取、全局归并、校验后发布思路：新增/替换文档时保留历史修订，按哈希及提取规则版本复用未变化提取结果，撤销失效事实，重新验证和生成候选快照，成功后切换，失败保留旧版本。旧产品版本、文档修订、Wiki 快照是不同概念。

未来扩展 Source Loader 和提取模型，纳入代码、API 定义、测试和配置，记录 commit、发布版本、符号及行范围，按 Git Diff 更新。**代码更新快于文档时识别实现与说明差异，但不能把 main 分支最新代码直接当作已部署产品行为。** 需要结合实际 release/commit 与部署配置判断。维持 Agent 工具接口稳定，不把代码分析纳入本次两天实现。

未来支持双问答入口：自建 Web 和 OMA Console 原生对话。当前 Custom Tools 依赖应用客户端处理该 Session 的工具事件，控制台直接创建的会话不能默认访问本地 Wiki；后续部署 OMA 可访问的 MCP 知识服务，或评估固定 Wiki 的 Skill 接入。两个入口目标是共享知识与 Agent 配置，各自独立 Session；目前仅验收自建 Web/CLI。

### 3.6 OMA 接入与运行边界

用户已登录 OMA 测试环境 `https://oma.test.seewo.com`，已配置模型并创建工作区 API Key。实际 API 入口、凭据权限、模型 ID、Environment ID 和 SDK 兼容性需实测。使用公开 `/v1` API，优先 Anthropic Python SDK；若 SDK 与部署合同不兼容，封装官方 HTTP 请求。先测试 `/v1/models`、Agent/Session Hello World，再验证本地随机识别码 Custom Tool。密钥仅存本地环境变量；不修改共享环境配置；只允许登记知识的只读工具访问。

### 3.7 在线问答

```mermaid
sequenceDiagram
  participant U as 用户/Streamlit
  participant P as Python Adapter
  participant O as OMA Session
  participant K as 本地 Wiki
  U->>P: 提问
  P->>O: user.message
  O-->>P: 自定义工具请求 / requires_action
  P->>K: 读取索引/主题/原文
  K-->>P: 知识与证据
  P->>O: custom_tool_result
  O-->>P: 继续检索或最终回答
  P-->>U: 答案、验证后的原文引用
```

**索引 → 主题 → 原文证据。** 提供 read_index、read_topic、read_source，关键词 search_wiki 可后续补充。OMA Agent 决定调用工具；Python 处理请求、结果回传和事件恢复。通过 OMA Session 保留多轮上下文；切换知识空间必须新建 Session。引用由 Python 检查其存在且本轮已读取，语义支持仍需评测。

例如测评 P03：D02 说明 blob 地址不能跨浏览器交付，D04 给出 V2「工作成果」下载步骤，Agent 跨主题组合两份证据，指导先下载再通过团队附件渠道发送。版本缺失则追问，7/30 天资料冲突保留双方，未知行为不猜测。

### 3.8 前端页面

本次 Streamlit 只实现智能问答和知识浏览两个页面，共享当前知识快照。问答展示多轮、引用和工具轨迹；浏览直接渲染主题 Markdown 和原文。资料管理页面延期；首版通过 CLI 建库。

### 3.9 评测与交付

独立 CLI 运行 P01–P08、自补 P09，另选真实产品问题验证。P06 多轮使用同 Session，其余题独立；记录真实回答、引用、检查结果、工具轨迹、模型/Agent/知识版本、耗时。保存实际调试记录、README、运行命令和知识覆盖范围。未执行或未复核测试标记相应状态，不伪造通过率。更新回归留待后续。

## 4. 设计理由

借鉴 Claude Knowledge Wiki 的分阶段编译、溯源与验证，借鉴 LLM Wiki 的主题 Markdown 与渐进式读取。本版利用 OMA Managed Agent 提供的会话与工具调度，避免重复开发运行引擎；本地知识服务仍独立，便于未来接入整个仓库或封装 MCP。首版采用 Python 3.11+、Anthropic SDK/HTTP、可配置模型 API、Pydantic、Streamlit、Markdown/JSON、pytest。实际效果由联调和评测决定。

## 5. 分工和排期

| 日期 | 优先任务 | 交付 |
|---|---|---|
| 11/25 | API 与 Custom Tool smoke、来源模型、离线知识编译 | 真实接入闭环及首批 Wiki |
| 11/26 | 正式问答、知识浏览、评测、修复与 README | 可运行 MVP 及真实验证结果 |
| 11/27 | 验收展示 | 端到端演示、当前限制及后续设计 |

官方参考：[OMA 仓库](https://github.com/superduck-ai/open-managed-agents)、[Quickstart](https://oma.mintlifysite.com/docs/zh/quickstart)、[API Overview](https://oma.mintlifysite.com/docs/zh/api/overview)、[Tools](https://oma.mintlifysite.com/docs/zh/tools)。事件字段等具体合同以当前部署联调为准。
