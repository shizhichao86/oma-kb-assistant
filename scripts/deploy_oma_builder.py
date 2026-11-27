"""部署 Builder Agent 到 OMA（云端建库）：上传 builder.zip + docs.zip + 创建 Agent + 发送编译指令。

一条命令完成：打包代码 → 上传文件 → 创建 Builder Agent → 创建 Session → 发送编译指令。
Builder Agent 在 OMA 沙箱内用 bash 执行我们的 Python 编译脚本，与本地完全相同的流程。

用法：
  # 编译 oma-docs（5 篇验证）
  python -m scripts.deploy_oma_builder --space oma-docs --limit 5

  # 编译 assessment
  python -m scripts.deploy_oma_builder --space assessment

  # 编译 + 直接提问测试产出
  python -m scripts.deploy_oma_builder --space oma-docs --limit 5 --ask "Agent 和 Session 有什么区别？"

前提：.env 里填了 OMA_API_KEY + OMA_MODEL_ID + LLM_API_KEY + LLM_BASE_URL + LLM_BUILDER_MODEL。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx

from kb.config import get_settings
from kb.logging_util import setup_logging
from kb.oma_client import OMAError, OMAClient
from kb.provision import ensure_environment, resolve_environment_id, resolve_model
from kb.session_loop import run_turn
from kb.store import SpaceStore

BUILDER_AGENT_NAME = "kb-builder"

BUILDER_SYSTEM = (
    "你是知识库编译器。你会收到 builder.zip（Python 代码）和 docs.zip（源文档）。\n"
    "请按用户指令解压代码、安装依赖、写 .env 配置文件、运行编译脚本，并完整报告输出。\n"
    "执行 bash 命令时要准确传递每一步的输出，不要省略错误信息。\n"
)


def package_builder_zip(project_dir: Path) -> Path:
    """打包 kb/ + scripts/ + requirements.txt 为 builder.zip。"""
    zip_path = Path(tempfile.mktemp(suffix=".zip"))
    subprocess.run(
        ["zip", "-r", str(zip_path), "kb/", "scripts/", "requirements.txt",
         "-x", "*/__pycache__/*", "*.pyc"],
        cwd=str(project_dir), capture_output=True, check=True,
    )
    return zip_path


def package_docs_zip(space: str, settings, limit: int | None = None) -> Path:
    """打包源文档为 docs.zip。"""
    zip_path = Path(tempfile.mktemp(suffix=".zip"))

    if space == "assessment":
        src = project_dir / "assignment.md"
        subprocess.run(["zip", str(zip_path), "assignment.md"], cwd=str(project_dir), capture_output=True, check=True)
    else:
        docs_dir = settings.repo_path_abs / "docs" / "zh"
        # 用 Python glob 列出文件，避免 shell glob 问题
        files = sorted(p.name for p in docs_dir.glob("*.mdx"))
        if limit:
            files = files[:limit]
        if not files:
            raise RuntimeError(f"在 {docs_dir} 未找到 .mdx 文件")
        # 逐个加入 zip
        for fname in files:
            subprocess.run(["zip", str(zip_path), fname], cwd=str(docs_dir), capture_output=True, check=True)
    return zip_path


def upload_file(oma_settings, local_path: Path, filename: str) -> str:
    """上传文件到 OMA Files API，返回 file_id。"""
    s = oma_settings
    with open(local_path, "rb") as f:
        r = httpx.post(
            f"{s.oma_base_url.rstrip('/')}/v1/files",
            headers={"X-Api-Key": s.oma_api_key, "anthropic-version": s.anthropic_version},
            files={"file": (filename, f, "application/zip")},
            timeout=120,
        )
    if r.status_code >= 400:
        raise OMAError(r.status_code, f"/v1/files upload {filename}", r.text)
    file_id = r.json().get("id")
    print(f"  [upload] {filename} -> {file_id} ({local_path.stat().st_size} bytes)")
    return file_id


project_dir = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="云端建库：上传脚本 + 文档 → OMA 沙箱执行编译")
    ap.add_argument("--space", default="oma-docs", help="知识空间名")
    ap.add_argument("--limit", type=int, default=None, help="限制文档数量（oma-docs 用）")
    ap.add_argument("--ask", default=None, help="编译后直接提问测试产出")
    ap.add_argument("--agent-name", default=BUILDER_AGENT_NAME)
    args = ap.parse_args(argv)

    setup_logging()
    settings = get_settings()

    # 检查凭据
    if not settings.has_credentials() or not settings.oma_model_id:
        print("[blocked] 缺少 OMA 凭据（OMA_API_KEY / OMA_MODEL_ID）", file=sys.stderr)
        return 1
    if not settings.llm_api_key or not settings.llm_base_url:
        print("[blocked] 缺少 LLM 凭据（LLM_API_KEY / LLM_BASE_URL）", file=sys.stderr)
        return 1

    print(f"=== 云端建库：space={args.space} limit={args.limit} ===\n")

    # 1. 打包
    print("--- 打包 ---")
    builder_zip = package_builder_zip(project_dir)
    docs_zip = package_docs_zip(args.space, settings, args.limit)
    print(f"  builder.zip: {builder_zip.stat().st_size} bytes")
    print(f"  docs.zip: {docs_zip.stat().st_size} bytes")

    # 2. 上传
    print("\n--- 上传到 OMA ---")
    builder_file_id = upload_file(settings, builder_zip, "builder.zip")
    docs_file_id = upload_file(settings, docs_zip, "docs.zip")

    # 3. 创建/更新 Builder Agent
    print("\n--- 创建 Builder Agent ---")
    try:
        with OMAClient(settings) as oma:
            resolve_model(oma, settings)
            env = ensure_environment(oma, settings)
            env_id = resolve_environment_id(env)
            print(f"  [env] {env_id}")

            body = {
                "name": args.agent_name,
                "model": {"id": settings.oma_model_id, "speed": "standard"},
                "system": BUILDER_SYSTEM,
                "tools": [{"type": "agent_toolset_20260401"}],
                "description": "云端知识库编译器（bash 执行 Python 编译脚本）",
                "skills": [], "mcp_servers": [], "multiagent": None,
            }
            existing = oma.find_agent_by_name(args.agent_name)
            if existing:
                aid = existing["id"]
                body["version"] = existing.get("version")
                resp = oma._request("POST", f"/v1/agents/{aid}", params={"beta": "true"}, body=body)
                print(f"  [updated] {args.agent_name} id={aid} version={resp.get('version')}")
            else:
                resp = oma._request("POST", "/v1/agents", params={"beta": "true"}, body=body)
                aid = resp["id"]
                print(f"  [created] {args.agent_name} id={aid} version={resp.get('version')}")

            # 4. 创建 Session + 挂载 zip
            print("\n--- 创建 Session（挂载 zip）---")
            sess = oma._request("POST", "/v1/sessions", params={"beta": "true"}, body={
                "agent": aid,
                "environment_id": env_id,
                "resources": [
                    {"type": "file", "file_id": builder_file_id, "mount_path": "/mnt/session/uploads/builder.zip"},
                    {"type": "file", "file_id": docs_file_id, "mount_path": "/mnt/session/uploads/docs.zip"},
                ],
                "metadata": {"space": args.space, "task": "cloud-build"},
            })
            sid = sess.get("id") or sess.get("session_id")
            print(f"  [session] {sid}")

            # 5. 发送编译指令
            print("\n--- 发送编译指令 ---")
            source_path = "/workspace/docs" if args.space != "assessment" else "/workspace"
            limit_arg = f"--limit {args.limit}" if args.limit else ""

            cmd = (
                "请依次执行以下 bash 命令，报告每步结果：\n\n"
                f"1. cd /workspace && unzip -o /mnt/session/uploads/builder.zip -d builder && "
                f"unzip -o /mnt/session/uploads/docs.zip -d docs && ls builder/kb/ && ls docs/\n\n"
                "2. cd /workspace/builder && pip install -r requirements.txt 2>&1 | tail -3\n\n"
                "3. 写 .env 配置文件：\n"
                f"cd /workspace/builder && printf 'LLM_PROTOCOL=openai\\n"
                f"LLM_BASE_URL={settings.llm_base_url}\\n"
                f"LLM_API_KEY={settings.llm_api_key}\\n"
                f"LLM_BUILDER_MODEL={settings.llm_model_for('builder')}\\n"
                f"LLM_ANALYST_MODEL={settings.llm_model_for('analyst')}\\n"
                f"OMA_REPO_PATH=/workspace\\n"
                f"KB_ROOT=./data\\n' > .env && echo '.env written'\n\n"
                f"4. cd /workspace/builder && python -m scripts.build --space {args.space} "
                f"--source {source_path} {limit_arg} --compile 2>&1 | tail -20\n\n"
                "报告第4步结果（claims/topics/conflicts 数量）。"
            )

            turn = run_turn(oma, session_id=sid, user_text=cmd, tool_handler=None, max_turns=15)
            print(f"\n[stop] {turn.stop_reason} | {turn.elapsed}s")
            print(f"\n[回答]\n{turn.text[:4000]}")
            if turn.error:
                print(f"[error] {turn.error}")

            # 6. 可选：编译后提问测试
            if args.ask:
                print(f"\n--- 编译后提问测试 ---")
                # 创建 Analyst Session 用文件挂载方案
                print("（请手动在 OMA 控制台用 kb-files-agent 创建会话，挂载编译产出的 JSON 文件）")

            print(f"\n{'='*55}")
            print(f"云端建库完成！")
            print(f"  Builder Agent: {args.agent_name} (ID: {aid})")
            print(f"  Session: {sid}")
            print(f"  编译产出在沙箱: /workspace/builder/data/{args.space}/snapshots/")
            print(f"{'='*55}")
            print(f"\n下一步：")
            print(f"  1. 在 OMA 控制台找到「{args.agent_name}」的会话")
            print(f"  2. 查看沙箱里 /workspace/builder/data/{args.space}/snapshots/ 的 JSON 文件")
            print(f"  3. 下载 JSON 文件，用 deploy_oma_files 上传给 Analyst Agent 做问答")
            print(f"  或：在同一沙箱内直接用 read 工具读取编译产出")

            return 0

    except OMAError as exc:
        print(f"[failed] OMAError: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"[failed] {exc!r}", file=sys.stderr)
        return 3
    finally:
        # 清理临时 zip
        for p in [builder_zip, docs_zip]:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
