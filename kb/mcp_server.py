"""MCP Server：把 KnowledgeService 的只读检索工具暴露为 MCP 工具，供 OMA 云端 Agent 调用。

独立运行，不影响本地前端。启动：
  python -m kb.mcp_server --space oma-docs --port 8000
然后 ngrok http 8000 暴露公网 URL，OMA Agent 的 mcp_servers 指向 http://<url>/sse。
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp.server.mcpserver import MCPServer

from kb.config import get_settings
from kb.knowledge_service import KnowledgeService
from kb.store import SpaceStore

log = logging.getLogger("kb.mcp_server")


def build_server(space: str, settings) -> tuple[MCPServer, KnowledgeService]:
    store = SpaceStore(space, settings.kb_root_abs)
    ks = KnowledgeService(store)
    mcp = MCPServer(f"kb-mcp-{space}", instructions="OMA 产品知识库检索服务：read_index/read_topic/read_source/search_wiki")
    # 从 ks.tool_schemas() 读 description，避免和 knowledge_service 双份漂移
    desc = {s["name"]: s["description"] for s in ks.tool_schemas()}

    @mcp.tool(name="read_index", description=desc.get("read_index", ""))
    def read_index() -> str:
        return ks.read_index()

    @mcp.tool(name="read_topic", description=desc.get("read_topic", ""))
    def read_topic(topic_id: str, section: str = "") -> str:
        return ks.read_topic(topic_id, section)

    @mcp.tool(name="read_source", description=desc.get("read_source", ""))
    def read_source(evidence_id: str) -> str:
        return ks.read_source(evidence_id)

    @mcp.tool(name="search_wiki", description=desc.get("search_wiki", ""))
    def search_wiki(query: str) -> str:
        return ks.search_wiki(query)

    return mcp, ks


def main():
    ap = argparse.ArgumentParser(description="MCP Server for KnowledgeService")
    ap.add_argument("--space", default="oma-docs")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="0.0.0.0")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    settings = get_settings()
    mcp, ks = build_server(args.space, settings)

    if not ks.has_snapshot():
        print(f"[error] 空间 {args.space} 无快照，请先 build --compile")
        sys.exit(1)

    sid = ks.store.read_current()
    print(f"[mcp_server] space={args.space} | snapshot={sid} | {len(ks.store.read_topics())}主题/{len(ks.store.read_claims())}事实")
    print(f"[mcp_server] endpoint: http://{args.host}:{args.port}/mcp")
    print(f"[mcp_server] ngrok/localtunnel 暴露后，OMA Agent mcp_servers URL 填: https://<url>/mcp")
    mcp.run(transport="streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
