"""A failed turn names the title of a proxy's error page, never its markup."""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.test_agent_runner import _Control
from tests.unit.test_turn_stream_endings import _relay

from cloud_agent_host.error_pages import without_page
from cloud_agent_host.runtimes import cut_by_runner

_TITLE = "models.example | 520: Web server is returning an unknown error"
#: As Cloudflare writes it: conditional comments come before the title.
_PAGE = (
    "<!DOCTYPE html>\n"
    + "".join(
        f'<!--[if IE {version}]>    <html class="no-js ie{version} oldie" lang="en-US"> <![endif]-->\n'
        for version in (6, 7, 8)
    )
    + '<!--[if gt IE 8]><!--> <html class="no-js" lang="en-US"> <!--<![endif]-->\n<head>\n'
    + '<meta http-equiv="X-UA-Compatible" content="IE=Edge" />\n' * 6
    + f"<title>{_TITLE}</title>\n</head>\n<body><h1>Error</h1>{'<p>More.</p>' * 400}</body></html>"
)
_NGINX = "<html>\r\n<head><title>502 Bad Gateway</title></head>\r\n<body></body>\r\n</html>\r\n"


@pytest.mark.parametrize(
    ("said", "kept"),
    [
        pytest.param(
            f"unexpected status 520 <unknown status code>: {_PAGE}, url: https://models.example",
            f"unexpected status 520 <unknown status code>: {_TITLE}",
            id="codex",
        ),
        pytest.param(f"520 {_PAGE}", f"520: {_TITLE}", id="pi"),
        pytest.param(_PAGE, _TITLE, id="opencode"),
        pytest.param(_NGINX, "502 Bad Gateway", id="nginx"),
        pytest.param("<html><title>A &amp;\n B</title>", "A & B", id="entity"),
        pytest.param(
            "<html><body>no</body>", "the model provider answered with a web page", id="no title"
        ),
        pytest.param("The key was refused (401).", "The key was refused (401).", id="no page"),
        pytest.param("a < b and <title>", "a < b and <title>", id="other markup"),
    ],
)
def test_a_page_in_a_reason_is_its_title(said: str, kept: str) -> None:
    assert without_page(said) == kept


def _event(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "event", "event_type": event_type, "payload": payload}


def test_a_failed_turn_and_its_retry_notice_show_the_title_of_the_page() -> None:
    control = _Control()
    retry = cut_by_runner({"phase": "api_retry", "attempt": 1, "message": _PAGE}, message=500)
    failure = cut_by_runner({"text": f"520 {_PAGE}"}, text=2000)
    ended = {"kind": "result", "status": "failed", "exit_code": 1}

    outcome = _relay([_event("lifecycle", retry), _event("error", failure), ended], control=control)

    assert outcome.reported_failure == f"agent reported an error: 520: {_TITLE}"
    assert ("lifecycle", {"phase": "api_retry", "attempt": 1, "message": _TITLE}) in control.events
    assert ("error", {"text": f"520: {_TITLE}"}) in control.events


def test_what_a_command_or_an_answer_says_of_a_page_stays() -> None:
    control = _Control()
    spoken = _event("message", {"role": "assistant", "text": _PAGE})
    ended = {"kind": "result", "status": "completed", "exit_code": 0}

    _relay([spoken, ended], control=control)

    assert ("message", {"role": "assistant", "text": _PAGE}) in control.events
