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


def format_continue_prompt(prompt: str) -> str:
    text = prompt.strip()
    if not text:
        text = "continue"
    lowered = text.lower()
    if lowered.startswith(("user:", "assistant:", "system:", "tool:")):
        return text
    return f"User: {text}"


def assess_completion(content: str) -> tuple[bool, str]:
    if not content:
        return False, "empty"
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if not lines:
        return False, "empty"
    last_line = lines[-1]
    last_token = last_line.rstrip(".!").strip()
    if last_token.upper() == "DONE":
        return True, "done_token"
    first_line = lines[0].lower()
    if first_line.startswith(
        (
            "let me",
            "now let me",
            "i will",
            "i'll",
            "i need to",
            "i am going to",
            "i'm going to",
            "next i will",
            "next i'll",
        )
    ):
        return False, "preamble"
    if "<tool_call>" in content:
        return False, "tool_call"
    if last_line.endswith(":"):
        return False, "trailing_colon"
    if last_line.endswith("..."):
        return False, "ellipsis"
    return True, "heuristic_ok"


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
        auto_continue = exec_options.auto_continue
        if auto_continue is None:
            auto_continue = settings.codex_auto_continue
        max_continuations = exec_options.max_continuations
        if max_continuations is None:
            max_continuations = settings.codex_max_continuations
        if max_continuations < 0:
            raise HTTPException(status_code=400, detail="codex.max_continuations must be >= 0")
        if auto_continue and not session_id:
            raise HTTPException(status_code=400, detail="codex.auto_continue requires codex.session_id")
        continue_prompt = format_continue_prompt(settings.codex_continue_prompt)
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
                    attempts = 0
                    allowed_attempts = 1 + max_continuations if auto_continue else 1
                    done_reason = "unknown"
                    complete = False
                    content = ""

                    try:
                        while True:
                            attempts += 1
                            run_prompt = prompt if attempts == 1 else continue_prompt
                            if attempts > 1:
                                loop.call_soon_threadsafe(
                                    queue.put_nowait,
                                    {
                                        "event": "log",
                                        "data": {
                                            "trace_id": trace_id,
                                            "stream": "server",
                                            "line": f"auto-continue attempt {attempts}/{allowed_attempts}",
                                        },
                                    },
                                )
                            result = runner.run(
                                run_prompt,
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
                            complete, done_reason = assess_completion(content)
                            if complete or attempts >= allowed_attempts:
                                loop.call_soon_threadsafe(
                                    queue.put_nowait,
                                    {
                                        "event": "done",
                                        "data": {
                                            "trace_id": trace_id,
                                            "returncode": result.returncode,
                                            "content": content,
                                            "complete": complete,
                                            "done_reason": done_reason,
                                            "attempts": attempts,
                                            "max_continuations": max_continuations,
                                            "auto_continue": auto_continue,
                                            "session_id": session_id,
                                        },
                                    },
                                )
                                break
                            loop.call_soon_threadsafe(
                                queue.put_nowait,
                                {
                                    "event": "log",
                                    "data": {
                                        "trace_id": trace_id,
                                        "stream": "server",
                                        "line": f"auto-continue: incomplete ({done_reason})",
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
                attempts = 0
                allowed_attempts = 1 + max_continuations if auto_continue else 1
                complete = False
                done_reason = "unknown"
                content = ""
                result = None
                while True:
                    attempts += 1
                    run_prompt = prompt if attempts == 1 else continue_prompt
                    result = await asyncio.to_thread(
                        runner.run,
                        run_prompt,
                        model=selected_model,
                        cwd=workspace_dir,
                        add_dirs=add_dirs,
                        trace_id=trace_id,
                        session_id=session_id,
                        dangerously_bypass_approvals_and_sandbox=exec_options.dangerously_bypass_approvals_and_sandbox,
                        skip_git_repo_check=exec_options.skip_git_repo_check,
                    )
                    content = result.stdout.strip()
                    if settings.codex_json_output:
                        parsed = extract_last_message_from_jsonl(result.stdout)
                        if parsed is not None:
                            content = parsed.strip()
                        else:
                            log.warning("codex json output parse failed; returning raw stdout")
                    complete, done_reason = assess_completion(content)
                    if complete or attempts >= allowed_attempts:
                        break
                    log.debug(
                        "auto-continue: incomplete reason={reason} attempt={attempt}/{allowed}",
                        reason=done_reason,
                        attempt=attempts,
                        allowed=allowed_attempts,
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

        finish_reason = "stop" if complete else "partial"
        log.info(
            "codex exec complete complete={complete} reason={reason} attempts={attempts}",
            complete=complete,
            reason=done_reason,
            attempts=attempts,
        )

        return ChatCompletionResponse(
            id=f"chatcmpl_{uuid4().hex}",
            created=int(time()),
            model=response_model,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionMessage(content=content),
                    finish_reason=finish_reason,
                )
            ],
        )

    return app


app = create_app()
