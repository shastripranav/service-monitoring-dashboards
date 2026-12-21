# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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
