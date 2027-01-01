"""The dashboards may only query metrics that the library exports, whatever the prefix."""

import json
import math
import os
import re
import time
from pathlib import Path

import httpx
import pytest
import yaml
from prometheus_client import CollectorRegistry

from ai_monitor import AgentMetrics, LLMMetrics, ModelMetrics
from ai_monitor.config import COST_PER_TOKEN

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
DASHBOARDS = {
    path.stem: json.loads(path.read_text(encoding="utf-8"))
    for path in sorted((ROOT / "dashboards").glob("*.json"))
}
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL")

each_dashboard = pytest.mark.parametrize("name", DASHBOARDS)
each_prefix = pytest.mark.parametrize("prefix", ["demo", "acme_prod", ""])
needs_running_stack = pytest.mark.skipif(
    not PROMETHEUS_URL, reason="set PROMETHEUS_URL to check a running demo stack"
)


def exported_families(prefix="", healthy=False):
    """Every metric family after some traffic. Healthy means no error and no missing price."""
    registry = CollectorRegistry()

    llm = LLMMetrics(prefix, registry)
    llm.record_call("openai", "gpt-4o", 100, 50, latency_ms=500)
    if not healthy:
        llm.record_call("openai", "not-in-the-price-table", 100, 50, error=True)

    ml = ModelMetrics(prefix, registry)
    ml.record_prediction("sentiment-v2", "2.1.0", latency_seconds=0.05, error=not healthy)
    ml.set_accuracy("sentiment-v2", 0.94)
    ml.set_drift("sentiment-v2", "text_length", 0.1)

    agent = AgentMetrics(prefix, registry)
    agent.record_routing("finance")
    agent.observe_response("finance", 0.5)
    agent.observe_iterations(2)
    if not healthy:
        agent.record_error("finance")
        agent.record_fallback("finance")

    return list(registry.collect())


def exported_names(prefix, healthy=False):
    families = exported_families(prefix, healthy)
    return {sample.name for family in families for sample in family.samples}


def queries(name):
    return [
        (panel["title"], target["expr"])
        for panel in DASHBOARDS[name]["panels"]
        for target in panel["targets"]
    ]


# the panels on counters with an error type
ERROR_QUERIES = [
    (metric, query)
    for metric in ("agent_errors_total", "model_prediction_errors_total")
    for name in DASHBOARDS
    for _, query in queries(name)
    if metric in query
]


def with_prefix(query, prefix):
    return query.replace("${prefix}", f"{prefix}_" if prefix else "")


def metric_names(query):
    """Metric names in a PromQL query, without its labels, ranges, functions and operators."""
    quoted = re.findall(r'\{__name__="(.*?)"', query)
    query = re.sub(r"\{.*?\}|\[.*?\]|\b(by|on|without)\s*\(.*?\)", "", query)
    names = re.findall(r"\b[a-zA-Z_]\w*\b(?!\s*\()", query)
    return {*quoted, *names} - {"and", "or", "unless"}


@each_dashboard
@each_prefix
def test_queries_follow_the_prefix(name, prefix):
    exported = exported_names(prefix)
    for title, query in queries(name):
        used = metric_names(with_prefix(query, prefix))
        assert used, title
        assert used <= exported, title


@each_dashboard
def test_queries_work_with_a_dash_in_the_prefix(name):
    """Outside quotes, my-team_llm_requests_total is a subtraction."""
    for title, query in queries(name):
        unquoted = re.sub(r'"[^"]*"', "", with_prefix(query, "my-team"))
        assert "my-team" not in unquoted, title


@each_dashboard
@each_prefix
def test_prefix_menu_finds_the_prefix(name, prefix):
    """Do what Grafana does: select metric names with the query, then cut out the prefix."""
    menu = {v["name"]: v for v in DASHBOARDS[name]["templating"]["list"]}["prefix"]
    wanted = re.search(r'__name__=~"(.*?)"', menu["query"]["query"]).group(1)
    names = [n for n in exported_names(prefix) if re.fullmatch(wanted, n)]
    options = {re.search(menu["regex"].strip("/"), n).group(1) for n in names}
    assert options == {with_prefix("${prefix}", prefix)}


@each_dashboard
def test_panels_use_the_selected_data_source(name):
    assert "datasource" in [v["name"] for v in DASHBOARDS[name]["templating"]["list"]]
    for panel in DASHBOARDS[name]["panels"]:
        assert panel["datasource"]["uid"] == "${datasource}", panel["title"]


def test_prefix_menu_does_not_remember_an_empty_answer():
    """The browser would cache it for a minute, and a page opened too early would stay empty."""
    config = ROOT / "infra/grafana/provisioning/datasources/datasources.yml"
    source = yaml.safe_load(config.read_text(encoding="utf-8"))["datasources"][0]
    assert source["jsonData"]["cacheLevel"] == "None"


@each_dashboard
def test_panels_have_data_before_the_first_error(name):
    """A series that does not exist yet has no value, so its panel would say "No data"."""
    exported = exported_names("demo", healthy=True)
    for title, query in queries(name):
        missing = metric_names(with_prefix(query, "demo")) - exported
        # the queries for unpriced requests expect that there are usually none
        assert missing <= {"demo_llm_unpriced_requests_total"}, title


def test_llm_error_rate_counts_the_first_error():
    """rate() needs a value from before the error, and only this series starts at 0."""
    query = dict(queries("llm-api-monitor"))["Error Rate"]
    assert '{__name__="${prefix}llm_requests_total", status="error"}' in query


def test_missing_price_does_not_look_like_free_usage():
    panels = dict(queries("llm-api-monitor"))
    cost = {title: query for title, query in panels.items() if "llm_cost_dollars" in query}
    unpriced = '{__name__="${prefix}llm_unpriced_requests_total"}'
    assert cost
    for title, query in cost.items():
        assert re.search(r"unless (last_over_time\()?" + re.escape(unpriced), query), title
    assert f"by (provider, model) ({unpriced})" in panels["Unpriced Requests"]


def test_unpriced_requests_says_none_when_every_model_has_a_price():
    """The metric does not exist then, and "No data" would look like a broken panel."""
    panels = {p["title"]: p for p in DASHBOARDS["llm-api-monitor"]["panels"]}
    unpriced = panels["Unpriced Requests"]
    fallback = ' or on() count({__name__="${prefix}llm_requests_total"}) * 0'
    assert unpriced["targets"][0]["expr"].endswith(fallback)
    zero = unpriced["fieldConfig"]["defaults"]["mappings"][0]["options"]["0"]
    assert zero == {"text": "None", "color": "green"}


def test_cost_per_hour_includes_the_first_call():
    """increase() misses the first value of a counter, so a single call would look free."""
    query = dict(queries("llm-api-monitor"))["Cost per Hour"]
    assert '{__name__="${prefix}llm_cost_dollars_created"}' in query


def test_cost_per_hour_shows_a_model_once_it_has_a_price():
    """Old unpriced readings may only hide a counter that stayed at 0 until the app ended."""
    query = dict(queries("llm-api-monitor"))["Cost per Hour"]
    cost = '{__name__="${prefix}llm_cost_dollars_total"}'
    unpriced = '{__name__="${prefix}llm_unpriced_requests_total"}'
    old_reading = f"last_over_time({unpriced}[1h]) and last_over_time({cost}[1h]) == 0"
    assert f"{old_reading}\n    unless {cost}" in query


def test_cost_per_hour_takes_a_new_counter_in_full():
    """increase() overshoots with few readings, so a new counter may only use it after a restart."""
    query = dict(queries("llm-api-monitor"))["Cost per Hour"]
    cost = '{__name__="${prefix}llm_cost_dollars_total"}'
    assert f"< 3600\n    unless resets({cost}[1h]) > 0\n    or increase({cost}[1h])" in query


def test_error_panels_add_up_the_error_types_first():
    """A new type starts at 1, which rate() cannot see, but the sum of all types started at 0."""
    assert len(ERROR_QUERIES) == 3
    for metric, query in ERROR_QUERIES:
        all_types = f'sum without (error_type) ({{__name__="${{prefix}}{metric}"}})'
        assert f"(rate({all_types}[5m:15s]))" in query


def test_response_time_bars_are_labelled_with_the_agent():
    panels = {p["title"]: p for p in DASHBOARDS["agent-orchestration"]["panels"]}
    bars = panels["Agent Response Times"]
    assert bars["targets"][0]["format"] == "table"
    assert bars["options"]["xField"] == "agent_name"


def test_model_names_fit_into_their_boxes():
    """Grafana sizes the font for the name with the most characters, and a wider one was cut off."""
    panels = {p["title"]: p for p in DASHBOARDS["model-performance"]["panels"]}
    assert panels["Model Versions"]["options"]["text"] == {"valueSize": 24}


@each_dashboard
def test_table_cells_use_a_setting_that_grafana_still_reads(name):
    assert "custom.displayMode" not in json.dumps(DASHBOARDS[name])


@each_dashboard
def test_legends_do_not_add_up_rates(name):
    for panel in DASHBOARDS[name]["panels"]:
        if any("rate(" in target["expr"] for target in panel["targets"]):
            assert "sum" not in panel["options"].get("legend", {}).get("calcs", []), panel["title"]


def test_readme_lists_every_exported_metric():
    listed = {
        (metric, kind, tuple(re.findall(r"`(\w+)`", labels)))
        for metric, kind, labels in re.findall(r"^\| `(\w+)` \| (\w+) \| (.*?) \|", README, re.M)
    }
    exported = {
        (
            family.name + ("_total" if family.type == "counter" else ""),
            family.type,
            tuple(label for label in family.samples[0].labels if label != "le"),
        )
        for family in exported_families()
    }
    assert listed == exported


def test_readme_lists_every_model_with_a_price():
    for provider, models in COST_PER_TOKEN.items():
        names = ", ".join(f"`{model}`" for model in models)
        assert f"| `{provider}` | {names} |\n" in README


@needs_running_stack
def test_every_panel_returns_data_on_a_running_stack():
    prefix = os.getenv("METRICS_PREFIX", "demo")
    waiting = {(name, title, query) for name in DASHBOARDS for title, query in queries(name)}
    deadline = time.monotonic() + 90
    while waiting and time.monotonic() < deadline:
        waiting = {panel for panel in waiting if not has_data(with_prefix(panel[2], prefix))}
        time.sleep(1)
    assert not waiting


@needs_running_stack
def test_cost_per_hour_includes_the_first_call_on_a_running_stack():
    """What the app has spent in its first hour is also what it has spent in the last hour."""
    now = time.time()
    [app] = ask('process_start_time_seconds{job="demo-app"}', time=now)
    if now - float(app["value"][1]) > 3600:
        pytest.skip("the demo app has been running for more than an hour")

    def cost_by_model(title):
        query = dict(queries("llm-api-monitor"))[title]
        query = with_prefix(query, os.getenv("METRICS_PREFIX", "demo"))
        return {s["metric"]["model"]: float(s["value"][1]) for s in ask(query, time=now)}

    total = cost_by_model("Cost Breakdown")
    last_hour = cost_by_model("Cost per Hour")
    assert total
    for model, cost in total.items():
        assert last_hour[model] >= cost, model


@needs_running_stack
@pytest.mark.parametrize(
    ("readings", "expected"),
    [
        pytest.param([(900, 0, 900, None)], [], id="no price"),
        pytest.param([(900, 600, 900, None)], [], id="no price, ended"),
        pytest.param([(900, 600, 900, None), (600, 0, 600, 2)], [2], id="price added"),
        pytest.param([(900, 600, 900, None), (600, 300, 600, 2)], [2], id="price added, ended"),
        pytest.param([(900, 600, 900, None), (600, 0, 600, 0)], [0], id="price of 0 added"),
        pytest.param([(10, 5, 10, 0.01), (5, 0, 10, 2.01)], [2.01], id="only two readings"),
        pytest.param([(900, 600, 900, 0), (600, 300, 900, 5), (300, 0, 300, 3)], [8], id="restart"),
        pytest.param([(7200, 0, 7200, 5)], [0], id="nothing spent in the last hour"),
    ],
)
def test_cost_per_hour_of_made_up_readings(readings, expected):
    """Put series with known values into the query and let Prometheus evaluate it.

    A row is (from, until, counter created, cost), in seconds ago and USD. None means no price.
    """
    now = 1_700_000_004  # any fixed time, so the result is always the same
    created, cost, unpriced = [], [], ["vector(0) < 0"]
    for start, end, created_at, dollars in readings:
        during = f"and vector(time()) > {now - start} <= {now - end}"
        created.append(f"vector({now - created_at}) {during}")
        cost.append(f"vector({dollars or 0}) {during}")
        if dollars is None:
            unpriced.append(f"vector(1) {during}")

    query = dict(queries("llm-api-monitor"))["Cost per Hour"]
    for name, parts in [
        ("llm_cost_dollars_created", created),
        ("llm_cost_dollars_total", cost),
        ("llm_unpriced_requests_total", unpriced),
    ]:
        query = fill_in(query, name, " or ".join(parts))
    assert [float(s["value"][1]) for s in ask(query, time=now)] == pytest.approx(expected, rel=0.01)


@needs_running_stack
def test_first_error_of_a_new_type_is_counted():
    now = 1_700_000_004
    no_error = 'label_replace(vector(0), "error_type", "unknown", "", "")'
    a_minute_ago = f"(vector(1) and vector(time()) > {now - 60})"
    new_type = f'label_replace({a_minute_ago}, "error_type", "timeout", "", "")'
    for metric, query in ERROR_QUERIES:
        series = ask(fill_in(query, metric, f"{no_error} or {new_type}"), time=now)
        assert [float(s["value"][1]) * 300 for s in series] == pytest.approx([1], rel=0.1), query


def test_live_check_waits_only_while_prometheus_is_starting(monkeypatch):
    """It answers 503 until it is ready. Any other error, such as 400 for a bad query, is a bug."""
    answer = httpx.Response(503, request=httpx.Request("GET", "http://prometheus"))
    monkeypatch.setattr(httpx, "get", lambda *args, **kwargs: answer)
    assert not has_data("up")

    answer.status_code = 400
    with pytest.raises(httpx.HTTPStatusError):
        has_data("up")


def fill_in(query, metric, series):
    """Replace a metric in a query by a made-up series, so that the right answer is known."""
    metric = f'{{__name__="${{prefix}}{metric}"}}'
    for window in ("5m", "1h"):
        query = query.replace(f"{metric}[{window}]", f"({series})[{window}:5s]")
    return query.replace(metric, f"({series})")


def ask(query, **params):
    response = httpx.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": query, **params})
    response.raise_for_status()
    return response.json()["data"]["result"]


def has_data(query):
    try:
        series = ask(query)
    except httpx.TransportError:
        return False  # Prometheus is still starting
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 503:
            return False  # it already answers, but is not ready
        raise
    return any(not math.isnan(float(s["value"][1])) for s in series)
