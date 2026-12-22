"""The sample dashboard and alert rules use only metrics the control plane agreed to expose.

A query on a name or label that does not exist is not an error in Prometheus:
it returns nothing, so the panel stays empty and the alert never fires.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

_MONITORING = Path(__file__).resolve().parents[2] / "deploy/monitoring"
_DASHBOARD = _MONITORING / "grafana-dashboard.json"
_RULES = _MONITORING / "prometheus-alerts.yml"

#: Every metric the samples may use, with its labels.
_METRICS: dict[str, set[str]] = {
    "cloud_agent_queued_turns": set(),
    "cloud_agent_oldest_queued_turn_age_seconds": set(),
    "cloud_agent_turn_start_wait_seconds": set(),
    "cloud_agent_turns_finished_total": {"result"},
    "cloud_agent_host_slots_used": {"host"},
    "cloud_agent_host_slots_total": {"host"},
    "cloud_agent_http_requests_total": {"route", "method", "status_class"},
    "cloud_agent_http_request_duration_seconds": {"route", "method"},
    "cloud_agent_db_pool_connections_in_use": set(),
    "cloud_agent_db_pool_connections_max": set(),
    "cloud_agent_db_pool_acquire_wait_seconds": set(),
    "cloud_agent_background_loop_up": {"loop"},
    "cloud_agent_background_loop_restarts_total": {"loop"},
}
_HISTOGRAMS = {
    "cloud_agent_turn_start_wait_seconds",
    "cloud_agent_http_request_duration_seconds",
    "cloud_agent_db_pool_acquire_wait_seconds",
}
#: Prometheus adds these to every series it scrapes.
_TARGET_LABELS = {"job", "instance"}

_STRING = r'"(?:[^"\\]|\\.)*"'
_SELECTOR = re.compile(rf"\b(cloud_agent_\w+)\s*(?:\{{((?:{_STRING}|[^}}\"])*)\}})?")
_MATCHER = re.compile(rf"(\w+)\s*(?:=~|!~|!=|=)\s*{_STRING}")
_GROUPING = re.compile(r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\(([^)]*)\)")


def _problems(expr: str, shown_labels: frozenset[str] = frozenset()) -> list[str]:
    """What ``expr``, and the labels its result is shown with, use that does not exist."""
    problems = []
    available = set(_TARGET_LABELS)
    selectors = _SELECTOR.findall(expr)
    for series, matchers in selectors:
        base = re.sub(r"_(bucket|sum|count)$", "", series)
        name = base if base in _HISTOGRAMS else series
        if name not in _METRICS or (name in _HISTOGRAMS and series == name):
            problems.append(f"unknown series {series}")
            continue
        labels = _METRICS[name] | _TARGET_LABELS
        if series.endswith("_bucket"):
            labels = labels | {"le"}
        available |= labels
        used = set(_MATCHER.findall(matchers))
        problems += [f"{series} has no label {label}" for label in sorted(used - labels)]
    if selectors:
        grouped = {
            label.strip()
            for labels in _GROUPING.findall(re.sub(_STRING, '""', expr))
            for label in labels.split(",")
            if label.strip()
        }
        problems += [f"no label {label}" for label in sorted((grouped | shown_labels) - available)]
    return problems


def _dashboard() -> dict[str, Any]:
    return json.loads(_DASHBOARD.read_text(encoding="utf-8"))


def _alerts() -> list[dict[str, Any]]:
    groups = yaml.safe_load(_RULES.read_text(encoding="utf-8"))["groups"]
    return [rule for group in groups for rule in group["rules"]]


def test_the_dashboard_uses_only_agreed_metrics_and_labels() -> None:
    """Each query, its legend, and each variable's query."""
    dashboard = _dashboard()
    targets = [target for panel in dashboard["panels"] for target in panel.get("targets", [])]
    assert targets
    problems = []
    for target in targets:
        legend = frozenset(re.findall(r"\{\{\s*(\w+)\s*\}\}", target["legendFormat"]))
        problems += _problems(target["expr"], legend)
    for variable in dashboard["templating"]["list"]:
        if variable["type"] == "query":
            problems += _problems(variable["query"]["query"])
    assert problems == []


def test_the_alerts_use_only_agreed_metrics_and_labels() -> None:
    """Each expression, and the labels its texts print."""
    alerts = _alerts()
    assert alerts
    problems = []
    for alert in alerts:
        shown = frozenset(re.findall(r"\$labels\.(\w+)", " ".join(alert["annotations"].values())))
        problems += _problems(alert["expr"], shown)
    assert problems == []


def test_every_agreed_metric_is_on_the_dashboard() -> None:
    """A metric nobody can see is one an operator does not know to ask about."""
    text = _DASHBOARD.read_text(encoding="utf-8")
    assert [name for name in _METRICS if name not in text] == []


def test_the_dashboard_can_be_imported_beside_any_data_source() -> None:
    """Panel ids are unique, and every panel asks the data source the reader picks."""
    panels = _dashboard()["panels"]
    ids = [panel["id"] for panel in panels]
    assert len(ids) == len(set(ids))
    sources = {
        source["datasource"]["uid"]
        for panel in panels
        if panel["type"] != "row"
        for source in (panel, *panel["targets"])
    }
    assert sources == {"${datasource}"}


def test_every_alert_says_what_happened_and_how_urgent_it_is() -> None:
    """Names are unique, and each rule has a severity, a summary and a description."""
    alerts = _alerts()
    names = [alert["alert"] for alert in alerts]
    assert len(names) == len(set(names))
    for alert in alerts:
        assert alert["labels"]["severity"] in {"critical", "warning"}, alert["alert"]
        assert {"summary", "description"} <= alert["annotations"].keys(), alert["alert"]


@pytest.mark.parametrize(
    ("expr", "problem"),
    [
        ("cloud_agent_queue_depth", "unknown series cloud_agent_queue_depth"),
        (
            "cloud_agent_turn_start_wait_seconds",
            "unknown series cloud_agent_turn_start_wait_seconds",
        ),
        (
            "cloud_agent_queued_turns_count",
            "unknown series cloud_agent_queued_turns_count",
        ),
        (
            'cloud_agent_http_requests_total{route=~"/a/{id}", status="5xx"}',
            "cloud_agent_http_requests_total has no label status",
        ),
        ("sum by (user) (cloud_agent_host_slots_used)", "no label user"),
    ],
)
def test_the_check_finds_a_wrong_name_or_label(expr: str, problem: str) -> None:
    """The check itself, on queries that would silently return nothing."""
    assert _problems(expr) == [problem]
