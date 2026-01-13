from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class CodexSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CODEX_WRAPPER_", extra="ignore")

    codex_bin: str = "codex"
    codex_model: str | None = None
    codex_api_key: str | None = None
    openai_base_url: str | None = None
    openai_wire_api: str | None = None
    codex_full_auto: bool = False
    codex_sandbox: str | None = None
    codex_skip_git_check: bool = True
    codex_timeout_s: int = 900
    codex_log_stdout: bool = False
    codex_log_stderr: bool = False
    codex_json_output: bool = False
    codex_auto_continue: bool = False
    codex_max_continuations: int = 5
    codex_continue_prompt: str = "continue"

    workspace_root: Path = Field(default_factory=lambda: Path("/workspaces"))
    shared_workspace: Path | None = Field(default_factory=lambda: Path("/shared"))

    max_concurrency: int = 1
    log_level: str = "INFO"
    log_json: bool = False
