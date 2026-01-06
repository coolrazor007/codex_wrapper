from __future__ import annotations

from codex_wrapper.models import ChatMessage, ContentPartText


def extract_text(message: ChatMessage) -> str:
    if isinstance(message.content, str):
        return message.content

    parts: list[str] = []
    for part in message.content:
        if not isinstance(part, ContentPartText):
            raise ValueError("Only text content parts are supported")
        parts.append(part.text)
    return "".join(parts)


def messages_to_prompt(messages: list[ChatMessage]) -> str:
    prompt_lines: list[str] = []
    for message in messages:
        role = message.role.capitalize()
        content = extract_text(message).strip()
        prompt_lines.append(f"{role}: {content}")
    return "\n\n".join(prompt_lines).strip()
