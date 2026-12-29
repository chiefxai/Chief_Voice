"""Cloud Run Functions entry point for programmatic telephony callbacks.

The function framework is synchronous, while the platform API is ASGI. Keep a
single event loop and app lifespan per function instance, then adapt each HTTP
invocation into the existing FastAPI application without duplicating routes.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from concurrent.futures import Future

import functions_framework
import httpx
from flask import Response

from voice_platform.app import app


_loop = asyncio.new_event_loop()
_loop_ready = threading.Event()
_logger = logging.getLogger("voice.programmatic.function")


def _run_loop() -> None:
    asyncio.set_event_loop(_loop)
    _loop_ready.set()
    _loop.run_forever()


_loop_thread = threading.Thread(target=_run_loop, name="programmatic-asgi-loop", daemon=True)
_loop_thread.start()
if not _loop_ready.wait(timeout=10):
    raise RuntimeError("Programmatic function event loop did not start")


async def _start_app() -> None:
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    app.state.function_lifespan = lifespan


asyncio.run_coroutine_threadsafe(_start_app(), _loop).result(timeout=180)


async def _dispatch(method: str, url: str, headers: list[tuple[str, str]], body: bytes) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://function.local") as client:
        return await client.request(method, url, headers=headers, content=body)


@functions_framework.http
def programmatic_handler(request):
    """Forward HTTP requests to the existing programmatic FastAPI role."""
    started = time.perf_counter()
    path = request.full_path
    if path.endswith("?"):
        path = path[:-1]
    headers = [(key, value) for key, value in request.headers.items() if key.lower() != "host"]
    body = request.get_data(cache=True)
    future: Future = asyncio.run_coroutine_threadsafe(
        _dispatch(request.method, path, headers, body), _loop,
    )
    try:
        upstream = future.result(timeout=3600)
    except Exception:
        _logger.exception("programmatic_function_request_failed path=%s", request.path)
        raise
    _logger.info(
        "programmatic_function_request_completed path=%s status=%s duration_ms=%d",
        request.path, upstream.status_code, round((time.perf_counter() - started) * 1000),
    )
    response_headers = [
        (key, value) for key, value in upstream.headers.multi_items()
        if key.lower() not in {"content-length", "transfer-encoding", "connection"}
    ]
    return Response(upstream.content, status=upstream.status_code, headers=response_headers)
