# AI Coding 启动指令（Local First，2026-11-25 调整）

在 `oma-project/oma-kb-assistant` 中打开编码智能体，将以下文字作为第一条指令。真实密钥仅在本机 `.env` 中配置。

请完整阅读 assignment.md、spec.md（尤其 §0 Local First 决策）、task.md（Local First 开发清单 LF1–LF8）。assignment 是原始题目（保持原文不变），spec §0 / task 末段是当前最新技术决策，覆盖先前 OMA 主线。当前目录是 oma-project/oma-kb-assistant，旁边已有 open-managed-agents 仓库，复用 `../open-managed-agents/docs/zh` 作为真实中文知识来源，不修改该仓库。

**策略**：Local First，OMA 集成后置。我提供独立 LLM API（Base URL/API Key/模型名），Builder 与 Analyst 共用统一 LLM Client、支持独立配置模型名；Analyst 改为本地轻量 Agent Runtime（LLM 自主调用 read_index/read_topic/read_source 的 Agent Loop + 多轮上下文 + 引用核查 + 次数/异常限制），**不要简化为固定检索后单次 LLM 问答**。Builder 四阶段（Extractor/Resolver/Analyzer/Organizer）独立，各阶段 Prompt 认真设计，真实通过 LLM 编译，不拼接原文冒充编译。OMA Adapter 与测试代码保留，记录已验证平台限制（所有模型为 chat_completions 后端，brain mode 不桥接 custom tool），不再处理兼容性，不改官方仓库。保持 Prompt/KnowledgeService/LLM Client/Agent Runtime 解耦，为后续迁移 OMA 保留接口。

基于已有代码继续开发，不要重新初始化项目：数据层（kb/models.py、kb/loader.py、kb/store.py）和 kb/knowledge_service.py、kb/tool_dispatcher.py 与模型解耦，直接复用；kb/compiler.py 已有 ModelClient Protocol 依赖注入，换 LLM Client 实现即可，并拆分为四阶段独立；新增 kb/llm_client.py（统一 LLM Client，实现 ModelClient Protocol）与 kb/agent_loop.py（本地 Agent Runtime，返回对齐 TurnResult）；kb/config.py 加 LLM_* 字段；app.py 问答页改调本地 agent_loop，浏览页不动；scripts/ask.py/evaluate.py/build.py 改用本地 LLM Client / agent。

凭据由我在本地 `.env` 填写 `LLM_*` 变量（LLM_BASE_URL/LLM_API_KEY/LLM_BUILDER_MODEL/LLM_ANALYST_MODEL/LLM_PROTOCOL），不要求发送密钥。先确认 LLM API 协议（OpenAI 兼容 /v1/chat/completions 还是 Anthropic 兼容 /v1/messages）与是否支持 function calling / tool_use。

今日目标：3～5 篇真实中文文档 → LLM 自动建库 → Knowledge Wiki → 本地 Analyst Agent 自主检索 → Streamlit Web 问答，端到端跑通；真实模型 + 真实文档验证，不硬编码问答结果，不伪造测试数据。成功后再扩大覆盖范围。assignment.md 保持原文不变；同步更新 spec.md 和 task.md。普通工程实现可自主决定，保持核心架构和验收标准。每完成一项更新 task.md 并记录实际结果。现在从 LF1（LLM Client）开始实际编码和测试。
