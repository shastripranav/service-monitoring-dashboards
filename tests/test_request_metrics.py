import time

from prometheus_client import CollectorRegistry, generate_latest

from ai_monitor.config import COST_PER_TOKEN
from service_metrics import RequestMetrics


class TestRequestMetrics:
    def setup_method(self):
        self.registry = CollectorRegistry()
        self.metrics = RequestMetrics(prefix="test", registry=self.registry)

    def test_record_call_increments_counter(self):
        self.metrics.record_call(
            provider="service-a", model="standard",
            input_tokens=100, output_tokens=50, latency_ms=500,
        )
        val = self.registry.get_sample_value(
            "test_llm_requests_total",
            {"provider": "service-a", "model": "standard", "status": "success"},
        )
        assert val == 1.0

    def test_record_call_tracks_tokens_separately(self):
        self.metrics.record_call(
            provider="service-a", model="standard",
            input_tokens=150, output_tokens=340, latency_ms=800,
        )
        inp = self.registry.get_sample_value(
            "test_llm_tokens_total",
            {"provider": "service-a", "model": "standard", "direction": "input"},
        )
        out = self.registry.get_sample_value(
            "test_llm_tokens_total",
            {"provider": "service-a", "model": "standard", "direction": "output"},
        )
        assert inp == 150.0
        assert out == 340.0

    def test_context_manager_tracks_latency(self):
        with self.metrics.track_call(provider="service-a", model="compact") as tracker:
            time.sleep(0.05)
            tracker.set_tokens(100, 200)

        count = self.registry.get_sample_value(
            "test_llm_request_duration_seconds_count",
            {"provider": "service-a", "model": "compact"},
        )
        assert count == 1.0

        # tokens should also be recorded
        inp = self.registry.get_sample_value(
            "test_llm_tokens_total",
            {"provider": "service-a", "model": "compact", "direction": "input"},
        )
        assert inp == 100.0

    def test_context_manager_records_errors(self):
        try:
            with self.metrics.track_call(provider="service-a", model="standard"):
                raise ValueError("test error")
        except ValueError:
            pass

        err = self.registry.get_sample_value(
            "test_llm_errors_total",
            {"provider": "service-a", "model": "standard", "error_type": "ValueError"},
        )
        assert err == 1.0

        status = self.registry.get_sample_value(
            "test_llm_requests_total",
            {"provider": "service-a", "model": "standard", "status": "error"},
        )
        assert status == 1.0

    def test_cost_calculation(self):
        for provider, models in COST_PER_TOKEN.items():
            for model, rate in models.items():
                labels = {"provider": provider, "model": model}
                self.metrics.record_call(
                    **labels, input_tokens=1000, output_tokens=500, latency_ms=1000,
                )
                cost = self.registry.get_sample_value("test_llm_cost_dollars_total", labels)
                expected = 1000 * rate["input"] + 500 * rate["output"]
                assert abs(cost - expected) < 1e-9, labels

    def test_built_in_rates_are_per_token(self):
        # Independent reference prices in USD per million input and output tokens.
        expected = [(0.15, 0.60), (0.25, 1.25), (2.50, 10.00), (3.00, 15.00), (10.00, 30.00)]
        actual = sorted(
            (rate["input"], rate["output"])
            for models in COST_PER_TOKEN.values()
            for rate in models.values()
        )
        assert actual == [(i / 1_000_000, o / 1_000_000) for i, o in expected]

    def test_custom_rates_are_local_to_one_collector(self):
        rates = {"service-a": {"standard": {"input": 0.000001, "output": 0.000003}}}
        custom = RequestMetrics(prefix="custom", registry=self.registry, rates=rates)
        labels = {"provider": "service-a", "model": "standard"}
        for collector in (self.metrics, custom):
            with collector.track_call(**labels) as tracker:
                tracker.set_tokens(input_tokens=100, output_tokens=200)

        cost = self.registry.get_sample_value("custom_llm_cost_dollars_total", labels)
        assert abs(cost - 0.0007) < 1e-9
        assert self.registry.get_sample_value("test_llm_cost_dollars_total", labels) == 0.0

    def test_error_recording_increments_error_counter(self):
        self.metrics.record_call(
            provider="service-b", model="balanced",
            latency_ms=500, error=True, error_type="timeout",
        )
        val = self.registry.get_sample_value(
            "test_llm_errors_total",
            {"provider": "service-b", "model": "balanced", "error_type": "timeout"},
        )
        assert val == 1.0

    def test_metrics_format_is_valid_prometheus(self):
        self.metrics.record_call(
            provider="service-a", model="standard",
            input_tokens=100, output_tokens=50, latency_ms=500,
        )
        output = generate_latest(self.registry)
        assert b"test_llm_requests_total" in output
        assert b"provider=" in output
