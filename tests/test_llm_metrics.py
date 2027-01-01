import asyncio
import time

import pytest
from prometheus_client import CollectorRegistry, generate_latest

from ai_monitor import LLMMetrics
from ai_monitor.config import COST_PER_TOKEN

# Example rates in USD per million input and output tokens. They are written out
# by model, so swapping two rows of the built-in table fails the tests.
LIST_PRICES = {
    ("openai", "gpt-4o"): (2.50, 10.00),
    ("openai", "gpt-4o-mini"): (0.15, 0.60),
    ("openai", "gpt-4-turbo"): (10.00, 30.00),
    ("anthropic", "claude-3-5-sonnet"): (3.00, 15.00),
    ("anthropic", "claude-3-haiku"): (0.25, 1.25),
}


class TestLLMMetrics:
    def setup_method(self):
        self.registry = CollectorRegistry()
        self.metrics = LLMMetrics(prefix="test", registry=self.registry)

    def test_record_call_increments_counter(self):
        self.metrics.record_call(
            provider="openai",
            model="gpt-4o",
            input_tokens=100,
            output_tokens=50,
            latency_ms=500,
        )
        val = self.registry.get_sample_value(
            "test_llm_requests_total",
            {"provider": "openai", "model": "gpt-4o", "status": "success"},
        )
        assert val == 1.0

    def test_record_call_tracks_tokens_separately(self):
        self.metrics.record_call(
            provider="openai",
            model="gpt-4o",
            input_tokens=150,
            output_tokens=340,
            latency_ms=800,
        )
        inp = self.registry.get_sample_value(
            "test_llm_tokens_total",
            {"provider": "openai", "model": "gpt-4o", "direction": "input"},
        )
        out = self.registry.get_sample_value(
            "test_llm_tokens_total",
            {"provider": "openai", "model": "gpt-4o", "direction": "output"},
        )
        assert inp == 150.0
        assert out == 340.0

    def test_context_manager_tracks_latency(self):
        with self.metrics.track_call(provider="openai", model="gpt-4o-mini") as tracker:
            time.sleep(0.05)
            tracker.set_tokens(100, 200)

        count = self.registry.get_sample_value(
            "test_llm_request_duration_seconds_count",
            {"provider": "openai", "model": "gpt-4o-mini"},
        )
        assert count == 1.0

        # tokens should also be recorded
        inp = self.registry.get_sample_value(
            "test_llm_tokens_total",
            {"provider": "openai", "model": "gpt-4o-mini", "direction": "input"},
        )
        assert inp == 100.0

    def test_context_manager_records_errors(self):
        try:
            with self.metrics.track_call(provider="openai", model="gpt-4o"):
                raise ValueError("test error")
        except ValueError:
            pass

        err = self.registry.get_sample_value(
            "test_llm_errors_total",
            {"provider": "openai", "model": "gpt-4o", "error_type": "ValueError"},
        )
        assert err == 1.0

        status = self.registry.get_sample_value(
            "test_llm_requests_total",
            {"provider": "openai", "model": "gpt-4o", "status": "error"},
        )
        assert status == 1.0

    def test_cost_calculation(self):
        for (provider, model), (input_price, output_price) in LIST_PRICES.items():
            labels = {"provider": provider, "model": model}
            self.metrics.record_call(
                **labels,
                input_tokens=1000,
                output_tokens=500,
                latency_ms=1000,
            )
            cost = self.registry.get_sample_value("test_llm_cost_dollars_total", labels)
            expected = 1000 * input_price / 1_000_000 + 500 * output_price / 1_000_000
            assert abs(cost - expected) < 1e-9, labels

    def test_built_in_rates_are_per_token(self):
        actual = {
            (provider, model): (rate["input"], rate["output"])
            for provider, models in COST_PER_TOKEN.items()
            for model, rate in models.items()
        }
        assert actual == {
            pair: (i / 1_000_000, o / 1_000_000) for pair, (i, o) in LIST_PRICES.items()
        }

    def test_custom_rates_are_local_to_one_collector(self):
        rates = {"openai": {"my-fine-tune": {"input": 0.000001, "output": 0.000003}}}
        custom = LLMMetrics(prefix="custom", registry=self.registry, rates=rates)
        labels = {"provider": "openai", "model": "my-fine-tune"}
        for collector in (self.metrics, custom):
            with collector.track_call(**labels) as tracker:
                tracker.set_tokens(input_tokens=100, output_tokens=200)

        cost = self.registry.get_sample_value("custom_llm_cost_dollars_total", labels)
        assert abs(cost - 0.0007) < 1e-9
        assert self.registry.get_sample_value("test_llm_cost_dollars_total", labels) == 0.0

    def test_error_recording_increments_error_counter(self):
        self.metrics.record_call(
            provider="anthropic",
            model="claude-3-5-sonnet",
            latency_ms=500,
            error=True,
            error_type="timeout",
        )
        val = self.registry.get_sample_value(
            "test_llm_errors_total",
            {"provider": "anthropic", "model": "claude-3-5-sonnet", "error_type": "timeout"},
        )
        assert val == 1.0

    def test_metrics_format_is_valid_prometheus(self):
        self.metrics.record_call(
            provider="openai",
            model="gpt-4o",
            input_tokens=100,
            output_tokens=50,
            latency_ms=500,
        )
        output = generate_latest(self.registry)
        assert b"test_llm_requests_total" in output
        assert b"provider=" in output

    def test_missing_rate_is_reported(self):
        # a dated model ID does not match the undated name in the table
        labels = {"provider": "anthropic", "model": "claude-3-5-sonnet-20241022"}
        self.metrics.record_call(**labels, input_tokens=100, output_tokens=50)
        with self.metrics.track_call(**labels) as tracker:
            tracker.set_tokens(100, 50)

        assert self.registry.get_sample_value("test_llm_unpriced_requests_total", labels) == 2.0

    def test_known_or_free_models_are_not_reported_as_unpriced(self):
        rates = {
            "openai": {"gpt-4o": COST_PER_TOKEN["openai"]["gpt-4o"]},
            "ollama": {"llama3.1": {"input": 0.0, "output": 0.0}},
        }
        metrics = LLMMetrics(prefix="free", registry=self.registry, rates=rates)
        for provider, model in [("openai", "gpt-4o"), ("ollama", "llama3.1")]:
            labels = {"provider": provider, "model": model}
            metrics.record_call(**labels, input_tokens=100, output_tokens=50)
            cost = self.registry.get_sample_value("free_llm_cost_dollars_total", labels)
            unpriced = self.registry.get_sample_value("free_llm_unpriced_requests_total", labels)
            assert cost is not None
            assert unpriced is None

    def test_rate_without_output_price_is_rejected(self):
        rates = {"openai": {"text-embedding-3-small": {"input": 0.02 / 1_000_000}}}
        with pytest.raises(ValueError, match="openai/text-embedding-3-small"):
            LLMMetrics(prefix="half", registry=self.registry, rates=rates)

    @pytest.mark.parametrize(
        "price", [None, -0.02 / 1_000_000, float("nan"), float("inf"), -float("inf")]
    )
    def test_rate_with_an_impossible_price_is_rejected(self, price):
        rates = {"openai": {"text-embedding-3-small": {"input": price, "output": 0.0}}}
        with pytest.raises(ValueError, match="openai/text-embedding-3-small"):
            LLMMetrics(prefix="odd", registry=self.registry, rates=rates)

    def test_missing_token_count_does_not_break_the_request(self):
        labels = {"provider": "openai", "model": "gpt-4o"}
        with self.metrics.track_call(**labels) as tracker:
            tracker.set_tokens(1_000_000, None)

        cost = self.registry.get_sample_value("test_llm_cost_dollars_total", labels)
        assert cost == pytest.approx(2.50)

    def test_error_count_is_exported_before_the_first_error(self):
        labels = {"provider": "openai", "model": "gpt-4o", "status": "error"}
        self.metrics.record_call(provider="openai", model="gpt-4o", latency_ms=500)
        assert self.registry.get_sample_value("test_llm_requests_total", labels) == 0.0

        self.metrics.record_call(provider="openai", model="gpt-4o", latency_ms=500, error=True)
        assert self.registry.get_sample_value("test_llm_requests_total", labels) == 1.0

    def test_success_count_is_exported_when_the_first_call_fails(self):
        labels = {"provider": "openai", "model": "gpt-4o", "status": "success"}
        self.metrics.record_call(provider="openai", model="gpt-4o", latency_ms=500, error=True)
        assert self.registry.get_sample_value("test_llm_requests_total", labels) == 0.0

    async def test_call_cancelled_by_a_timeout_is_an_error(self):
        labels = {"provider": "openai", "model": "gpt-4o"}

        async def slow_call():
            with self.metrics.track_call(**labels):
                await asyncio.sleep(10)

        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(slow_call(), timeout=0.01)

        requests = "test_llm_requests_total"
        assert self.registry.get_sample_value(requests, {**labels, "status": "error"}) == 1.0
        assert self.registry.get_sample_value(requests, {**labels, "status": "success"}) == 0.0
