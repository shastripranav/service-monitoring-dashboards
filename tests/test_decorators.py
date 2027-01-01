import asyncio

import pytest
from prometheus_client import CollectorRegistry

from ai_monitor import AgentMetrics, LLMMetrics, ModelMetrics
from ai_monitor.decorators import track_inference, track_llm_call


class TestDecorators:
    def test_track_llm_call_records_success(self):
        registry = CollectorRegistry()
        metrics = LLMMetrics(prefix="dtest", registry=registry)

        @track_llm_call(metrics, provider="openai", model="gpt-4o")
        def fake_llm():
            return "response"

        result = fake_llm()
        assert result == "response"

        val = registry.get_sample_value(
            "dtest_llm_requests_total",
            {"provider": "openai", "model": "gpt-4o", "status": "success"},
        )
        assert val == 1.0

    def test_track_llm_call_records_errors(self):
        registry = CollectorRegistry()
        metrics = LLMMetrics(prefix="derr", registry=registry)

        @track_llm_call(metrics, provider="openai", model="gpt-4o")
        def failing_call():
            raise RuntimeError("API down")

        try:
            failing_call()
        except RuntimeError:
            pass

        err = registry.get_sample_value(
            "derr_llm_errors_total",
            {"provider": "openai", "model": "gpt-4o", "error_type": "RuntimeError"},
        )
        assert err == 1.0

    def test_track_inference_records_prediction(self):
        registry = CollectorRegistry()
        metrics = ModelMetrics(prefix="dinf", registry=registry)

        @track_inference(metrics, model_name="sentiment", version="1.0")
        def predict(text):
            return {"label": "positive"}

        result = predict("hello world")
        assert result["label"] == "positive"

        val = registry.get_sample_value(
            "dinf_model_predictions_total",
            {"model_name": "sentiment", "model_version": "1.0"},
        )
        assert val == 1.0

    def test_track_inference_records_latency(self):
        registry = CollectorRegistry()
        metrics = ModelMetrics(prefix="dlat", registry=registry)

        @track_inference(metrics, model_name="toxicity", version="2.0")
        def slow_predict():
            import time

            time.sleep(0.02)
            return 0.85

        slow_predict()
        count = registry.get_sample_value(
            "dlat_model_prediction_latency_count",
            {"model_name": "toxicity"},
        )
        assert count == 1.0


class TestAsyncFunctions:
    """Calling an async function returns at once, so it must be timed while it is awaited."""

    async def test_track_llm_call(self):
        registry = CollectorRegistry()
        metrics = LLMMetrics(prefix="atest", registry=registry)
        labels = {"provider": "openai", "model": "gpt-4o"}

        @track_llm_call(metrics, **labels)
        async def fake_llm(fail=False):
            await asyncio.sleep(0.05)
            if fail:
                raise RuntimeError("API down")
            return "response"

        assert await fake_llm() == "response"
        with pytest.raises(RuntimeError):
            await fake_llm(fail=True)

        seconds = registry.get_sample_value("atest_llm_request_duration_seconds_sum", labels)
        assert seconds >= 0.09
        requests = "atest_llm_requests_total"
        assert registry.get_sample_value(requests, {**labels, "status": "success"}) == 1.0
        assert registry.get_sample_value(requests, {**labels, "status": "error"}) == 1.0

    async def test_track_method(self):
        registry = CollectorRegistry()
        metrics = LLMMetrics(prefix="amet", registry=registry)
        labels = {"provider": "openai", "model": "gpt-4o"}

        @metrics.track
        async def fake_llm(prompt, provider, model):
            await asyncio.sleep(0.05)
            raise RuntimeError("API down")

        with pytest.raises(RuntimeError):
            await fake_llm("hello", **labels)

        seconds = registry.get_sample_value("amet_llm_request_duration_seconds_sum", labels)
        assert seconds >= 0.045
        errors = registry.get_sample_value("amet_llm_requests_total", {**labels, "status": "error"})
        assert errors == 1.0

    async def test_track_inference(self):
        registry = CollectorRegistry()
        metrics = ModelMetrics(prefix="ainf", registry=registry)

        @track_inference(metrics, model_name="sentiment", version="1.0")
        async def predict(text):
            await asyncio.sleep(0.05)
            raise ValueError("bad input")

        with pytest.raises(ValueError):
            await predict("hello world")

        seconds = registry.get_sample_value(
            "ainf_model_prediction_latency_sum", {"model_name": "sentiment"}
        )
        assert seconds >= 0.045
        errors = registry.get_sample_value(
            "ainf_model_prediction_errors_total",
            {"model_name": "sentiment", "error_type": "ValueError"},
        )
        assert errors == 1.0

    async def test_track_inference_cancelled_by_a_timeout(self):
        registry = CollectorRegistry()
        metrics = ModelMetrics(prefix="acan", registry=registry)

        @track_inference(metrics, model_name="sentiment", version="1.0")
        async def predict(text):
            await asyncio.sleep(10)

        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(predict("hello world"), timeout=0.01)

        errors = registry.get_sample_value(
            "acan_model_prediction_errors_total",
            {"model_name": "sentiment", "error_type": "CancelledError"},
        )
        assert errors == 1.0

    async def test_track_llm_call_on_a_function_that_returns_a_coroutine(self):
        """AsyncOpenAI().chat.completions.create is one: it is not an async function itself."""
        registry = CollectorRegistry()
        metrics = LLMMetrics(prefix="acor", registry=registry)
        labels = {"provider": "openai", "model": "gpt-4o"}
        requests = "acor_llm_requests_total"

        async def request(fail):
            await asyncio.sleep(0.05)
            if fail:
                raise RuntimeError("API down")
            return "response"

        create = track_llm_call(metrics, **labels)(lambda fail=False: request(fail))
        calls = [create(), create(fail=True)]

        # nothing is sent before the await, so the time until then must not count
        await asyncio.sleep(0.2)
        assert registry.get_sample_value(requests, {**labels, "status": "success"}) is None

        assert await calls[0] == "response"
        with pytest.raises(RuntimeError):
            await calls[1]

        seconds = registry.get_sample_value("acor_llm_request_duration_seconds_sum", labels)
        assert 0.09 <= seconds < 0.5
        assert registry.get_sample_value(requests, {**labels, "status": "success"}) == 1.0
        assert registry.get_sample_value(requests, {**labels, "status": "error"}) == 1.0

    async def test_track_inference_on_a_function_that_returns_a_coroutine(self):
        registry = CollectorRegistry()
        metrics = ModelMetrics(prefix="aico", registry=registry)
        labels = {"model_name": "sentiment"}

        async def predict(text):
            await asyncio.sleep(0.05)

        await track_inference(metrics, **labels)(lambda text: predict(text))("hello world")

        assert registry.get_sample_value("aico_model_prediction_latency_count", labels) == 1.0
        assert registry.get_sample_value("aico_model_prediction_latency_sum", labels) >= 0.045


def test_service_metrics_public_names():
    import ai_monitor
    import service_metrics

    assert service_metrics.RequestMetrics is ai_monitor.LLMMetrics is LLMMetrics
    assert service_metrics.ModelMetrics is ai_monitor.ModelMetrics is ModelMetrics
    assert service_metrics.AgentMetrics is ai_monitor.AgentMetrics is AgentMetrics
    assert service_metrics.track_request is ai_monitor.track_llm_call is track_llm_call
    assert service_metrics.track_inference is ai_monitor.track_inference is track_inference
