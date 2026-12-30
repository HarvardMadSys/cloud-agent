"""The end of the GitHub relay's certificate is announced before every sandbox loses git."""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from prometheus_client.parser import text_string_to_metric_families
from tests.unit.test_relay_metrics import _Relay

from cloud_agent.relays.github import certificate

pytestmark = pytest.mark.asyncio

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy/control-plane/github-relay-certs.sh"
METRIC = "cloud_agent_github_relay_certificate_end_timestamp_seconds"
NOW = datetime(2026, 6, 1, tzinfo=UTC)


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> tuple[Path, str]:
    """What the script writes and what it says."""
    directory = tmp_path_factory.mktemp("relay")
    result = subprocess.run(["bash", SCRIPT, directory], check=True, capture_output=True, text=True)
    return directory, result.stderr


async def test_the_script_says_when_its_certificate_ends(made) -> None:
    directory, said = made
    end = certificate.certificate_end(directory / "relay.pem")
    assert end is not None
    assert timedelta(days=396) < end - datetime.now(UTC) < timedelta(days=398)
    printed = re.search(r"relay\.pem ends on (.+ GMT)\.", said)
    assert printed is not None, said
    assert datetime.strptime(printed[1], "%b %d %H:%M:%S %Y GMT").replace(tzinfo=UTC) == end


@pytest.mark.parametrize(
    ("name", "accepted"),
    [
        ("DNS:github.com", True),
        ("DNS:api.github.com", True),
        ("DNS:example.com", False),
        ("IP:192.0.2.1", False),
        ("IP:2001:db8::1", False),
        ("DNS:github.com, IP:192.0.2.1", False),
    ],
)
async def test_the_ca_is_trusted_for_githubs_names_and_no_address(
    made, tmp_path, name, accepted
) -> None:
    directory, _said = made
    (tmp_path / "leaf.ext").write_text(f"subjectAltName = {name}\n")

    def openssl(*args: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["openssl", *map(str, args)], cwd=tmp_path, capture_output=True, text=True
        )

    openssl(
        *("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes"),
        *("-subj", "/O=leaf", "-keyout", "leaf.key", "-out", "leaf.csr"),
    ).check_returncode()
    openssl(
        *("x509", "-req", "-in", "leaf.csr", "-CA", directory / "ca.pem"),
        *("-CAkey", directory / "ca.key", "-set_serial", "7", "-days", "1"),
        *("-extfile", "leaf.ext", "-out", "leaf.pem"),
    ).check_returncode()
    verified = openssl("verify", "-CAfile", directory / "ca.pem", "leaf.pem")
    assert (verified.returncode == 0) is accepted, verified.stderr
    assert accepted or "excluded subtree" in verified.stderr or "permitted" in verified.stderr


async def test_a_chain_ends_with_its_first_certificate_to_end(made, tmp_path) -> None:
    directory, _said = made
    chain = tmp_path / "chain.pem"
    chain.write_bytes((directory / "ca.pem").read_bytes() + (directory / "relay.pem").read_bytes())
    assert certificate.certificate_end(chain) == certificate.certificate_end(
        directory / "relay.pem"
    )


async def test_no_certificate_or_an_unreadable_one_has_no_end(tmp_path) -> None:
    assert certificate.certificate_end(tmp_path / "absent.pem") is None
    (tmp_path / "bad.pem").write_text("not a certificate")
    assert certificate.certificate_end(tmp_path / "bad.pem") is None


async def test_the_relay_reads_the_file_that_uvicorn_serves() -> None:
    stack = yaml.safe_load((ROOT / "deploy/control-plane/docker-compose.yml").read_text())
    command = stack["services"]["github-relay"]["command"]
    assert command[command.index("--ssl-certfile") + 1] == str(certificate.RELAY_CERTIFICATE)


@pytest.mark.parametrize(
    ("left", "level", "event"),
    [
        (timedelta(days=31), None, None),
        (timedelta(days=30), logging.WARNING, "agent_github_relay_certificate_ending"),
        (timedelta(0), logging.ERROR, "agent_github_relay_certificate_ended"),
        (timedelta(days=-3), logging.ERROR, "agent_github_relay_certificate_ended"),
    ],
)
async def test_the_last_thirty_days_are_logged(left, level, event, caplog) -> None:
    with caplog.at_level(logging.INFO):
        certificate.warn_of_end(NOW + left, NOW)
    said = [(record.levelno, record.message, record.days_left) for record in caplog.records]
    assert said == ([] if level is None else [(level, event, left.days)])


async def test_a_running_relay_keeps_warning(caplog, monkeypatch) -> None:
    monkeypatch.setattr(certificate, "CHECK_EVERY", timedelta(milliseconds=10))
    before = asyncio.all_tasks()
    async with certificate.certificate_watched(datetime.now(UTC) + timedelta(days=5)):
        async with asyncio.timeout(5):
            while len(caplog.records) < 3:
                await asyncio.sleep(0.01)
    assert asyncio.all_tasks() <= before


async def _scrape(service: str, port: int) -> dict[str, Any]:
    with pytest.MonkeyPatch.context() as patched:
        relay = _Relay(service, port, patched)
        return await _served(relay, port)


async def _served(relay: _Relay, port: int) -> dict[str, Any]:
    async with (
        relay.app.router.lifespan_context(relay.app),
        httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as scraper,
    ):
        text = (await scraper.get("/metrics")).text
    return {
        family.name: family.samples[0].value
        for family in text_string_to_metric_families(text)
        if family.samples
    }


async def test_only_the_github_relay_serves_the_end_of_its_certificate(
    made, monkeypatch, caplog, free_port
) -> None:
    directory, _said = made
    monkeypatch.setattr(certificate, "RELAY_CERTIFICATE", directory / "relay.pem")
    end = certificate.certificate_end()
    assert end is not None
    monkeypatch.setattr(certificate, "WARN_BEFORE", timedelta(days=400))
    assert (await _scrape("github-relay", free_port()))[METRIC] == end.timestamp()
    # The relay itself watches it.
    assert "agent_github_relay_certificate_ending" in caplog.messages
    assert METRIC not in await _scrape("model-relay", free_port())


async def test_the_sample_alert_fires_when_the_log_starts_to_warn() -> None:
    rules = yaml.safe_load((ROOT / "deploy/monitoring/prometheus-alerts.yml").read_text())
    [alert] = [
        rule for group in rules["groups"] for rule in group["rules"] if METRIC in rule["expr"]
    ]
    days = certificate.WARN_BEFORE.days
    assert alert["expr"] == f"{METRIC} - time() < {days} * 86400"
