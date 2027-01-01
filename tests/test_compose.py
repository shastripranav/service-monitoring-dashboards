"""Safe defaults of the demo stack: local ports, no shared password, fixed versions."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
COMPOSE_FILE = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
SERVICES = yaml.safe_load(COMPOSE_FILE)["services"]


def environment(service):
    return dict(entry.split("=", 1) for entry in SERVICES[service]["environment"])


def test_ports_are_only_open_on_this_machine():
    for name, service in SERVICES.items():
        for port in service["ports"]:
            assert port.startswith("127.0.0.1:"), name


def test_grafana_needs_a_password_and_a_login():
    grafana = environment("grafana")
    # ":?" makes Docker Compose stop with a message if the variable is unset or empty
    assert grafana["GF_SECURITY_ADMIN_PASSWORD"].startswith("${GRAFANA_ADMIN_PASSWORD:?")
    assert not [setting for setting in grafana if setting.startswith("GF_AUTH_ANONYMOUS")]


def test_metrics_prefix_may_be_empty():
    # ":-" instead of "-" would replace an empty prefix with the default as well
    assert environment("demo-app")["METRICS_PREFIX"] == "${METRICS_PREFIX-demo}"


def test_images_are_pinned_to_exact_versions():
    images = [service["image"] for service in SERVICES.values() if "image" in service]
    images += re.findall(r"^FROM (\S+)", (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.M)
    assert len(images) == 3
    for image in images:
        assert re.search(r":v?\d+\.\d+\.\d+(-|$)", image), image


def test_grafana_does_not_replace_its_plugins_at_startup():
    assert environment("grafana")["GF_PLUGINS_PREINSTALL_DISABLED"] == "true"


def test_env_example_lists_exactly_the_settings_that_have_an_effect():
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    documented = set(re.findall(r"^(\w+)=", example, re.M))
    assert documented == set(re.findall(r"\$\{(\w+)", COMPOSE_FILE))
