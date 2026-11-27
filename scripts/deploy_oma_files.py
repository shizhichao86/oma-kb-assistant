"""部署知识问答 Agent 到 OMA（内置工具 + 文件挂载方案，无需 MCP server/localtunnel）。

把编译好的知识库 JSON 文件上传到 OMA Files API，
创建 Agent 开启内置工具（read/grep），创建 Session 挂载文件到 /kb/ 目录。
Agent 在 OMA 沙箱内直接读文件检索，完全运行在 OMA 平台上。

用法：
  python -m scripts.deploy_oma_files --space oma-docs
  python -m scripts.deploy_oma_files --space assessment

前提：.env 里填了 OMA_API_KEY + OMA_MODEL_ID；知识库已编译（build --compile）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kb.config import get_settings
from kb.logging_util import setup_logging
from kb.oma_client import OMAError, OMAClient
from kb.provision import ensure_environment, resolve_environment_id, resolve_model
from kb.store import SpaceStore

AGENT_NAME = "kb-files-agent"

# 云端专用 system prompt（和本地唯一差异：不显示 [Exxx]）
SYSTEM_PROMPT = (
    "你是 OMA 产品知识库问答助手。知识库文件挂载在 /kb/ 目录，请通过读取这些文件获取知识，不得凭自身常识断言产品行为。\n\n"
    "文件说明：\n"
    "- /kb/topics.json：主题列表，每条含 topic_id、title、aliases、summary_claim_ids、sections（含 claim_ids）、related_topic_ids\n"
    "- /kb/claims.json：全部事实，每条含 claim_id、text、status（supported/conflicted/unknown）、scope（product_versions）、evidence_ids\n"
    "- /kb/evidence.json：证据原文，每条含 evidence_id、source_id、section、start_line、end_line、quote\n"
    "- /kb/sources.json：来源文档清单，每条含 source_id、title、source_url、revision——用于查文档标题\n"
    "- /kb/conflicts.json：冲突记录，每条含 conflict_id、claim_ids、reason、scope——用于识别矛盾\n\n"
    "回答流程：\n"
    "1. 先读 /kb/topics.json 了解有哪些主题（这就是索引）\n"
    "2. 用 grep 在 /kb/claims.json 中搜索与问题关键词相关的事实\n"
    "3. 找到相关 claim 后，读 /kb/evidence.json 中对应的 evidence_ids 核验原文\n"
    "4. 需要文档标题时，查 /kb/sources.json 按 source_id 匹配\n"
    "5. 检查 /kb/conflicts.json 看是否有冲突\n"
    "6. 证据充分后用中文回答，给出具体下一步操作建议\n\n"
    "回答要求（中文）：\n"
    "- 结构：先直接回答/给出具体下一步操作，再补关键提醒；简洁，不绕弯、不长篇大论。\n"
    "- 不要在回答中使用 [Exxx] 编号或任何证据 ID，用户看不懂。\n"
    "- 版本差异（如 V1/V2）不混用，明确说明哪个版本怎么做；冲突列双方依据与原因，不偏信一方；资料不足时说明已知与未知，不编造。\n"
    "- 需要用户补充信息时，先给出条件式说明或追问，得到补充后在同一会话继续。\n"
)


def upload_file(oma: OMAClient, local_path: Path, filename: str) -> str:
    """上传文件到 OMA Files API，返回 file_id。"""
    import httpx
    s = oma.settings
    # 用独立 httpx 请求（不带默认 content-type: application/json，否则与 multipart 冲突）
    with open(local_path, "rb") as f:
        resp = httpx.post(
            f"{s.oma_base_url.rstrip('/')}/v1/files",
            headers={
                "X-Api-Key": s.oma_api_key,
                "anthropic-version": s.anthropic_version,
            },
            files={"file": (filename, f, "application/json")},
            timeout=120,
        )
    if resp.status_code >= 400:
        raise OMAError(resp.status_code, f"/v1/files upload {filename}", resp.text)
    data = resp.json()
    file_id = data.get("id")
    print(f"  [upload] {filename} -> {file_id} ({local_path.stat().st_size} bytes)")
    return file_id


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="部署知识问答 Agent 到 OMA（内置工具 + 文件挂载）")
    ap.add_argument("--space", default="oma-docs", help="知识空间名")
    ap.add_argument("--agent-name", default=AGENT_NAME)
    ap.add_argument("--ask", default=None, help="部署后直接提问测试")
    args = ap.parse_args(argv)

    setup_logging()
    settings = get_settings()
    if not settings.has_credentials() or not settings.oma_model_id:
        print("[blocked] 缺少 OMA 凭据，请在 .env 填写 OMA_API_KEY / OMA_MODEL_ID", file=sys.stderr)
        return 1

    store = SpaceStore(args.space, settings.kb_root_abs)
    snapshot_dir = store.current_snapshot_dir()
    if snapshot_dir is None:
        print(f"[blocked] 空间 {args.space} 无快照，请先 build --compile", file=sys.stderr)
        return 1

    try:
        with OMAClient(settings) as oma:
            resolve_model(oma, settings)
            env = ensure_environment(oma, settings)
            env_id = resolve_environment_id(env)
            print(f"[env] {env_id}")

            # 1. 上传知识库文件
            print(f"\n=== 上传知识库文件（快照 {store.read_current()}）===")
            files_to_upload = [
                ("topics.json", snapshot_dir / "topics.json"),
                ("claims.json", snapshot_dir / "claims.json"),
                ("evidence.json", snapshot_dir / "evidence.json"),
                ("sources.json", store.root / "sources.json"),
                ("conflicts.json", snapshot_dir / "conflicts.json"),
            ]
            file_ids = {}
            for filename, local_path in files_to_upload:
                if not local_path.exists():
                    print(f"  [skip] {filename} 不存在", file=sys.stderr)
                    continue
                file_ids[filename] = upload_file(oma, local_path, filename)

            if not file_ids:
                print("[failed] 没有文件上传成功", file=sys.stderr)
                return 2

            # 2. 创建/更新 Agent（开启内置工具，不禁用）
            print(f"\n=== 创建 Agent（内置工具 read/grep）===")
            body = {
                "name": args.agent_name,
                "model": {"id": settings.oma_model_id, "speed": "standard"},
                "system": SYSTEM_PROMPT,
                "tools": [{"type": "agent_toolset_20260401"}],
                "description": "OMA KB Assistant（文件挂载，无 MCP）",
                "skills": [],
                "mcp_servers": [],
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

            # 3. 创建 Session，挂载文件到 /kb/
            print(f"\n=== 创建 Session（挂载文件到 /kb/）===")
            resources = []
            for filename, fid in file_ids.items():
                resources.append({
                    "type": "file",
                    "file_id": fid,
                    "mount_path": f"/kb/{filename}",
                })
            sess = oma._request("POST", "/v1/sessions", params={"beta": "true"}, body={
                "agent": aid,
                "environment_id": env_id,
                "resources": resources,
                "metadata": {"space": args.space, "snapshot": store.read_current()},
            })
            sid = sess.get("id") or sess.get("session_id")
            print(f"[session] {sid}")
            print(f"  挂载文件: {[r['mount_path'] for r in resources]}")

            print(f"\n{'='*55}")
            print(f"OMA Agent 已部署（文件挂载方案，无需 MCP/localtunnel）！")
            print(f"  Agent:    {args.agent_name} (ID: {aid})")
            print(f"  Session:  {sid}")
            print(f"  环境:     {env_id}")
            print(f"  模型:     {settings.oma_model_id}")
            print(f"  快照:     {store.read_current()}")
            print(f"  挂载:     {', '.join(r['mount_path'] for r in resources)}")
            print(f"{'='*55}")
            print(f"\n在 OMA 控制台使用：")
            print(f"  1. 登录 {settings.oma_base_url}")
            print(f"  2. 找到智能体「{args.agent_name}」")
            print(f"  3. 创建会话时，确保挂载了 /kb/*.json 文件")
            print(f"  4. 提问——Agent 用内置 read/grep 读文件检索")

            # 4. 可选：直接提问测试
            if args.ask:
                print(f"\n=== 提问测试 ===")
                from kb.session_loop import run_turn
                turn = run_turn(oma, session_id=sid, user_text=args.ask, tool_handler=None)
                print(f"[stop] {turn.stop_reason} | elapsed={turn.elapsed}s")
                print(f"[回答]\n{turn.text[:1000]}")
                if turn.error:
                    print(f"[error] {turn.error}")

            return 0

    except OMAError as exc:
        print(f"[failed] OMAError: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"[failed] {exc!r}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
