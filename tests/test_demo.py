import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from prometheus_client import REGISTRY

from ai_monitor.config import COST_PER_TOKEN
from demo import app as demo
from demo import mock_agents
from demo.mock_llm import MODELS


def total(metric, agent_name=None):
    """Sum a counter over its labels, optionally for just one agent."""
    return sum(
        sample.value
        for family in REGISTRY.collect()
        for sample in family.samples
        if sample.name.endswith(metric)
        and (agent_name is None or sample.labels.get("agent_name") == agent_name)
    )


def test_only_one_simulated_model_has_no_price():
    unpriced = [(p, m) for p, m in MODELS if m not in COST_PER_TOKEN.get(p, {})]
    assert unpriced == [("groq", "openai/gpt-oss-120b")]


@pytest.mark.parametrize("prefix", ["acme", ""])
def test_prefixed_metrics_are_ready_before_traffic(prefix):
    """The demo app reads it once, on import, so this needs a new Python process."""
    code = "import demo.app, prometheus_client as p; print(p.generate_latest().decode())"
    exported = subprocess.check_output(
        [sys.executable, "-c", code],
        cwd=Path(__file__).parent.parent,
        env={**os.environ, "METRICS_PREFIX": prefix},
        text=True,
    )
    pfx = f"{prefix}_" if prefix else ""
    assert f"# HELP {pfx}llm_requests_total " in exported
    for name in mock_agents.AGENTS:
        label = f'agent_name="{name}"'
        assert f'{pfx}agent_routing_total{{{label},from_supervisor="default"}} 0.0' in exported
        assert f'{pfx}agent_errors_total{{{label},error_type="unknown"}} 0.0' in exported
        assert f"{pfx}agent_fallback_total{{{label}}} 0.0" in exported
        assert f"{pfx}agent_response_duration_count{{{label}}} 0.0" in exported


def test_normal_traffic_can_fall_back_without_an_error(monkeypatch):
    monkeypatch.setattr(mock_agents.random, "choices", lambda items, **kw: [items[-1]])
    monkeypatch.setattr(mock_agents.random, "random", lambda: 0.0)
    result = mock_agents.simulate_routing()
    assert result["agent_name"] == "planning"
    assert result["fallback"] and not result["error"]
    assert result["error_type"] is None


async def test_fallback_burst_only_affects_planning():
    def counts():
        return {
            "routes": total("agent_routing_total", "planning"),
            "responses": total("agent_response_duration_count", "planning"),
            "fallbacks": total("agent_fallback_total", "planning"),
            "iterations": total("agent_iterations_total_count"),
            "errors": total("agent_errors_total"),
            "llm": total("llm_requests_total"),
        }

    before = counts()
    transport = httpx.ASGITransport(app=demo.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://demo") as client:
        response = await client.post("/api/simulate?scenario=fallback&count=50")
    assert response.json() == {
        "simulated": 50,
        "types": ["agent"],
        "scenario": "fallback",
        "agent": "planning",
    }
    assert {key: n - before[key] for key, n in counts().items()} == {
        "routes": 50,
        "responses": 50,
        "fallbacks": 50,
        "iterations": 50,
        "errors": 0,
        "llm": 0,
    }


@pytest.mark.parametrize("query", ["count=0", "scenario=fallback&count=101", "scenario=other"])
async def test_invalid_bursts_are_rejected(query):
    transport = httpx.ASGITransport(app=demo.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://demo") as client:
        response = await client.post(f"/api/simulate?{query}")
    assert response.status_code == 422


async def test_burst_records_everything_the_simulation_returns(monkeypatch):
    failed_routing = {
        "agent_name": "finance",
        "latency": 0.5,
        "iterations": 2,
        "error": True,
        "fallback": True,
        "error_type": "timeout",
    }
    monkeypatch.setattr(demo, "simulate_routing", lambda: failed_routing)
    metrics = [
        "llm_requests_total",
        "agent_routing_total",
        "agent_iterations_total_count",
        "agent_errors_total",
        "agent_fallback_total",
    ]
    before = {metric: total(metric) for metric in metrics}

    # calling the app like this does not start its background simulation
    transport = httpx.ASGITransport(app=demo.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://demo") as client:
        burst = await client.post("/api/simulate", params={"count": 3})
        exported = await client.get("/metrics")

    assert burst.json()["simulated"] == 3
    added = {metric: total(metric) - before[metric] for metric in metrics}
    assert added == dict.fromkeys(metrics, 3)
    assert "llm_requests_total{" in exported.text
