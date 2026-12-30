"""One address is the same however it is written, and another one never is."""

from __future__ import annotations

import pytest

from cloud_agent.domain.provider_address import provider_address


@pytest.mark.parametrize(
    "written",
    [
        "https://api.example.org/v3",
        " https://API.Example.org/v3/ ",
        "https://api.example.org:443/v3//",
        "HTTPS://api.example.org/v3",
    ],
)
def test_an_address_is_compared_however_it_is_written(written: str) -> None:
    assert provider_address(written) == "https://api.example.org/v3"


@pytest.mark.parametrize(
    "other",
    [
        "http://api.example.org/v3",
        "https://api.example.org:8443/v3",
        "https://api.example.org/V3",
        "https://api.example.org",
        "https://api.example.org.example.net/v3",
        "https://user@api.example.org/v3",
        "https://:word@api.example.org/v3",
        "https://api.example.org/v3?to=elsewhere",
        "https://api.example.org:port/v3",
        "https://[::1]:443/v3",
        "",
        None,
    ],
)
def test_another_address_stays_another(other: str | None) -> None:
    assert provider_address(other) != "https://api.example.org/v3"


def test_an_address_without_a_name_keeps_its_form() -> None:
    assert provider_address("https://[::1]:443/") == "https://[::1]"
    assert provider_address(None) == provider_address("  ") == ""
