"""The sample dashboard and alert rules use only metrics the control plane exposes."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from tests.support.storage import partial_storage

from cloud_agent.bootstrap.background_loops import LoopState
from cloud_agent.bootstrap.loops import MAIN_LOOPS
from cloud_agent.bootstrap.readiness import ESSENTIAL_LOOPS, LONGEST_WITHOUT_A_SUCCESSFUL_PASS_S
from cloud_agent.domain.execution import FAILED, TERMINAL_STATES
from cloud_agent.domain.metrics import (
    BackgroundQueue,
    DeploymentReading,
    HostSlots,
    HostSuccesses,
    PoolUsage,
    QueueFigures,
)
from cloud_agent.metrics.http import CLIENT_DISCONNECT, HTTP_DURATION, HTTP_REQUESTS
from cloud_agent.metrics.listener import build_registry
from cloud_agent_shared.host_loops import HOST_LOOPS

_MONITORING = Path(__file__).resolve().parents[2] / "deploy/monitoring"
_DASHBOARD = _MONITORING / "grafana-dashboard.json"
_RULES = _MONITORING / "prometheus-alerts.yml"

#: Prometheus adds these to every series it scrapes.
_TARGET_LABELS = {"job", "instance"}

_STRING = r'"(?:[^"\\]|\\.)*"'
_SELECTOR = re.compile(rf"\b(cloud_agent_\w+)\s*(?:\{{((?:{_STRING}|[^}}\"])*)\}})?")
_MATCHER = re.compile(rf"(\w+)\s*(?:=~|!~|!=|=)\s*{_STRING}")
_GROUPING = re.compile(r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\(([^)]*)\)")


@cache
def _exposed() -> tuple[dict[str, set[str]], set[str]]:
    """Every metric of the registry behind ``/metrics`` with its labels, and which are histograms.

    A metric shows its labels only with a value, so each gets one.
    """
    now = datetime(2026, 1, 1, tzinfo=UTC)
    reading = DeploymentReading(
        read_at=now,
        queued=0,
        oldest_wait_s=0.0,
        hosts=(HostSlots("host", 1, 0),),
        turns=(),
        successes=(HostSuccesses("host", 0.0, {"claims": 0.0}),),
    )

    async def read_deployment(**_asked: Any) -> DeploymentReading:
        return reading

    async def read_background_queues(**_limit: Any) -> tuple[QueueFigures, ...]:
        return (QueueFigures(BackgroundQueue.FORKS, 0, 0.0, 0),)

    source = SimpleNamespace(
        pool_usage=lambda: PoolUsage(in_use=0, size=1),
        read_deployment=read_deployment,
        read_background_queues=read_background_queues,
    )
    loops = SimpleNamespace(states=lambda: [LoopState("loop", True, 0)])
    registry, deployment = build_registry(
        partial_storage(metrics=source), loops, certificate_end=now
    )
    asyncio.run(deployment.refresh())
    HTTP_REQUESTS.labels("/monitoring-samples", "GET", "2xx")
    HTTP_DURATION.labels("/monitoring-samples", "GET")

    metrics: dict[str, set[str]] = {}
    histograms = set()
    for family in registry.collect():
        if family.type == "histogram":
            histograms.add(family.name)
        for sample in family.samples:
            name = family.name if family.type == "histogram" else sample.name
            metrics.setdefault(name, set()).update(sample.labels.keys() - {"le"})
    return metrics, histograms


def _problems(expr: str, shown_labels: frozenset[str] = frozenset()) -> list[str]:
    """What ``expr``, and the labels its result is shown with, use that does not exist."""
    metrics, histograms = _exposed()
    problems = []
    available = set(_TARGET_LABELS)
    selectors = _SELECTOR.findall(expr)
    for series, matchers in selectors:
        base = re.sub(r"_(bucket|sum|count)$", "", series)
        name = base if base in histograms else series
        if name not in metrics or (name in histograms and series == name):
            problems.append(f"unknown series {series}")
            continue
        labels = metrics[name] | _TARGET_LABELS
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


def test_the_dashboard_uses_only_exposed_metrics_and_labels() -> None:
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


def test_the_alerts_use_only_exposed_metrics_and_labels() -> None:
    """Each expression, and the labels its texts print."""
    alerts = _alerts()
    assert alerts
    problems = []
    for alert in alerts:
        shown = frozenset(re.findall(r"\$labels\.(\w+)", " ".join(alert["annotations"].values())))
        problems += _problems(alert["expr"], shown)
    assert problems == []


@pytest.mark.parametrize("name", ["CloudAgentApiErrors", "CloudAgentApiSlow"])
def test_the_api_alerts_read_only_the_control_plane(name: str) -> None:
    """A relay's requests are as slow, and fail as often, as the provider behind it."""
    [alert] = [alert for alert in _alerts() if alert["alert"] == name]
    selectors = _SELECTOR.findall(alert["expr"])
    assert selectors
    for series, matchers in selectors:
        assert re.search(r'(?:^|,)\s*job="cloud-agent"\s*(?:,|$)', matchers), series


def test_the_database_pool_alert_covers_every_process_and_names_the_one_it_means() -> None:
    """The API and each relay have a pool of their own, told apart only by the scrape job."""
    [alert] = [alert for alert in _alerts() if alert["alert"] == "CloudAgentDatabasePoolWaiting"]
    selectors = _SELECTOR.findall(alert["expr"])
    assert selectors
    assert all("job" not in _MATCHER.findall(matchers) for _series, matchers in selectors)
    for text in ("summary", "description"):
        assert "{{ $labels.job }}" in alert["annotations"][text], text


def test_the_failing_loop_alert_leaves_out_only_real_loops_and_no_essential_one() -> None:
    """A loop that is renamed must not come under a limit its passes are too far apart for."""
    [alert] = [a for a in _alerts() if a["alert"] == "CloudAgentBackgroundLoopFailing"]
    [left_out] = re.findall(r'loop!~"([^"]*)"', alert["expr"])
    names = set(left_out.split("|"))
    assert names < {loop.name for loop in MAIN_LOOPS}
    assert not names & ESSENTIAL_LOOPS
    [limit] = re.findall(r"> (\d+)$", alert["expr"].strip())
    assert int(limit) > max(LONGEST_WITHOUT_A_SUCCESSFUL_PASS_S.values())


def test_turns_by_host_leave_out_those_that_no_host_ran() -> None:
    """Their ``host`` is empty, and they would look like one more host that fails."""
    [alert] = [a for a in _alerts() if a["alert"] == "CloudAgentHostTurnsFailing"]
    panels = [
        target["expr"] for panel in _dashboard()["panels"] for target in panel.get("targets", [])
    ]
    queries = [
        query
        for query in (alert["expr"], *panels)
        if "cloud_agent_turns_finished_total" in query and re.search(r"by \([^)]*\bhost\b", query)
    ]
    assert len(queries) == 3
    for query in queries:
        for series, matchers in _SELECTOR.findall(query):
            assert series == "cloud_agent_turns_finished_total"
            assert 'host!=""' in matchers, query
        # The failures are a part of the same turns, over the same time.
        assert set(re.findall(r'result="(\w+)"', query)) == {FAILED} < set(TERMINAL_STATES)
        assert re.findall(r"\[(\w+)\]", query) == ["30m"] * query.count("increase(")


def test_a_silent_host_is_reported_once_and_not_for_each_of_its_loops() -> None:
    """Both alerts agree on when a host is silent, and one of them covers every loop."""
    rules = {alert["alert"]: alert["expr"] for alert in _alerts()}
    silent = " ".join(rules["CloudAgentHostSilent"].split())
    failing = " ".join(rules["CloudAgentHostLoopFailing"].split())
    series = "cloud_agent_host_loop_last_success_timestamp_seconds"
    assert silent == f'time() - {series}{{loop="heartbeat"}} > 300'
    assert failing == (
        f'(time() - {series}{{loop!="heartbeat"}} > 900) unless on (job, instance, host) ({silent})'
    )


def _severities(alert: dict[str, Any]) -> list[str]:
    """What a rule can set: one severity, or one for the loops its template names and another."""
    severity = alert["labels"]["severity"]
    chosen = re.fullmatch(r"\{\{ if .+ \}\}(\w+)\{\{ else \}\}(\w+)\{\{ end \}\}", severity)
    return [severity] if chosen is None else list(chosen.groups())


def test_a_loop_of_a_host_that_holds_up_no_turn_only_warns() -> None:
    [alert] = [alert for alert in _alerts() if alert["alert"] == "CloudAgentHostLoopFailing"]
    assert _severities(alert) == ["warning", "critical"]
    severity = alert["labels"]["severity"]
    assert severity.startswith("{{ if eq $labels.loop ")
    named = set(re.findall(r'"(\w+)"', severity))
    assert named == {"member_samples", "sign_in_reaper", "terminal_reaper"}
    assert named < set(HOST_LOOPS)


def test_an_abandoned_request_is_in_no_share_of_failed_requests() -> None:
    """It got no answer, so many of them must not make failures look rarer."""
    queries = [alert["expr"] for alert in _alerts()]
    queries += [
        target["expr"] for panel in _dashboard()["panels"] for target in panel.get("targets", [])
    ]
    shares = [
        query
        for query in queries
        if 'status_class="5xx"' in query and re.search(r"/ \(?sum", query)
    ]
    assert len(shares) == 3
    for query in shares:
        matched = [
            matchers
            for series, matchers in _SELECTOR.findall(query)
            if series == "cloud_agent_http_requests_total"
        ]
        assert matched
        for matchers in matched:
            assert (
                'status_class="5xx"' in matchers
                or f'status_class!="{CLIENT_DISCONNECT}"' in matchers
            ), query


def test_every_exposed_metric_is_on_the_dashboard() -> None:
    """A metric nobody can see is one an operator does not know to ask about."""
    text = _DASHBOARD.read_text(encoding="utf-8")
    assert [name for name in _exposed()[0] if name not in text] == []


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
        assert set(_severities(alert)) <= {"critical", "warning"}, alert["alert"]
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
