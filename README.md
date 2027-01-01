# AI Monitoring Dashboards

[![CI](https://github.com/shastripranav/service-monitoring-dashboards/actions/workflows/ci.yml/badge.svg)](https://github.com/shastripranav/service-monitoring-dashboards/actions/workflows/ci.yml)

Monitor LLM and other AI workloads with Prometheus and Grafana: requests, tokens, latency, cost and errors. A small Python library exports the metrics, and three dashboards show them.

| Dashboard | What it shows |
|---|---|
| **LLM API Monitor** | Requests, tokens, latency percentiles and estimated cost by model, error rate by provider |
| **Model Performance** | Throughput, latency and errors of your own ML models, plus the accuracy and feature drift you report |
| **Agent Orchestration** | How queries are routed between agents, response times, supervisor iterations, errors and fallbacks |

A Docker Compose demo runs Prometheus, Grafana and a small FastAPI app. All traffic in it is simulated: it never calls an LLM provider and needs no API key.

## Quick Start

You need Docker with the Compose plugin.

```bash
git clone https://github.com/shastripranav/service-monitoring-dashboards.git
cd service-monitoring-dashboards
cp .env.example .env
```

Open `.env` and write a password between the quotes of `GRAFANA_ADMIN_PASSWORD`. There is no default, and the stack does not start without one. Then run:

```bash
docker compose up --build
```

- **Grafana**: [http://localhost:3000](http://localhost:3000). Sign in as `admin` with your password. The LLM dashboard is the home page, and all three are in the folder "AI/ML Monitoring".
- **Prometheus**: [http://localhost:9090](http://localhost:9090)
- **Demo API**: [http://localhost:8000/health](http://localhost:8000/health)

These ports are only open on your own machine. Most charts need two readings, and Prometheus takes one every 5 seconds, so give a new stack a moment.

Trigger a burst of activity with `curl -X POST "http://localhost:8000/api/simulate?count=50"`.

One simulated model, `openai/gpt-oss-120b` on Groq, has no price on purpose. It shows up in the orange **Unpriced Requests** panel and is left out of the cost panels, so missing prices do not look like free usage.

### Try a fallback without an error

Open **Agent Orchestration** in Grafana. Wait at least 15 seconds for baseline readings, then simulate 50 generic replies from the planning agent.

```bash
curl -X POST "http://localhost:8000/api/simulate?scenario=fallback&count=50"
```

After the next scrape, compare `fallback: planning` and `errors: planning` in the **Error / Fallback Rate** panel. Fallbacks rise while its error count stays at zero. The simulated requests finish successfully, but users get a generic reply. In a real incident, check routing and the evidence available to the agent before treating a low error rate as proof of good answers.

Stop the demo with `docker compose down`. Add `-v` only if you want to discard the demo volumes.

## Using the Library

The library needs Python 3.10 or newer:

```bash
pip install "git+https://github.com/shastripranav/service-monitoring-dashboards.git"
```

### LLM Metrics

Try the following example offline. In your application, wrap the provider call in the context manager and pass the usage counts from the response. The context manager records elapsed time and exceptions.

```python
from ai_monitor import LLMMetrics

metrics = LLMMetrics(prefix="myapp")
with metrics.track_call(provider="openai", model="gpt-4o") as tracker:
    tracker.set_tokens(input_tokens=200, output_tokens=50)

# Record a request that you have already timed.
metrics.record_call(
    provider="anthropic",
    model="claude-3-5-sonnet",
    input_tokens=150,
    output_tokens=340,
    latency_ms=820,
)
```

Create one object per prefix and reuse it. The context manager also works in async code. For timing and error counts alone, use the `track_llm_call` decorator. Existing imports of `RequestMetrics` and `track_request` from `service_metrics` continue to work.

### Prices

The estimates multiply token counts by the rates for the exact provider and model ID. The [built-in table](src/ai_monitor/config.py) retains the illustrative rates from 0.1.0. Use your own contracted rates for cost analysis. A missing rate, including a dated model ID without a matching entry, appears under **Unpriced Requests**.

| Provider | Models with a price |
|---|---|
| `openai` | `gpt-4o`, `gpt-4o-mini`, `gpt-4-turbo` |
| `anthropic` | `claude-3-5-sonnet`, `claude-3-haiku` |

Pass `rates` to use your own table, in USD per token. It replaces the built-in one, so include `COST_PER_TOKEN` if you want to keep that:

```python
from ai_monitor import LLMMetrics
from ai_monitor.config import COST_PER_TOKEN

groq_rates = {
    "openai/gpt-oss-120b": {"input": 0.33 / 1_000_000, "output": 0.71 / 1_000_000},
}
chat_metrics = LLMMetrics(prefix="chat", rates={**COST_PER_TOKEN, "groq": groq_rates})
```

### Model and Agent Metrics

```python
from ai_monitor import AgentMetrics, ModelMetrics

ml = ModelMetrics(prefix="myapp")
ml.record_prediction(model_name="sentiment-v2", version="2.1.0", latency_seconds=0.045)

# Accuracy and drift are not computed here. Report what your own evaluation found.
ml.set_accuracy("sentiment-v2", 0.94)
ml.set_drift("sentiment-v2", "text_length", 0.08)

agent = AgentMetrics(prefix="myapp")
agent.record_routing("finance")
agent.observe_response("finance", duration_seconds=0.85)
agent.observe_iterations(3)
```

`track_inference` is a decorator like `track_llm_call`, for predictions. `record_error` and `record_fallback` count agent failures.

### Seeing Your App in the Dashboards

1. Serve the metrics from your app. In a web app, return `generate_latest()` from a route, as [`demo/app.py`](demo/app.py) does. Otherwise start a small server:

   ```python
   from prometheus_client import start_http_server

   start_http_server(8001, addr="127.0.0.1")
   ```

   In a container, use `addr="0.0.0.0"` instead. Prometheus cannot reach the `127.0.0.1` of another container.

2. Add your app to [`infra/prometheus/prometheus.yml`](infra/prometheus/prometheus.yml), then run `docker compose restart prometheus`. With Docker Desktop, `host.docker.internal` is your own machine. Otherwise add your app as a service to `docker-compose.yml` and use its service name, as the `demo-app` job does:

   ```yaml
     - job_name: "myapp"
       static_configs:
         - targets: ["host.docker.internal:8001"]
   ```

3. Choose `myapp_` in the **Metric prefix** menu of a dashboard. The menu lists every prefix found in Prometheus, and is blank for metrics without one.

To use the dashboards in your own Grafana, import the files from [`dashboards/`](dashboards) and choose your Prometheus in the **Data source** menu.

## Metrics

Your prefix comes first, so with `prefix="myapp"` the first metric is `myapp_llm_requests_total`. Without a prefix the names are:

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `llm_requests_total` | counter | `provider`, `model`, `status` | LLM calls, with status `success` or `error` |
| `llm_tokens_total` | counter | `provider`, `model`, `direction` | Tokens, with direction `input` or `output` |
| `llm_request_duration_seconds` | histogram | `provider`, `model` | Time per LLM call |
| `llm_cost_dollars_total` | counter | `provider`, `model` | Estimated cost in USD, stays 0 without a price |
| `llm_unpriced_requests_total` | counter | `provider`, `model` | LLM calls that used tokens but have no price |
| `llm_errors_total` | counter | `provider`, `model`, `error_type` | Failed LLM calls, by exception name or the type you pass |
| `model_predictions_total` | counter | `model_name`, `model_version` | Predictions |
| `model_prediction_latency` | histogram | `model_name` | Seconds per prediction |
| `model_prediction_errors_total` | counter | `model_name`, `error_type` | Failed predictions |
| `model_accuracy_score` | gauge | `model_name` | Accuracy as you reported it |
| `model_feature_drift` | gauge | `model_name`, `feature_name` | Drift as you reported it |
| `model_info` | gauge | `model_name`, `model_version` | Always 1, shows which versions were used |
| `agent_routing_total` | counter | `agent_name`, `from_supervisor` | Queries routed to an agent |
| `agent_response_duration` | histogram | `agent_name` | Seconds per agent response |
| `agent_iterations_total` | histogram | none | Supervisor iterations per query |
| `agent_errors_total` | counter | `agent_name`, `error_type` | Agent errors |
| `agent_fallback_total` | counter | `agent_name` | Fallbacks |

In queries, a histogram has three names, ending in `_bucket`, `_count` and `_sum`. The Prometheus client also exports a `_created` timestamp for every counter and histogram.

## Architecture

```
┌──────────────┐     scrape /metrics     ┌────────────┐     query      ┌───────────┐
│  Demo App    │ ◄────────────────────── │ Prometheus │ ◄───────────── │  Grafana  │
│  (FastAPI)   │                         │            │                │           │
│  port 8000   │                         │  port 9090 │                │ port 3000 │
└──────────────┘                         └────────────┘                └───────────┘
       │
       ├── ai_monitor.LLMMetrics     → llm_requests_total, llm_tokens_total, ...
       ├── ai_monitor.ModelMetrics   → model_predictions_total, model_accuracy_score, ...
       └── ai_monitor.AgentMetrics   → agent_routing_total, agent_response_duration, ...
```

## Configuration

Docker Compose reads these settings of the demo stack from `.env`:

| Environment Variable | Default | Description |
|---|---|---|
| `GRAFANA_ADMIN_PASSWORD` | none, required | Password of the Grafana user `admin` |
| `METRICS_PREFIX` | `demo` | Prefix of the demo app's metric names, may be empty |
| `SIMULATION_INTERVAL` | `2.0` | Base interval between simulated events (seconds) |
| `GRAFANA_PORT` | `3000` | Port of Grafana on 127.0.0.1 |
| `PROMETHEUS_PORT` | `9090` | Port of Prometheus on 127.0.0.1 |
| `DEMO_PORT` | `8000` | Port of the demo app on 127.0.0.1 |

## Limitations

- The price table is not updated by itself. Check it before you rely on the cost panels.
- Cost uses input and output tokens at one price each. Cached tokens, batch prices, discounts and higher prices for long prompts are not included.
- A decorated function that returns a stream or a task is only timed until it returns. To time all of it, wait for it inside `track_call`.
- Prometheus needs two readings to calculate a rate. Panels that show rates, averages or percentiles therefore miss what happened before the first one, such as the first calls of a new provider and model. The cost panels and Unpriced Requests do include those first calls, with the exceptions in the next point.
- Cost per Hour has two gaps. For an hour after your app restarts, it can miss cost from before the restart. And it misses the first calls if your app does not export the `_created` series, for example because they are switched off in the Prometheus client.
- There are no alert rules.
- The stack is a local demo. It has no TLS, Prometheus has no login, and data is lost when the containers are removed.

## Development

```bash
pip install -e ".[dev]"
pytest -v
ruff check .
```

With the demo running, `PROMETHEUS_URL=http://localhost:9090 pytest tests/test_dashboards.py` also checks that every dashboard panel returns data.

## License

MIT
