from __future__ import annotations

import asyncio
from time import perf_counter, time
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from codex_wrapper.config import CodexSettings
from codex_wrapper.logging import configure_logging, logger
from codex_wrapper.models import ChatCompletionChoice, ChatCompletionMessage, ChatCompletionRequest, ChatCompletionResponse
from codex_wrapper.prompts import messages_to_prompt
from codex_wrapper.runner import CodexExecError, CodexRunner, extract_last_message_from_jsonl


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
        if request_body.stream:
            raise HTTPException(status_code=400, detail="streaming is not supported")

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

        settings.workspace_root.mkdir(parents=True, exist_ok=True)
        workspace_dir = settings.workspace_root / trace_id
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

        try:
            async with gate:
                result = await asyncio.to_thread(
                    runner.run,
                    prompt,
                    model=selected_model,
                    cwd=workspace_dir,
                    add_dirs=add_dirs,
                    trace_id=trace_id,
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
