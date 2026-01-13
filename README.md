# Codex Wrapper

A Python wrapper around the Codex CLI with an OpenAI-compatible `/v1/chat/completions` endpoint.

## What this repo provides

- A local Python API to run `codex exec` non-interactively.
- A FastAPI server that exposes `/v1/chat/completions`.
- A Docker container that bundles Codex CLI + the API server.

## Quick start (library)

```bash
pip install -e .
```

```python
from codex_wrapper import CodexClient
from codex_wrapper.models import ChatMessage

client = CodexClient()
response = client.chat_completions(
    [ChatMessage(role="user", content="Summarize the repository.")],
    model="gpt-5.1-codex",
)
print(response.choices[0].message.content)
```

## Quick start (server)

```bash
uvicorn codex_wrapper.server:app --host 0.0.0.0 --port 8000
```

```bash
curl http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"gpt-5.1-codex","messages":[{"role":"user","content":"Explain this repo."}]}'
```

### Request-level Codex options

You can pass a `codex` object to control `codex exec` flags and workspace selection:

```bash
curl http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "messages":[{"role":"user","content":"Please continue where you left off."}],
    "codex":{
      "session_id":"019bb479-2e64-7923-be9a-3c29242a3055",
      "dangerously_bypass_approvals_and_sandbox":true,
      "skip_git_repo_check":true,
      "workspace":"project-alpha"
    }
  }'
```

`workspace` is resolved under `CODEX_WRAPPER_WORKSPACE_ROOT` (absolute paths are allowed if they remain inside the root).
`session_id` resumes a specific session and requires `workspace`; `--last` is not used to avoid cross-project resumes.
`stream_logs` enables SSE streaming of Codex logs while it runs (if `stream=true` is set and `codex.stream_logs` is omitted, it maps to this behavior; it does not stream model tokens).
`auto_continue` retries the session with a `continue` prompt until the response looks complete (or `max_continuations` is reached); it requires `session_id` and uses `CODEX_WRAPPER_CODEX_CONTINUE_PROMPT`.
`max_continuations` controls how many additional retries are attempted when `auto_continue` is enabled.

Example (SSE logs to curl):

```bash
curl -N http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "stream": true,
    "messages":[{"role":"user","content":"Explain this repo."}],
    "codex":{
      "workspace":"project-alpha",
      "stream_logs":true
    }
  }'
```

## Docker

```bash
docker build -t codex-wrapper .

docker run --rm -p 7080:8000 \
  -e CODEX_WRAPPER_CODEX_MODEL=gpt-5.1-codex \
  -e CODEX_WRAPPER_OPENAI_BASE_URL=http://host.docker.internal:8001/v1 \
  codex-wrapper
```

Or use docker compose:

```bash
docker compose up --build
```

Compose reads `CODEX_WRAPPER_PORT` from `.env` to set the host port (default 7080).

Compose smoke test:

```bash
docker compose up -d --build
curl http://localhost:7080/health
curl http://localhost:7080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"Say hi in one sentence."}]}'
```

## Local vs Docker workspaces

The container expects `/workspaces` and `/shared`, so keep `CODEX_WRAPPER_WORKSPACE_ROOT` and
`CODEX_WRAPPER_SHARED_WORKSPACE` out of `.env`. For local runs, export them in your shell:

```bash
export CODEX_WRAPPER_WORKSPACE_ROOT=/absolute/path/to/.workspaces
export CODEX_WRAPPER_SHARED_WORKSPACE=/absolute/path/to/.shared
```

## Environment variables

All configuration is environment-driven. Settings are read with the `CODEX_WRAPPER_` prefix.

- `CODEX_WRAPPER_CODEX_BIN` (default: `codex`)
- `CODEX_WRAPPER_CODEX_MODEL` (default: unset)
- `CODEX_WRAPPER_CODEX_API_KEY` (forwarded as `CODEX_API_KEY` to Codex CLI)
- `CODEX_WRAPPER_OPENAI_BASE_URL` (forwarded as `OPENAI_BASE_URL` to Codex CLI)
- `CODEX_WRAPPER_OPENAI_WIRE_API` (set to `chat` for chat-only endpoints)
- `CODEX_WRAPPER_CODEX_FULL_AUTO` (default: `false`)
- `CODEX_WRAPPER_CODEX_SANDBOX` (default: unset)
- `CODEX_WRAPPER_CODEX_SKIP_GIT_CHECK` (default: `true`)
- `CODEX_WRAPPER_CODEX_TIMEOUT_S` (default: `900`)
- `CODEX_WRAPPER_CODEX_LOG_STDOUT` (default: `false`)
- `CODEX_WRAPPER_CODEX_LOG_STDERR` (default: `false`)
- `CODEX_WRAPPER_CODEX_JSON_OUTPUT` (default: `false`)
- `CODEX_WRAPPER_CODEX_AUTO_CONTINUE` (default: `false`)
- `CODEX_WRAPPER_CODEX_MAX_CONTINUATIONS` (default: `5`)
- `CODEX_WRAPPER_CODEX_CONTINUE_PROMPT` (default: `continue`)
- `CODEX_WRAPPER_WORKSPACE_ROOT` (default: `/workspaces`)
- `CODEX_WRAPPER_SHARED_WORKSPACE` (default: `/shared`)
- `CODEX_WRAPPER_MAX_CONCURRENCY` (default: `1`)
- `CODEX_WRAPPER_LOG_LEVEL` (default: `INFO`)
- `CODEX_WRAPPER_LOG_JSON` (default: `false`)

## Behavior notes

- Only `/v1/chat/completions` is implemented.
- Only text message content is supported.
- Each request gets its own workspace under `WORKSPACE_ROOT/<trace_id>` unless `codex.workspace` is provided.
- Resume support uses `codex.session_id` + `codex.workspace` (no `--last`).
- The shared workspace is exposed via `--add-dir` when configured.
- When `CODEX_WRAPPER_CODEX_JSON_OUTPUT=true`, Codex emits JSONL events on stdout and the wrapper extracts the final assistant message from the stream.
- For non-stream responses, `finish_reason` is `stop` if the output looks complete or `partial` when the wrapper expects a continuation.
- For SSE, the `done` event includes `complete`, `done_reason`, `attempts`, `max_continuations`, `auto_continue`, and `session_id`; a final `DONE` line is treated as complete.
- The server is single-flight (`MAX_CONCURRENCY=1`) for now.

## TODO

- Add auth for the container endpoint.
- Add concurrency controls beyond single-flight.
- Add token streaming support for `/v1/chat/completions` (SSE log streaming already exists).
