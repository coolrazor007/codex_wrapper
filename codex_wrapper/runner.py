from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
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


def extract_last_message_from_jsonl(jsonl: str) -> str | None:
    message_item_types = {"agent_message", "assistant_message", "assistant"}
    message_parts: dict[str, list[str]] = {}
    last_message = None

    for line in jsonl.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        item = event.get("item")
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type not in message_item_types:
            continue
        text = item.get("text")
        if isinstance(text, str):
            last_message = text
            continue
        if event.get("type") == "item.delta":
            delta = event.get("delta")
            if isinstance(delta, dict):
                delta_text = delta.get("text") or delta.get("content")
                if isinstance(delta_text, str):
                    item_id = item.get("id") or "_"
                    message_parts.setdefault(item_id, []).append(delta_text)
                    last_message = "".join(message_parts[item_id])
    return last_message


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
        session_id: str | None = None,
        dangerously_bypass_approvals_and_sandbox: bool | None = None,
        skip_git_repo_check: bool | None = None,
        on_output: Callable[[str, str], None] | None = None,
    ) -> ExecResult:
        log = logger.bind(trace_id=trace_id) if trace_id else logger
        prompt_chars = len(prompt)
        command = [self.settings.codex_bin, "exec"]

        if session_id:
            command.append("resume")

        selected_model = model or self.settings.codex_model
        if selected_model:
            command.extend(["--model", selected_model])

        if self.settings.codex_full_auto:
            command.append("--full-auto")

        if self.settings.codex_sandbox:
            command.extend(["--sandbox", self.settings.codex_sandbox])

        json_output = self.settings.codex_json_output
        if json_output:
            command.append("--json")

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

        if dangerously_bypass_approvals_and_sandbox:
            command.append("--dangerously-bypass-approvals-and-sandbox")

        should_skip_git_check = (
            self.settings.codex_skip_git_check if skip_git_repo_check is None else skip_git_repo_check
        )
        if should_skip_git_check:
            command.append("--skip-git-repo-check")

        if add_dirs and not session_id:
            for path in add_dirs:
                command.extend(["--add-dir", str(path)])

        if session_id:
            command.append(session_id)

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
        if "OPENAI_API_KEY" not in env_vars and "CODEX_API_KEY" not in env_vars:
            env_vars["OPENAI_API_KEY"] = "codex-wrapper-placeholder"

        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        raw_stdout = json_output
        log_stdout = self.settings.codex_log_stdout and not raw_stdout
        log_stderr = self.settings.codex_log_stderr

        def drain_stream(stream, sink: list[str], stream_name: str, log_enabled: bool, raw_enabled: bool) -> None:
            for line in iter(stream.readline, ""):
                sink.append(line)
                if on_output:
                    on_output(stream_name, line)
                if raw_enabled:
                    sys.stdout.write(line)
                    sys.stdout.flush()
                elif log_enabled:
                    log.debug("codex exec {stream} {line}", stream=stream_name, line=line.rstrip("\r\n"))
            stream.close()

        start = perf_counter()
        process = subprocess.Popen(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env_vars,
            bufsize=1,
            cwd=str(cwd) if cwd else None,
        )
        threads: list[threading.Thread] = []
        if process.stdout:
            thread = threading.Thread(
                target=drain_stream,
                args=(process.stdout, stdout_lines, "stdout", log_stdout, raw_stdout),
                daemon=True,
            )
            thread.start()
            threads.append(thread)
        if process.stderr:
            thread = threading.Thread(
                target=drain_stream,
                args=(process.stderr, stderr_lines, "stderr", log_stderr, False),
                daemon=True,
            )
            thread.start()
            threads.append(thread)

        try:
            process.wait(timeout=self.settings.codex_timeout_s)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.wait(timeout=5)
            for thread in threads:
                thread.join(timeout=1)
            duration_ms = (perf_counter() - start) * 1000
            result = ExecResult(
                stdout="".join(stdout_lines),
                stderr="".join(stderr_lines),
                returncode=process.returncode if process.returncode is not None else -9,
                command=command,
            )
            log.error(
                "codex exec timed out duration_ms={duration_ms:.2f}",
                duration_ms=duration_ms,
            )
            raise CodexExecError("codex exec timed out", result) from exc

        for thread in threads:
            thread.join()
        duration_ms = (perf_counter() - start) * 1000
        result = ExecResult(
            stdout="".join(stdout_lines),
            stderr="".join(stderr_lines),
            returncode=process.returncode if process.returncode is not None else 0,
            command=command,
        )
        log.debug(
            "codex exec finished rc={rc} stdout_chars={stdout_chars} stderr_chars={stderr_chars} duration_ms={duration_ms:.2f}",
            rc=result.returncode,
            stdout_chars=len(result.stdout),
            stderr_chars=len(result.stderr),
            duration_ms=duration_ms,
        )
        if result.returncode != 0:
            raise CodexExecError("codex exec failed", result)
        return result
