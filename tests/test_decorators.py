from prometheus_client import CollectorRegistry

from service_metrics import (
    AgentMetrics,
    ModelMetrics,
    RequestMetrics,
    track_inference,
    track_request,
)


class TestDecorators:
    def test_api_decorator_records_success(self):
        registry = CollectorRegistry()
        metrics = RequestMetrics(prefix="dtest", registry=registry)

        @track_request(metrics, provider="service-a", model="standard")
        def fake_request():
            return "response"

        result = fake_request()
        assert result == "response"

        val = registry.get_sample_value(
            "dtest_llm_requests_total",
            {"provider": "service-a", "model": "standard", "status": "success"},
        )
        assert val == 1.0

    def test_api_decorator_records_errors(self):
        registry = CollectorRegistry()
        metrics = RequestMetrics(prefix="derr", registry=registry)

        @track_request(metrics, provider="service-a", model="standard")
        def failing_call():
            raise RuntimeError("API down")

        try:
            failing_call()
        except RuntimeError:
            pass

        err = registry.get_sample_value(
            "derr_llm_errors_total",
            {"provider": "service-a", "model": "standard", "error_type": "RuntimeError"},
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
            "dlat_model_prediction_latency_count", {"model_name": "toxicity"},
        )
        assert count == 1.0


def test_service_metrics_public_names():
    import ai_monitor
    from ai_monitor import decorators

    assert RequestMetrics is ai_monitor.LLMMetrics
    assert ModelMetrics is ai_monitor.ModelMetrics
    assert AgentMetrics is ai_monitor.AgentMetrics
    assert track_request is ai_monitor.track_llm_call is decorators.track_llm_call
    assert track_inference is ai_monitor.track_inference is decorators.track_inference
