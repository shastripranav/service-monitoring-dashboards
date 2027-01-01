from __future__ import annotations

import asyncio
import math
import time
from contextlib import contextmanager

from prometheus_client import REGISTRY, CollectorRegistry, Counter, Histogram

from .config import COST_PER_TOKEN, DEFAULT_LATENCY_BUCKETS
from .decorators import _wrap


class _CallTracker:
    __slots__ = ("input_tokens", "output_tokens", "error", "error_type", "discard")

    def __init__(self):
        self.input_tokens = 0
        self.output_tokens = 0
        self.error = False
        self.error_type = ""
        self.discard = False

    def set_tokens(self, input_tokens: int, output_tokens: int):
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


class LLMMetrics:
    """Prometheus metrics collector for LLM API call monitoring.

    Supports context manager, decorator, and manual recording interfaces
    for tracking request latency, token usage, cost, and errors.
    """

    def __init__(
        self,
        prefix: str = "",
        registry: CollectorRegistry | None = None,
        *,
        rates: dict[str, dict[str, dict[str, float]]] | None = None,
    ):
        """Optional rates replace the built-in table. Use USD per token for each label pair."""
        self._registry = registry or REGISTRY
        self._rates = COST_PER_TOKEN if rates is None else rates
        for provider, models in self._rates.items():
            for model, rate in models.items():
                prices = rate.get("input"), rate.get("output")
                if any(
                    price is None or not math.isfinite(price) or price < 0 for price in prices
                ):
                    raise ValueError(
                        f"rate for {provider}/{model} requires finite input and output rates >= 0"
                    )
        pfx = f"{prefix}_" if prefix else ""

        self._requests = Counter(
            f"{pfx}llm_requests",
            "Total LLM API calls",
            ["provider", "model", "status"],
            registry=self._registry,
        )
        self._tokens = Counter(
            f"{pfx}llm_tokens",
            "Total tokens consumed",
            ["provider", "model", "direction"],
            registry=self._registry,
        )
        self._duration = Histogram(
            f"{pfx}llm_request_duration_seconds",
            "LLM request latency in seconds",
            ["provider", "model"],
            buckets=DEFAULT_LATENCY_BUCKETS,
            registry=self._registry,
        )
        self._cost = Counter(
            f"{pfx}llm_cost_dollars",
            "Estimated cost in USD (stays 0 without a rate, see llm_unpriced_requests)",
            ["provider", "model"],
            registry=self._registry,
        )
        self._unpriced = Counter(
            f"{pfx}llm_unpriced_requests",
            "LLM API calls that used tokens but have no rate, so their cost is unknown",
            ["provider", "model"],
            registry=self._registry,
        )
        self._errors = Counter(
            f"{pfx}llm_errors",
            "Total LLM errors",
            ["provider", "model", "error_type"],
            registry=self._registry,
        )

    @contextmanager
    def track_call(self, provider: str, model: str):
        """Context manager that tracks an LLM API call.

        Yields a tracker object — call tracker.set_tokens() inside the
        block to record token usage. Duration and error status are
        captured automatically.
        """
        tracker = _CallTracker()
        start = time.perf_counter()
        try:
            yield tracker
        # asyncio timeouts cancel the call, and CancelledError is not an Exception
        except (Exception, asyncio.CancelledError) as exc:
            tracker.error = True
            tracker.error_type = type(exc).__name__
            raise
        finally:
            duration = time.perf_counter() - start
            # track duration even on error — helps identify slow failures
            if not tracker.discard:
                self._record_from_tracker(provider, model, tracker, duration)

    def track(self, func):
        """Decorator for functions that take provider= and model= as keyword arguments."""
        return _wrap(
            func,
            lambda kwargs: self.track_call(
                kwargs.get("provider", "unknown"), kwargs.get("model", "unknown")
            ),
        )

    def record_call(
        self,
        provider: str,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        latency_ms: float = 0,
        error: bool = False,
        error_type: str = "",
    ):
        """Manually record a completed LLM API call with all metrics."""
        self._count_request(provider, model, error)

        if latency_ms > 0:
            self._duration.labels(provider=provider, model=model).observe(latency_ms / 1000)

        self._record_usage(provider, model, input_tokens, output_tokens)

        if error:
            etype = error_type or "unknown"
            self._errors.labels(provider=provider, model=model, error_type=etype).inc()

    def _record_from_tracker(
        self, provider: str, model: str, tracker: _CallTracker, duration: float
    ):
        self._count_request(provider, model, tracker.error)
        self._duration.labels(provider=provider, model=model).observe(duration)
        self._record_usage(provider, model, tracker.input_tokens, tracker.output_tokens)

        if tracker.error:
            self._errors.labels(
                provider=provider, model=model, error_type=tracker.error_type or "unknown"
            ).inc()

    def _count_request(self, provider: str, model: str, error: bool):
        # rate() cannot see the first value of a new series, so export both counts
        # from the first call on or the first error (or success) never shows up
        for status in ("success", "error"):
            self._requests.labels(provider=provider, model=model, status=status)
        status = "error" if error else "success"
        self._requests.labels(provider=provider, model=model, status=status).inc()

    def _record_usage(self, provider: str, model: str, input_tokens: int, output_tokens: int):
        if input_tokens:
            self._tokens.labels(provider=provider, model=model, direction="input").inc(input_tokens)
        if output_tokens:
            self._tokens.labels(provider=provider, model=model, direction="output").inc(
                output_tokens
            )

        if input_tokens or output_tokens:
            # a provider may leave out a count, and that must not break the caller's request
            cost = self._calculate_cost(provider, model, input_tokens or 0, output_tokens or 0)
            self._cost.labels(provider=provider, model=model).inc(cost)
            if not self._rates.get(provider, {}).get(model):
                self._unpriced.labels(provider=provider, model=model).inc()

    def _calculate_cost(
        self, provider: str, model: str, input_tokens: int, output_tokens: int
    ) -> float:
        pricing = self._rates.get(provider, {}).get(model)
        if not pricing:
            return 0.0
        return input_tokens * pricing["input"] + output_tokens * pricing["output"]
