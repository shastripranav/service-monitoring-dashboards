from __future__ import annotations

import asyncio
import functools
import inspect
import time
from contextlib import contextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .llm_metrics import LLMMetrics
    from .model_metrics import ModelMetrics


def track_llm_call(
    metrics: LLMMetrics,
    provider: str = "unknown",
    model: str = "unknown",
):
    """Decorator factory for wrapping functions that make LLM API calls.

    Records the request, its latency and any error, for sync and async
    functions. It never sees the response's token counts, so it adds nothing
    to the token and cost metrics. Use LLMMetrics.track_call() for those.

    Usage:
        @track_llm_call(llm_metrics, provider="openai", model="gpt-4o")
        def ask_gpt(prompt):
            return client.chat(prompt)
    """

    def decorator(func):
        return _wrap(func, lambda _: metrics.track_call(provider=provider, model=model))

    return decorator


def track_inference(
    metrics: ModelMetrics,
    model_name: str = "unknown",
    version: str = "unknown",
):
    """Decorator factory for timing sync or async predictions and recording failures."""

    def decorator(func):
        return _wrap(func, lambda _: _track_prediction(metrics, model_name, version))

    return decorator


@contextmanager
def _track_prediction(metrics: ModelMetrics, model_name: str, version: str):
    tracker = SimpleNamespace(discard=False)
    error_type = ""
    start = time.perf_counter()
    try:
        yield tracker
    except (Exception, asyncio.CancelledError) as exc:
        error_type = type(exc).__name__
        raise
    finally:
        if not tracker.discard:
            metrics.record_prediction(
                model_name=model_name,
                version=version,
                latency_seconds=time.perf_counter() - start,
                error=bool(error_type),
                error_type=error_type,
            )


def _wrap(func, tracker_for):
    """Run every call to func inside the context manager that tracker_for(kwargs) returns."""
    # calling an async function only creates a coroutine, so it has to be awaited
    # inside the tracker or every call looks instant and successful
    if inspect.iscoroutinefunction(func):

        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            with tracker_for(kwargs):
                return await func(*args, **kwargs)

    else:

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            with tracker_for(kwargs) as tracker:
                result = func(*args, **kwargs)
                # AsyncOpenAI().chat.completions.create, for example, is not an async
                # function itself but returns a coroutine, so the work is still to come
                tracker.discard = inspect.iscoroutine(result)
            if tracker.discard:
                return _await_inside(tracker_for(kwargs), result)
            return result

    return wrapper


async def _await_inside(tracker, coroutine):
    with tracker:
        return await coroutine
