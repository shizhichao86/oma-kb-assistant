"""config 单测：凭据检查、路径解析、脱敏、compiler 模型回退。"""
from __future__ import annotations

from kb.config import Settings


def test_has_credentials():
    assert Settings(oma_base_url="https://x", oma_api_key="k").has_credentials()
    assert not Settings(oma_base_url="", oma_api_key="k").has_credentials()
    assert not Settings(oma_base_url="https://x", oma_api_key="").has_credentials()


def test_compiler_model_fallback():
    s = Settings(oma_model_id="oma/kimi-k2.5")
    assert s.oma_compiler_model_id == "oma/kimi-k2.5"
    s2 = Settings(oma_model_id="oma/kimi-k2.5", oma_compiler_model_id="oma/deepseek-v4.1")
    assert s2.oma_compiler_model_id == "oma/deepseek-v4.1"


def test_redact():
    s = Settings(oma_api_key="sk-ant-1234567890")
    r = s.redact("sk-ant-1234567890")
    assert "1234567890" not in r
    assert s.redact("") == "<empty>"


def test_paths_relative_to_project(tmp_path, monkeypatch):
    s = Settings(oma_repo_path="../open-managed-agents", kb_root="./data")
    assert s.repo_path_abs.name == "open-managed-agents"
    assert s.kb_root_abs.name == "data"
    assert s.project_root.name == "oma-kb-assistant"


def test_absolute_paths_kept():
    s = Settings(oma_repo_path="/tmp/abs-repo")
    assert str(s.repo_path_abs) == "/tmp/abs-repo"
