# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2027-01-01

### Security

- The demo stack has no default Grafana password any more. Set `GRAFANA_ADMIN_PASSWORD` in `.env`, otherwise Docker Compose stops with a message
- Dashboards can no longer be opened without signing in
- Ports of the demo stack are only open on 127.0.0.1

### Added

- `llm_unpriced_requests_total` counts LLM calls that used tokens but have no price, and the LLM API Monitor dashboard shows them in an "Unpriced Requests" panel
- `rates` argument of `LLMMetrics` to replace the built-in price table. A rate with a missing, non-finite or negative price raises a `ValueError`
- A repeatable fallback scenario for the planning agent. Run it to see how a rising fallback rate can coexist with zero errors.
- "Metric prefix" and "Data source" menus in all three dashboards
- `GRAFANA_PORT`, `PROMETHEUS_PORT` and `DEMO_PORT` settings for the ports of the demo stack
- Table of all exported metrics in the README
- Tests for the dashboard queries, the Compose file and the demo app, and a CI job that starts the demo stack and checks that every panel returns data

### Changed

- Cost panels leave out models without a price instead of showing them as $0
- The demo simulates several models, including one on Groq that has no price
- Prometheus, Grafana and Python images have fixed versions, and Dependabot proposes updates. Grafana no longer downloads newer plugins when it starts

### Fixed

- Dashboards only worked with the metric prefix `demo`. They now work with the prefix of your app, even if it has a dash in it, or with none
- Cost per Hour left out what a model had cost before Prometheus first read it, so a single call looked free. In the first minutes of a new model it could also show too much
- Docker Compose ignored `METRICS_PREFIX` and `SIMULATION_INTERVAL` from the environment
- `track_llm_call`, `track_inference` and `LLMMetrics.track` recorded `async` functions as instant and always successful. So were methods that return a coroutine, such as `AsyncOpenAI().chat.completions.create`
- Calls cancelled by an `asyncio` timeout were counted as successful
- `track_call` and `record_call` raised a `TypeError` if a token count was `None` and the model had a price. `None` now counts as 0
- Error panels showed "No data" until the first error and missed the first error of every type. The first request now also exports an error count, which is 0 if it succeeded
- Agent Response Times showed bars without agent names, and Agent Status did not colour the error column
- The Token Usage legend added up rates and called the result a total
- Model Versions could cut off the name of a model
- `/api/simulate` did not record the errors, fallbacks and iterations of the agents it simulated

## [0.1.0] - 2026-05-08

### Added

- Three Grafana dashboards for API usage, prediction performance and agent orchestration
- Python collectors for request counts, token usage, cost, latency, accuracy, drift and routing decisions
- A context manager for recording tokens and latency, plus a decorator for recording request latency and errors
- One-command Docker Compose stack bundling Prometheus, Grafana, and a demo FastAPI app exposing `/metrics`
- Auto-provisioned Grafana datasource and dashboards (no manual import needed) accessible without login on startup
- Demo simulation endpoint (`/api/simulate`) for generating sample request and routing metrics
- Configurable metric prefix (`METRICS_PREFIX`) and simulation cadence (`SIMULATION_INTERVAL`) via environment variables
- Documentation and code examples covering library integration, custom metric prefixes, and embedding the metrics modules in user applications
