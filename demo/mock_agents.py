from __future__ import annotations

import random

AGENTS = {
    "finance": {"weight": 0.40, "latency": (0.3, 1.2)},
    "operations": {"weight": 0.35, "latency": (0.2, 0.8)},
    "planning": {"weight": 0.25, "latency": (0.5, 2.0)},
}

_agent_names = list(AGENTS.keys())
_agent_weights = [AGENTS[a]["weight"] for a in _agent_names]
FALLBACK_AGENT = "planning"


def simulate_routing(*, force_fallback: bool = False) -> dict:
    selected = (
        FALLBACK_AGENT
        if force_fallback
        else random.choices(_agent_names, weights=_agent_weights, k=1)[0]
    )
    cfg = AGENTS[selected]

    latency = random.uniform(*cfg["latency"])
    iterations = random.choices([1, 2, 3, 4, 5], weights=[40, 30, 15, 10, 5], k=1)[0]

    # Planning sometimes returns a generic reply on low confidence, without an exception.
    if selected == FALLBACK_AGENT:
        is_error = False
        is_fallback = force_fallback or random.random() < 0.02
    else:
        is_error = random.random() < 0.03
        is_fallback = is_error and random.random() < 0.5

    return {
        "agent_name": selected,
        "latency": latency,
        "iterations": iterations,
        "error": is_error,
        "fallback": is_fallback,
        "error_type": random.choice(["timeout", "parse_error"]) if is_error else None,
    }
