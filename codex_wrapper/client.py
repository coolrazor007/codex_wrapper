from __future__ import annotations

from pathlib import Path
from time import time
from uuid import uuid4

import httpx

from codex_wrapper.config import CodexSettings
from codex_wrapper.models import ChatCompletionChoice, ChatCompletionMessage, ChatCompletionRequest, ChatCompletionResponse, ChatMessage
from codex_wrapper.prompts import messages_to_prompt
from codex_wrapper.runner import CodexRunner, extract_last_message_from_jsonl


class CodexClient:
    def __init__(self, settings: CodexSettings | None = None) -> None:
        self.settings = settings or CodexSettings()
        self.runner = CodexRunner(self.settings)

    def chat_completions(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        cwd: Path | None = None,
        add_dirs: list[Path] | None = None,
        session_id: str | None = None,
        dangerously_bypass_approvals_and_sandbox: bool | None = None,
        skip_git_repo_check: bool | None = None,
    ) -> ChatCompletionResponse:
        prompt = messages_to_prompt(messages)
        result = self.runner.run(
            prompt,
            model=model,
            cwd=cwd,
            add_dirs=add_dirs,
            session_id=session_id,
            dangerously_bypass_approvals_and_sandbox=dangerously_bypass_approvals_and_sandbox,
            skip_git_repo_check=skip_git_repo_check,
        )
        content = result.stdout.strip()
        if self.settings.codex_json_output:
            parsed = extract_last_message_from_jsonl(result.stdout)
            if parsed is not None:
                content = parsed.strip()
        response_model = model or self.settings.codex_model or "codex"
        return ChatCompletionResponse(
            id=f"chatcmpl_{uuid4().hex}",
            created=int(time()),
            model=response_model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionMessage(content=content),
                )
            ],
        )


class CodexApiClient:
    def __init__(self, base_url: str, timeout_s: float = 60.0) -> None:
        self.client = httpx.Client(base_url=base_url, timeout=timeout_s)

    def chat_completions(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        response = self.client.post(
            "/v1/chat/completions",
            json=request.model_dump(exclude_none=True),
        )
        response.raise_for_status()
        return ChatCompletionResponse.model_validate(response.json())

    def close(self) -> None:
        self.client.close()
