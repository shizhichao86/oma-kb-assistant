"""在 OMA 沙箱里运行我们的编译脚本（云端建库）。"""
import sys
sys.path.insert(0, ".")

from kb.config import get_settings
from kb.oma_client import OMAClient
from kb.session_loop import run_turn

s = get_settings()
K = "sk-c650ea57a6b198f59f86b85c12a86bdd5408e157a6bfdad1"

ENV_LINES = [
    "LLM_PROTOCOL=openai",
    "LLM_BASE_URL=https://narrows-gateway.test.seewo.com",
    f"LLM_API_KEY={K}",
    "LLM_BUILDER_MODEL=deepseek-v4.1-flash",
    "LLM_ANALYST_MODEL=deepseek-v4.1-flash",
    "OMA_REPO_PATH=/workspace",
    "KB_ROOT=./data",
]
ENV_CONTENT = "\\n".join(ENV_LINES) + "\\n"

cmd = (
    f"cd /workspace/builder && printf '{ENV_CONTENT}' > .env && "
    "python -m scripts.build --space oma-docs --source /workspace/docs --limit 5 --compile 2>&1 | tail -20"
)

with OMAClient(s) as oma:
    turn = run_turn(
        oma,
        session_id="sesn_n0QeOfRAshHOpaJrkdPlMKxJ",
        user_text=f"请执行以下 bash 命令并报告输出：\n{cmd}",
        tool_handler=None,
        max_turns=15,
    )
    print(f"[stop] {turn.stop_reason} | {turn.elapsed}s")
    print(turn.text[:4000])
    if turn.error:
        print(f"[err] {turn.error}")
