"""配置加载：从 .env / 环境变量读取，绝不打印密钥。

路径不写死绝对路径；OMA_REPO_PATH / KB_ROOT 默认相对当前工作目录解析。
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field, model_validator


def _project_root() -> Path:
    # kb/config.py -> 上两级为项目根
    return Path(__file__).resolve().parent.parent


class Settings(BaseModel):
    oma_base_url: str = "https://oma.test.seewo.com"
    oma_api_key: str = ""
    oma_model_id: str = ""
    oma_compiler_model_id: str = ""

    oma_environment_id: str = ""
    oma_agent_id: str = ""
    oma_agent_version: str = ""

    oma_environment_name: str = "kb-assistant"
    oma_agent_name: str = "kb-smoke"

    oma_repo_path: str = "../open-managed-agents"
    kb_root: str = "./data"

    oma_request_timeout: int = 120
    oma_stream_timeout: int = 600
    oma_max_turns: int = 12

    # --- Local First LLM（当前主线；Builder 与 Analyst 共用，独立模型配置）---
    llm_protocol: str = "openai"  # openai（/v1/chat/completions）或 anthropic（/v1/messages）
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_builder_model: str = ""   # 离线编译用模型
    llm_analyst_model: str = ""   # 在线 Analyst Agent 用模型
    llm_request_timeout: int = 120
    llm_max_tool_rounds: int = 12

    # Beta 标识按实测部署；managed-agents-2026-04-01 为 OMA 当前合同
    beta_header: str = "managed-agents-2026-04-01"
    anthropic_version: str = "2023-06-01"

    @model_validator(mode="after")
    def _derive_compiler_model(self) -> "Settings":
        if not self.oma_compiler_model_id:
            self.oma_compiler_model_id = self.oma_model_id
        return self

    @property
    def project_root(self) -> Path:
        return _project_root()

    @property
    def repo_path_abs(self) -> Path:
        p = Path(self.oma_repo_path)
        return p if p.is_absolute() else (self.project_root / p).resolve()

    @property
    def kb_root_abs(self) -> Path:
        p = Path(self.kb_root)
        return p if p.is_absolute() else (self.project_root / p).resolve()

    def has_credentials(self) -> bool:
        return bool(self.oma_api_key) and bool(self.oma_base_url)

    def has_llm(self) -> bool:
        return bool(self.llm_api_key) and bool(self.llm_base_url) and bool(self.llm_builder_model or self.llm_analyst_model)

    def llm_model_for(self, role: str) -> str:
        """role: 'builder' 或 'analyst'；返回对应模型，缺省互回退。"""
        if role == "analyst":
            return self.llm_analyst_model or self.llm_builder_model
        return self.llm_builder_model or self.llm_analyst_model

    def redact(self, value: str) -> str:
        """脱敏：用于日志，避免泄露完整密钥。"""
        if not value:
            return "<empty>"
        if len(value) <= 8:
            return "***"
        return f"{value[:4]}…{value[-4:]}"


def _load_env() -> None:
    root = _project_root()
    # .env 优先，但不覆盖已存在的环境变量
    load_dotenv(dotenv_path=root / ".env", override=False)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    _load_env()
    fields = {
        "oma_base_url": os.getenv("OMA_BASE_URL", ""),
        "oma_api_key": os.getenv("OMA_API_KEY", ""),
        "oma_model_id": os.getenv("OMA_MODEL_ID", ""),
        "oma_compiler_model_id": os.getenv("OMA_COMPILER_MODEL_ID", ""),
        "oma_environment_id": os.getenv("OMA_ENVIRONMENT_ID", ""),
        "oma_agent_id": os.getenv("OMA_AGENT_ID", ""),
        "oma_agent_version": os.getenv("OMA_AGENT_VERSION", ""),
        "oma_environment_name": os.getenv("OMA_ENVIRONMENT_NAME", "kb-assistant"),
        "oma_agent_name": os.getenv("OMA_AGENT_NAME", "kb-smoke"),
        "oma_repo_path": os.getenv("OMA_REPO_PATH", "../open-managed-agents"),
        "kb_root": os.getenv("KB_ROOT", "./data"),
        "oma_request_timeout": int(os.getenv("OMA_REQUEST_TIMEOUT", "120")),
        "oma_stream_timeout": int(os.getenv("OMA_STREAM_TIMEOUT", "600")),
        "oma_max_turns": int(os.getenv("OMA_MAX_TURNS", "12")),
        "llm_protocol": os.getenv("LLM_PROTOCOL", "openai"),
        "llm_base_url": os.getenv("LLM_BASE_URL", ""),
        "llm_api_key": os.getenv("LLM_API_KEY", ""),
        "llm_builder_model": os.getenv("LLM_BUILDER_MODEL", ""),
        "llm_analyst_model": os.getenv("LLM_ANALYST_MODEL", ""),
        "llm_request_timeout": int(os.getenv("LLM_REQUEST_TIMEOUT", "120")),
        "llm_max_tool_rounds": int(os.getenv("LLM_MAX_TOOL_ROUNDS", "12")),
    }
    return Settings(**fields)
