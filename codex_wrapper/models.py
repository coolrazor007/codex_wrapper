from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ContentPartText(BaseModel):
    type: Literal["text"]
    text: str


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[ContentPartText]
    name: str | None = None


class CodexExecOptions(BaseModel):
    session_id: str | None = None
    stream_logs: bool | None = None
    auto_continue: bool | None = None
    max_continuations: int | None = None
    dangerously_bypass_approvals_and_sandbox: bool | None = None
    skip_git_repo_check: bool | None = None
    workspace: str | None = None


class ChatCompletionRequest(BaseModel):
    model: str | None = None
    messages: list[ChatMessage]
    stream: bool | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    user: str | None = None
    metadata: dict[str, str] | None = None
    codex: CodexExecOptions | None = None


class ChatCompletionMessage(BaseModel):
    role: Literal["assistant"] = "assistant"
    content: str


class ChatCompletionChoice(BaseModel):
    index: int
    message: ChatCompletionMessage
    finish_reason: str | None = "stop"


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ChatCompletionResponse(BaseModel):
    id: str
    object: Literal["chat.completion"] = "chat.completion"
    created: int
    model: str
    choices: list[ChatCompletionChoice]
    usage: Usage = Field(default_factory=Usage)
