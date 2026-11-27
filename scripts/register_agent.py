"""注册正式知识问答 Agent（kb-analyst）：Analyst Prompt + 只读知识工具。

工具 schema 空间无关；实际 KnowledgeService 在 ask 时按空间绑定。
运行：python -m scripts.register_agent
"""
from __future__ import annotations

import sys

from kb.config import get_settings
from kb.knowledge_service import KnowledgeService
from kb.logging_util import setup_logging
from kb.oma_client import OMAError, OMAClient
from kb.provision import ensure_agent, ensure_environment, resolve_agent_id_version
from kb.store import SpaceStore

from kb.agent_loop import ANALYST_SYSTEM  # 统一用最新版（含 search_wiki + 防幻觉）

ANALYST_NAME = "kb-analyst"



def main(argv: list[str] | None = None) -> int:
    setup_logging()
    settings = get_settings()
    if not settings.has_credentials() or not settings.oma_model_id:
        print("[blocked] 缺少凭据或 OMA_MODEL_ID", file=sys.stderr)
        return 1
    # 用任一已有快照空间取工具 schema（schema 一致）
    ks = KnowledgeService(SpaceStore("oma-docs", settings.kb_root_abs))
    schemas = ks.agent_tools()  # NOTE: brain mode 不支持 custom tool；OMA 部署走 deploy_oma（MCP）。此分支待 messages 后端模型可用时启用。
    try:
        with OMAClient(settings) as oma:
            ensure_environment(oma, settings)
            agent = ensure_agent(
                oma, settings,
                name=ANALYST_NAME,
                system=ANALYST_SYSTEM,
                tools=schemas,
                description="OMA KB Assistant：基于本地知识库 Wiki 的产品问答分析师",
            )
            aid, ver = resolve_agent_id_version(agent)
            print(f"[register] agent={ANALYST_NAME} id={aid} version={ver} tools={[s['name'] for s in schemas]}")
    except OMAError as exc:
        print(f"[failed] {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
