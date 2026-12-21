# Service Monitoring Dashboards

Track API usage and cost, prediction quality, and agent routing in Grafana. The Python library exposes metrics for Prometheus.

Ships as a Docker Compose stack — `docker compose up` gives you Prometheus, Grafana, and a demo FastAPI app with three dashboards auto-provisioned and showing live data within 60 seconds.

## Quick Start

```bash
docker compose up --build
```

Then open:
- **Grafana**: [http://localhost:3000](http://localhost:3000) (no login needed, dashboards auto-loaded)
- **Prometheus**: [http://localhost:9090](http://localhost:9090)
- **Demo API**: [http://localhost:8000/health](http://localhost:8000/health)

Generate a burst of traffic with `curl -X POST "http://localhost:8000/api/simulate?count=50"`.

## Dashboards

| Dashboard | What it monitors |
|---|---|
| **API Usage** | Token usage, cost tracking, latency percentiles, error rates by provider |
| **Model Performance** | Prediction accuracy, feature drift, inference latency, throughput |
| **Agent Orchestration** | Routing distribution, agent response times, supervisor iterations, fallback rates |

## Using the Library

Install the metrics library in your own project:

```bash
pip install -e .
```

### Request metrics

The collector exports provider and model labels as supplied. The demo uses aliases
and illustrative rates. For real traffic, use labels from the built-in rate table
or provide your own rates in USD per token. Unrecognized pairs contribute zero
to the reported cost.

```python
from service_metrics import RequestMetrics

# Illustrative rates for a local example
rates = {"service-a": {"standard": {"input": 2.50 / 1_000_000, "output": 10.00 / 1_000_000}}}
metrics = RequestMetrics(prefix="myapp", rates=rates)

# Time the request and record token counts from its response
with metrics.track_call(provider="service-a", model="standard") as tracker:
    tracker.set_tokens(input_tokens=120, output_tokens=60)

# Alternatively, record metrics after the call
metrics.record_call(
    provider="service-a",
    model="standard",
    input_tokens=150,
    output_tokens=340,
    latency_ms=820,
)
```

### Model Metrics

```python
from service_metrics import ModelMetrics

ml = ModelMetrics(prefix="myapp")

ml.record_prediction(model_name="sentiment-v2", version="2.1.0", latency_seconds=0.045)
ml.set_accuracy("sentiment-v2", 0.94)
ml.set_drift("sentiment-v2", "text_length", 0.08)
```

### Agent Metrics

```python
from service_metrics import AgentMetrics

agent = AgentMetrics(prefix="myapp")

agent.record_routing("finance")
agent.observe_response("finance", duration_seconds=0.85)
agent.observe_iterations(3)
```

### Decorators

```python
from service_metrics import RequestMetrics, track_request

metrics = RequestMetrics(prefix="decorator_demo")

@track_request(metrics, provider="service-a", model="standard")
def get_reply(prompt: str):
    return f"Example reply to {prompt}"

get_reply("Hello")
```

## Architecture

```
┌──────────────┐     scrape /metrics     ┌────────────┐     query      ┌─────────┐
│  Demo App    │ ◄───────────────────── │ Prometheus │ ◄──────────── │ Grafana │
│  (FastAPI)   │                         │            │               │         │
│  port 8000   │                         │  port 9090 │               │ port 3k │
└──────────────┘                         └────────────┘               └─────────┘
       │
       ├── API usage      → requests, token counts, latency and cost
       ├── Predictions    → throughput, accuracy and feature drift
       └── Agent routing  → routing decisions, duration and fallback counts
```

## Configuration

| Environment Variable | Default | Description |
|---|---|---|
| `METRICS_PREFIX` | `demo` | Prefix prepended to all Prometheus metric names |
| `SIMULATION_INTERVAL` | `2.0` | Base interval between simulated events (seconds) |

## Development

```bash
pip install -e ".[dev]"
pytest -v
ruff check src/ tests/
```

## License

MIT
