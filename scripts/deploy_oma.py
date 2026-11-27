"""部署知识问答 Agent 到 OMA 平台（通过 MCP 连接器连本地知识库）。

独立脚本，不影响本地前端。用法：
  1. 启动 MCP server:  python -m kb.mcp_server --space oma-docs --port 8000
  2. ngrok 暴露:       ngrok http 8000 → 得到 https://xxx.ngrok.io
  3. 部署 Agent:       python -m scripts.deploy_oma --mcp-url https://xxx.ngrok.io/sse
  4. 在 OMA 控制台用该 Agent 开会话问答。

前提：.env 里填了 OMA_API_KEY + OMA_MODEL_ID；MCP server + ngrok 保持运行。
"""
from __future__ import annotations

import argparse
import sys

from kb.config import get_settings
from kb.logging_util import setup_logging
from kb.oma_client import OMAError, OMAClient
from kb.provision import ensure_environment, resolve_environment_id, resolve_model
from kb.agent_loop import ANALYST_SYSTEM as _LOCAL_PROMPT

# 云端专用 prompt：和本地完全一样，只把引用那一条改成"不显示 [Exxx]"。
# 其他（防幻觉、版本冲突、结构、检索流程）全部和本地一致。
CLOUD_ANALYST_SYSTEM = _LOCAL_PROMPT.replace(
    "- 引用：使用 [E0001] 形式的真实 evidence ID。**严禁自造 evidence 编号**——只能引用本轮工具返回结果中字面出现的 [Exxxx]；不确定就不引用。注意区分事实编号 Cxxxx 与证据编号 Exxxx，不要把 Cxxxx 当 Exxxx 引用。",
    "- 不要在回答中使用 [Exxx] 编号或任何证据 ID，用户看不懂。",
)

AGENT_NAME = "kb-oma-analyst"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="部署知识问答 Agent 到 OMA（MCP 连接器）")
    ap.add_argument("--mcp-url", required=True, help="MCP server 的公网 SSE URL（ngrok 暴露后的，如 https://xxx.ngrok.io/sse）")
    ap.add_argument("--agent-name", default=AGENT_NAME)
    args = ap.parse_args(argv)

    setup_logging()
    settings = get_settings()
    if not settings.has_credentials() or not settings.oma_model_id:
        print("[blocked] 缺少 OMA 凭据，请在 .env 填写 OMA_API_KEY / OMA_MODEL_ID", file=sys.stderr)
        return 1

    try:
        with OMAClient(settings) as oma:
            resolve_model(oma, settings)
            env = ensure_environment(oma, settings)
            env_id = resolve_environment_id(env)
            print(f"[env] {env_id}")

            body = {
                "name": args.agent_name,
                "model": {"id": settings.oma_model_id, "speed": "standard"},
                "system": CLOUD_ANALYST_SYSTEM,
                "mcp_servers": [{"type": "url", "name": "kb", "url": args.mcp_url}],
                "tools": [{"type": "mcp_toolset", "mcp_server_name": "kb"}],
                "description": "OMA KB Assistant (MCP) — 基于本地知识库的产品问答",
                "skills": [],
                "multiagent": None,
            }

            existing = oma.find_agent_by_name(args.agent_name)
            if existing:
                aid = existing["id"]
                body["version"] = existing.get("version")
                resp = oma._request("POST", f"/v1/agents/{aid}", params={"beta": "true"}, body=body)
                print(f"[updated] agent={args.agent_name} id={aid} version={resp.get('version')}")
            else:
                resp = oma._request("POST", "/v1/agents", params={"beta": "true"}, body=body)
                aid = resp["id"]
                print(f"[created] agent={args.agent_name} id={aid} version={resp.get('version')}")

            print(f"\n{'='*50}")
            print(f"OMA Agent 已部署！")
            print(f"  Agent ID: {aid}")
            print(f"  MCP URL:  {args.mcp_url}")
            print(f"  环境 ID:  {env_id}")
            print(f"  模型:    {settings.oma_model_id}")
            print(f"{'='*50}")
            print(f"\n在 OMA 控制台使用：")
            print(f"  1. 登录 {settings.oma_base_url}")
            print(f"  2. 找到智能体「{args.agent_name}」(ID: {aid})")
            print(f"  3. 创建会话，选择环境")
            print(f"  4. 在对话界面提问——Agent 会调 MCP 工具(read_index/read_topic/read_source)检索本地知识库")
            print(f"\n注意：MCP server + ngrok 必须保持运行，否则 Agent 无法检索。")
            return 0

    except OMAError as exc:
        print(f"[failed] OMAError: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"[failed] {exc!r}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
