from __future__ import annotations

import asyncio
import json
from pathlib import Path
from time import perf_counter, time
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from codex_wrapper.config import CodexSettings
from codex_wrapper.logging import configure_logging, logger
from codex_wrapper.models import (
    ChatCompletionChoice,
    ChatCompletionMessage,
    ChatCompletionRequest,
    ChatCompletionResponse,
    CodexExecOptions,
)
from codex_wrapper.prompts import messages_to_prompt
from codex_wrapper.runner import CodexExecError, CodexRunner, extract_last_message_from_jsonl


def resolve_workspace_dir(workspace_root: Path, trace_id: str, workspace: str | None) -> Path:
    workspace_value = workspace.strip() if isinstance(workspace, str) else ""
    if not workspace_value:
        return workspace_root / trace_id

    requested = Path(workspace_value)
    if not requested.is_absolute():
        requested = workspace_root / requested

    root_resolved = workspace_root.resolve(strict=False)
    requested_resolved = requested.resolve(strict=False)
    if not requested_resolved.is_relative_to(root_resolved):
        raise HTTPException(status_code=400, detail="workspace must be under CODEX_WRAPPER_WORKSPACE_ROOT")
    return requested


def format_sse(event: str, data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=True)
    return f"event: {event}\ndata: {payload}\n\n"


def create_app(settings: CodexSettings | None = None) -> FastAPI:
    settings = settings or CodexSettings()
    configure_logging(settings.log_level, settings.log_json)

    app = FastAPI(title="Codex Wrapper", version="0.1.0")
    runner = CodexRunner(settings)

    if settings.max_concurrency <= 1:
        gate: asyncio.Lock | asyncio.Semaphore = asyncio.Lock()
    else:
        gate = asyncio.Semaphore(settings.max_concurrency)

    @app.middleware("http")
    async def add_trace_id(request: Request, call_next):
        trace_id = request.headers.get("X-Request-Id") or uuid4().hex
        request.state.trace_id = trace_id
        log = logger.bind(trace_id=trace_id)
        start = perf_counter()
        client_host = request.client.host if request.client else "unknown"
        log.debug(
            "request start method={method} path={path} client={client}",
            method=request.method,
            path=request.url.path,
            client=client_host,
        )
        response = await call_next(request)
        duration_ms = (perf_counter() - start) * 1000
        response.headers["X-Request-Id"] = trace_id
        log.debug(
            "request complete method={method} path={path} status={status} duration_ms={duration_ms:.2f}",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=duration_ms,
        )
        return response

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/chat/completions", response_model=ChatCompletionResponse)
    async def chat_completions(request_body: ChatCompletionRequest, request: Request):
        trace_id = request.state.trace_id
        log = logger.bind(trace_id=trace_id)

        try:
            prompt = messages_to_prompt(request_body.messages)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        selected_model = request_body.model or settings.codex_model
        response_model = selected_model or "codex"
        log.debug(
            "chat request parsed messages={messages} prompt_chars={prompt_chars} model_override={model_override}",
            messages=len(request_body.messages),
            prompt_chars=len(prompt),
            model_override=request_body.model,
        )

        exec_options = request_body.codex or CodexExecOptions()
        if request_body.stream and exec_options.stream_logs is False:
            raise HTTPException(status_code=400, detail="stream=true conflicts with codex.stream_logs=false")
        session_id = exec_options.session_id.strip() if exec_options.session_id else None
        if exec_options.session_id is not None and not session_id:
            raise HTTPException(status_code=400, detail="codex.session_id must be a non-empty string")
        workspace_value = exec_options.workspace.strip() if exec_options.workspace else ""
        if session_id and not workspace_value:
            raise HTTPException(status_code=400, detail="codex.workspace is required when codex.session_id is set")
        stream_logs = exec_options.stream_logs
        if stream_logs is None:
            stream_logs = bool(request_body.stream)
            if request_body.stream:
                log.debug("stream=true mapped to codex.stream_logs for SSE")
        settings.workspace_root.mkdir(parents=True, exist_ok=True)
        workspace_dir = resolve_workspace_dir(settings.workspace_root, trace_id, exec_options.workspace)
        workspace_dir.mkdir(parents=True, exist_ok=True)

        add_dirs = []
        if settings.shared_workspace:
            settings.shared_workspace.mkdir(parents=True, exist_ok=True)
            add_dirs.append(settings.shared_workspace)
        log.debug(
            "workspace ready root={root} workspace={workspace} shared={shared}",
            root=str(settings.workspace_root),
            workspace=str(workspace_dir),
            shared=str(settings.shared_workspace) if settings.shared_workspace else None,
        )

        log.info(
            "codex exec start model={model} workspace={workspace}",
            model=response_model,
            workspace=str(workspace_dir),
        )

        if stream_logs:
            async def event_stream():
                queue: asyncio.Queue[dict] = asyncio.Queue()
                loop = asyncio.get_running_loop()

                await queue.put(
                    {
                        "event": "start",
                        "data": {
                            "trace_id": trace_id,
                            "workspace": str(workspace_dir),
                            "model": response_model,
                        },
                    }
                )

                def on_output(stream_name: str, line: str) -> None:
                    payload = {
                        "trace_id": trace_id,
                        "stream": stream_name,
                        "line": line.rstrip("\r\n"),
                    }
                    loop.call_soon_threadsafe(queue.put_nowait, {"event": "log", "data": payload})

                def run_sync() -> None:
                    try:
                        result = runner.run(
                            prompt,
                            model=selected_model,
                            cwd=workspace_dir,
                            add_dirs=add_dirs,
                            trace_id=trace_id,
                            session_id=session_id,
                            dangerously_bypass_approvals_and_sandbox=exec_options.dangerously_bypass_approvals_and_sandbox,
                            skip_git_repo_check=exec_options.skip_git_repo_check,
                            on_output=on_output,
                        )
                        content = result.stdout.strip()
                        if settings.codex_json_output:
                            parsed = extract_last_message_from_jsonl(result.stdout)
                            if parsed is not None:
                                content = parsed.strip()
                            else:
                                log.warning("codex json output parse failed; returning raw stdout")
                        loop.call_soon_threadsafe(
                            queue.put_nowait,
                            {
                                "event": "done",
                                "data": {
                                    "trace_id": trace_id,
                                    "returncode": result.returncode,
                                    "content": content,
                                },
                            },
                        )
                    except CodexExecError as exc:
                        loop.call_soon_threadsafe(
                            queue.put_nowait,
                            {
                                "event": "error",
                                "data": {
                                    "trace_id": trace_id,
                                    "returncode": exc.result.returncode,
                                    "message": "codex exec failed",
                                },
                            },
                        )
                    finally:
                        loop.call_soon_threadsafe(queue.put_nowait, {"event": "eof", "data": {}})

                async def run_with_gate():
                    async with gate:
                        await asyncio.to_thread(run_sync)

                task = asyncio.create_task(run_with_gate())

                try:
                    while True:
                        item = await queue.get()
                        if item["event"] == "eof":
                            break
                        yield format_sse(item["event"], item["data"])
                finally:
                    if task.done():
                        await task

            return StreamingResponse(
                event_stream(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",
                },
            )

        try:
            async with gate:
                result = await asyncio.to_thread(
                    runner.run,
                    prompt,
                    model=selected_model,
                    cwd=workspace_dir,
                    add_dirs=add_dirs,
                    trace_id=trace_id,
                    session_id=session_id,
                    dangerously_bypass_approvals_and_sandbox=exec_options.dangerously_bypass_approvals_and_sandbox,
                    skip_git_repo_check=exec_options.skip_git_repo_check,
                )
        except CodexExecError as exc:
            log.error("codex exec failed rc={rc} stderr={stderr}", rc=exc.result.returncode, stderr=exc.result.stderr)
            return JSONResponse(
                status_code=500,
                content={
                    "error": {
                        "message": "codex exec failed",
                        "type": "codex_exec_error",
                        "trace_id": trace_id,
                    }
                },
            )

        content = result.stdout.strip()
        if settings.codex_json_output:
            parsed = extract_last_message_from_jsonl(result.stdout)
            if parsed is not None:
                content = parsed.strip()
            else:
                log.warning("codex json output parse failed; returning raw stdout")
        log.info("codex exec complete")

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

    return app


app = create_app()
