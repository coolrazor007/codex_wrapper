from __future__ import annotations

import os
import subprocess
from time import perf_counter
from dataclasses import dataclass
from pathlib import Path

from codex_wrapper.config import CodexSettings
from codex_wrapper.logging import logger


@dataclass
class ExecResult:
    stdout: str
    stderr: str
    returncode: int
    command: list[str]


class CodexExecError(RuntimeError):
    def __init__(self, message: str, result: ExecResult) -> None:
        super().__init__(message)
        self.result = result


class CodexRunner:
    def __init__(self, settings: CodexSettings) -> None:
        self.settings = settings

    def run(
        self,
        prompt: str,
        *,
        model: str | None = None,
        cwd: Path | None = None,
        add_dirs: list[Path] | None = None,
        env: dict[str, str] | None = None,
        trace_id: str | None = None,
    ) -> ExecResult:
        log = logger.bind(trace_id=trace_id) if trace_id else logger
        prompt_chars = len(prompt)
        command = [self.settings.codex_bin, "exec"]

        selected_model = model or self.settings.codex_model
        if selected_model:
            command.extend(["--model", selected_model])

        if self.settings.codex_full_auto:
            command.append("--full-auto")

        if self.settings.codex_sandbox:
            command.extend(["--sandbox", self.settings.codex_sandbox])

        if self.settings.openai_wire_api:
            provider_id = "codex-wrapper-openai"
            base_url = self.settings.openai_base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1"
            command.extend(["--config", f'model_provider="{provider_id}"'])
            command.extend(["--config", f'model_providers.{provider_id}.name="CodexWrapperOpenAI"'])
            command.extend(["--config", f'model_providers.{provider_id}.base_url="{base_url}"'])
            command.extend(
                ["--config", f'model_providers.{provider_id}.wire_api="{self.settings.openai_wire_api}"']
            )

            env_key = None
            if os.environ.get("OPENAI_API_KEY"):
                env_key = "OPENAI_API_KEY"
            elif self.settings.codex_api_key:
                env_key = "CODEX_API_KEY"

            if env_key:
                command.extend(["--config", f'model_providers.{provider_id}.env_key="{env_key}"'])

        if self.settings.codex_skip_git_check:
            command.append("--skip-git-repo-check")

        if cwd:
            command.extend(["--cd", str(cwd)])

        if add_dirs:
            for path in add_dirs:
                command.extend(["--add-dir", str(path)])

        command.append(prompt)
        log.debug(
            "codex exec prepared prompt_chars={prompt_chars} cwd={cwd} add_dirs={add_dirs} command={command}",
            prompt_chars=prompt_chars,
            cwd=str(cwd) if cwd else None,
            add_dirs=[str(path) for path in add_dirs] if add_dirs else None,
            command=command,
        )

        env_vars = os.environ.copy()
        if self.settings.codex_api_key:
            env_vars["CODEX_API_KEY"] = self.settings.codex_api_key
        if self.settings.openai_base_url:
            env_vars["OPENAI_BASE_URL"] = self.settings.openai_base_url
        if env:
            env_vars.update(env)

        start = perf_counter()
        completed = subprocess.run(
            command,
            text=True,
            capture_output=True,
            env=env_vars,
            timeout=self.settings.codex_timeout_s,
        )
        duration_ms = (perf_counter() - start) * 1000
        result = ExecResult(
            stdout=completed.stdout,
            stderr=completed.stderr,
            returncode=completed.returncode,
            command=command,
        )
        log.debug(
            "codex exec finished rc={rc} stdout_chars={stdout_chars} stderr_chars={stderr_chars} duration_ms={duration_ms:.2f}",
            rc=result.returncode,
            stdout_chars=len(result.stdout),
            stderr_chars=len(result.stderr),
            duration_ms=duration_ms,
        )
        if completed.returncode != 0:
            raise CodexExecError("codex exec failed", result)
        return result
