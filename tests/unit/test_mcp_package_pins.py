"""An import pins a pasted command's package to the release that is current now."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.virtual_clock import VirtualClockLoop

from cloud_agent.mcp import package_pins
from cloud_agent.mcp.config_import import ImportResult, parse_import
from cloud_agent.mcp.launch import LaunchPlanError, check_launch

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from cloud_agent.mcp.config_import import ImportDraft


def _registry(
    monkeypatch: pytest.MonkeyPatch, answer: Callable[[httpx.Request], httpx.Response]
) -> list[str]:
    asked: list[str] = []

    def serve(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return answer(request)

    releases = package_pins.Releases(transport=httpx.MockTransport(serve))
    monkeypatch.setattr(package_pins, "releases", releases)
    return asked


def _npm(version: str) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _request: httpx.Response(200, json={"name": "x", "version": version})


def _pypi(version: str) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _request: httpx.Response(200, json={"info": {"version": version}})


def _draft(command: str, *args: str) -> ImportDraft:
    paste = {"mcpServers": {"server": {"command": command, "args": list(args)}}}
    (draft,) = parse_import(json.dumps(paste)).drafts
    return draft


async def _pin(draft: ImportDraft) -> ImportDraft:
    (pinned,) = (await package_pins.pin_import(ImportResult(drafts=(draft,)))).drafts
    return pinned


async def _pinned(command: str, *args: str) -> ImportDraft:
    return await _pin(_draft(command, *args))


@pytest.mark.parametrize("reference", ["@playwright/mcp"], ids=["bare"])
async def test_a_bare_npm_name_is_pinned_to_its_current_release(
    monkeypatch: pytest.MonkeyPatch, reference: str
) -> None:
    asked = _registry(monkeypatch, _npm("0.0.83"))
    draft = await _pinned("npx", "-y", reference, "--headless")

    assert draft.launch is not None
    assert draft.launch.args == ("-y", "@playwright/mcp@0.0.83", "--headless")
    assert asked == ["https://registry.npmjs.org/@playwright/mcp/latest"]
    assert "pinned to @playwright/mcp 0.0.83, its current release" in draft.warnings
    # What is stored is what the sandbox will accept.
    check_launch(draft.launch)


async def test_an_npm_tag_is_looked_up_as_that_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _registry(monkeypatch, _npm("2.0.0-rc.1"))
    draft = await _pinned("npx", "server@next")

    assert draft.launch is not None and draft.launch.args == ("server@2.0.0-rc.1",)
    assert asked == ["https://registry.npmjs.org/server/next"]


@pytest.mark.parametrize(
    ("args", "pinned", "url"),
    [
        (("Mcp_Server.Fetch",), "Mcp_Server.Fetch==2025.4.7", "mcp-server-fetch"),
        (
            ("--from", "browser-use[cli]", "browser-use", "--mcp"),
            "browser-use[cli]==2025.4.7",
            "browser-use",
        ),
    ],
    ids=["normalized", "extras"],
)
async def test_a_bare_pypi_name_is_pinned_with_double_equals(
    monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...], pinned: str, url: str
) -> None:
    asked = _registry(monkeypatch, _pypi("2025.4.7"))
    draft = await _pinned("uvx", *args)

    assert draft.launch is not None
    assert pinned in draft.launch.args
    assert asked == [f"https://pypi.org/pypi/{url}/json"]
    check_launch(draft.launch)


async def test_a_package_is_pinned_behind_the_options_a_sandbox_takes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _registry(monkeypatch, _pypi("2025.4.7"))
    draft = await _pinned("uvx", "--python", "3.12", "mcp-server-fetch", "--with", "x")

    assert draft.launch is not None
    assert draft.launch.args == ("--python", "3.12", "mcp-server-fetch==2025.4.7", "--with", "x")
    check_launch(draft.launch)
    assert len(asked) == 1


async def test_an_option_a_sandbox_does_not_take_leaves_the_command_as_pasted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _registry(monkeypatch, _pypi("2025.4.7"))
    draft = _draft("uvx", "--with", "other", "mcp-server-fetch")

    assert await _pin(draft) == draft
    assert asked == []
    assert draft.launch is not None
    with pytest.raises(LaunchPlanError, match="--with"):
        check_launch(draft.launch)


async def test_uv_at_syntax_is_rewritten_without_a_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _registry(monkeypatch, _pypi("9.9.9"))
    draft = await _pinned("uvx", "mcp-server-fetch@2025.4.7")

    assert draft.launch is not None and draft.launch.args == ("mcp-server-fetch==2025.4.7",)
    assert asked == []
    assert not any("pinned" in warning for warning in draft.warnings)


@pytest.mark.parametrize(
    ("command", "args"),
    [("npx", ("-y", "@scope/server@1.2.3")), ("uvx", ("server==1.2.3",)), ("node", ("x.js",))],
    ids=["npm", "pypi", "not-a-package"],
)
async def test_an_exact_release_or_a_plain_program_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, command: str, args: tuple[str, ...]
) -> None:
    asked = _registry(monkeypatch, _npm("9.9.9"))
    draft = _draft(command, *args)

    assert await _pin(draft) == draft
    assert asked == []


@pytest.mark.parametrize(
    ("command", "reference", "example"),
    [
        ("npx", "server@^1.2", "server@1.2.3"),
        ("uvx", "server>=1.2", "server==1.2.3"),
        ("uvx", "server@beta", "server==1.2.3"),
    ],
)
async def test_a_range_is_kept_with_what_to_write_instead(
    monkeypatch: pytest.MonkeyPatch, command: str, reference: str, example: str
) -> None:
    asked = _registry(monkeypatch, _npm("9.9.9"))
    draft = await _pinned(command, reference)

    assert draft.launch is not None and draft.launch.args == (reference,)
    assert asked == []
    assert draft.unpinned == f"name one release of server, for example {example}"


async def _longer_than_is_read() -> AsyncIterator[bytes]:
    yield b'{"version": "1.0.0", "readme": "'
    yield b"x" * package_pins.MAX_ANSWER_BYTES
    pytest.fail("the rest of the answer was read")


@pytest.mark.parametrize(
    "answer",
    [
        lambda _request: httpx.Response(404, json={"error": "not found"}),
        lambda _request: httpx.Response(200, json={"version": "latest"}),
        lambda _request: httpx.Response(200, text="not json"),
        lambda _request: httpx.Response(200, content=_longer_than_is_read()),
        lambda request: (_ for _ in ()).throw(httpx.ConnectError("down", request=request)),
    ],
    ids=["unknown", "not-a-release", "unreadable", "too-long", "unreachable"],
)
async def test_a_failed_lookup_keeps_the_paste_and_says_why(
    monkeypatch: pytest.MonkeyPatch, answer: Callable[[httpx.Request], Any]
) -> None:
    _registry(monkeypatch, answer)
    draft = await _pinned("npx", "-y", "@scope/server")

    assert draft.launch is not None and draft.launch.args == ("-y", "@scope/server")
    assert "could not be looked up" in (draft.unpinned or "")


@pytest.mark.parametrize(
    "reference",
    [
        "s\u00e9rver",
        "@" + "s" * 100 + "/" + "n" * 113,
        "server\n@latest",
    ],
    ids=["accented", "scoped-past-214", "newline"],
)
async def test_a_name_npm_would_not_publish_is_kept_without_a_lookup(
    monkeypatch: pytest.MonkeyPatch, reference: str
) -> None:
    """npm publishes ASCII names of at most 214 characters, the scope included."""
    asked = _registry(monkeypatch, _npm("1.0.0"))
    draft = await _pinned("npx", "-y", reference)

    assert draft.launch is not None and draft.launch.args == ("-y", reference)
    assert asked == []


async def test_a_name_as_long_as_npm_takes_is_looked_up(monkeypatch: pytest.MonkeyPatch) -> None:
    longest = "@" + "s" * 100 + "/" + "n" * 112
    asked = _registry(monkeypatch, _npm("1.0.0"))
    draft = await _pinned("npx", longest)

    assert draft.launch is not None and draft.launch.args == (f"{longest}@1.0.0",)
    assert asked == [f"https://registry.npmjs.org/{longest}/latest"]


@pytest.mark.parametrize("ecosystem", ["pypi"])
async def test_a_name_too_long_for_a_url_is_not_found_rather_than_raised(ecosystem: str) -> None:
    """``current`` never raises, and httpx builds no URL over 65,536 characters."""
    asked: list[str] = []

    def serve(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, json={"version": "1.0.0", "info": {"version": "1.0.0"}})

    releases = package_pins.Releases(transport=httpx.MockTransport(serve))
    assert await releases.current(ecosystem, "a" * 70_000, "latest") is None
    assert asked == []


async def test_a_found_release_is_reused_for_a_while(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]
    asked: list[str] = []

    def serve(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, json={"version": f"1.0.{len(asked)}"})

    releases = package_pins.Releases(transport=httpx.MockTransport(serve), clock=lambda: now[0])
    assert await releases.current("npm", "server", "latest") == "1.0.1"
    assert await releases.current("npm", "server", "latest") == "1.0.1"
    now[0] = package_pins.CACHE_S + 1
    assert await releases.current("npm", "server", "latest") == "1.0.2"
    assert len(asked) == 2


async def test_an_import_pins_each_command_and_leaves_an_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _registry(monkeypatch, _npm("3.1.0"))
    paste = {
        "mcpServers": {
            "github": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"]},
            "docs": {"url": "https://docs.example.com/mcp"},
        }
    }
    result = await package_pins.pin_import(parse_import(json.dumps(paste)))

    drafts = {draft.label: draft for draft in result.drafts}
    github, docs = drafts["github"], drafts["docs"]
    assert github.launch is not None
    assert github.launch.args == ("-y", "@modelcontextprotocol/server-github@3.1.0")
    assert docs.url == "https://docs.example.com/mcp" and docs.launch is None


def _servers(count: int, *args: str) -> dict[str, Any]:
    return {
        "mcpServers": {
            f"server-{i:02d}": {"command": "npx", "args": [*args, f"package-{i:02d}"]}
            for i in range(count)
        }
    }


async def test_each_package_is_looked_up_once_however_many_servers_name_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each server keeps its own spelling and note; PyPI names match in PEP 503 form."""

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/next"):
            return httpx.Response(503)
        if request.url.host == "pypi.org":
            return httpx.Response(200, json={"info": {"version": "2.0.0"}})
        return httpx.Response(200, json={"version": "1.4.0"})

    asked = _registry(monkeypatch, answer)
    paste = {
        "mcpServers": {
            "bare": {"command": "npx", "args": ["-y", "@scope/server"]},
            "latest": {"command": "npx", "args": ["@scope/server@latest", "--flag"]},
            "next": {"command": "npx", "args": ["@scope/server@next"]},
            "next-again": {"command": "npx", "args": ["-y", "@scope/server@next"]},
            "dashes": {"command": "uvx", "args": ["mcp-server-fetch"]},
            "underscores": {"command": "uvx", "args": ["mcp_server_fetch"]},
            "extras": {"command": "uvx", "args": ["MCP.Server.Fetch[cli]"]},
        }
    }
    result = await package_pins.pin_import(parse_import(json.dumps(paste)))

    assert sorted(asked) == [
        "https://pypi.org/pypi/mcp-server-fetch/json",
        "https://registry.npmjs.org/@scope/server/latest",
        "https://registry.npmjs.org/@scope/server/next",
    ]
    unknown = (
        "the current release of @scope/server could not be looked up; "
        "name one, for example @scope/server@1.2.3"
    )
    npm_note = "pinned to @scope/server 1.4.0, its current release"
    shown = {
        d.label: (d.launch and d.launch.args, d.unpinned or d.warnings[-1]) for d in result.drafts
    }
    assert shown == {
        "bare": (("-y", "@scope/server@1.4.0"), npm_note),
        "latest": (("@scope/server@1.4.0", "--flag"), npm_note),
        "next": (("@scope/server@next",), unknown),
        "next-again": (("-y", "@scope/server@next"), unknown),
        "dashes": (
            ("mcp-server-fetch==2.0.0",),
            "pinned to mcp-server-fetch 2.0.0, its current release",
        ),
        "underscores": (
            ("mcp_server_fetch==2.0.0",),
            "pinned to mcp_server_fetch 2.0.0, its current release",
        ),
        "extras": (
            ("MCP.Server.Fetch[cli]==2.0.0",),
            "pinned to MCP.Server.Fetch 2.0.0, its current release",
        ),
    }


def test_each_lookup_waits_at_most_the_time_left(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stalled lookup ends through its own timeout by the deadline; none starts after."""
    monkeypatch.setattr(package_pins, "LOOKUP_DEADLINE_S", 0.5)
    timeouts: list[float] = []

    async def stalled(request: httpx.Request) -> httpx.Response:
        timeout = request.extensions["timeout"]
        timeouts.append(timeout["connect"])
        await asyncio.sleep(timeout["read"])  # what httpx does with an answer that never comes
        raise httpx.ReadTimeout("timed out", request=request)

    releases = package_pins.Releases(transport=httpx.MockTransport(stalled))
    monkeypatch.setattr(package_pins, "releases", releases)

    async def pin() -> tuple[ImportResult, float]:
        result = await package_pins.pin_import(parse_import(json.dumps(_servers(12))))
        return result, asyncio.get_running_loop().time()

    # On this clock only the waits take time. A real one also runs while the process builds its
    # TLS context, or stands still, and may reach the deadline before the lookups start.
    with asyncio.Runner(loop_factory=VirtualClockLoop) as runner:
        result, took_s = runner.run(pin())

    assert took_s == pytest.approx(0.5)
    assert len(timeouts) == package_pins.CONCURRENT_LOOKUPS
    assert all(0 < timeout <= 0.5 for timeout in timeouts)
    assert all("could not be looked up" in (draft.unpinned or "") for draft in result.drafts)


async def test_a_release_found_recently_is_answered_before_any_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An import looks up at most ``MAX_LOOKUPS`` packages; the rest keep their paste."""
    asked = _registry(monkeypatch, _npm("1.0.0"))
    limit = package_pins.MAX_LOOKUPS
    paste = _servers(limit + 4)
    servers = list(paste["mcpServers"])
    recent = {"mcpServers": {name: paste["mcpServers"][name] for name in servers[-2:]}}
    await package_pins.pin_import(parse_import(json.dumps(recent)))
    asked.clear()

    def pinned(result: ImportResult) -> set[str]:
        found: set[str] = set()
        for draft in result.drafts:
            package = draft.label.replace("server", "package")
            assert draft.launch is not None
            if draft.launch.args == (f"{package}@1.0.0",):
                found.add(draft.label)
            else:
                assert draft.launch.args == (package,)
                assert "could not be looked up" in (draft.unpinned or "")
        return found

    result = await package_pins.pin_import(parse_import(json.dumps(paste)))
    assert len(asked) == limit
    assert pinned(result) == {*servers[:limit], *servers[-2:]}

    monkeypatch.setattr(package_pins, "LOOKUP_DEADLINE_S", 0.0)
    result = await package_pins.pin_import(parse_import(json.dumps(paste)))
    assert len(asked) == limit
    assert pinned(result) == {*servers[:limit], *servers[-2:]}


async def test_lookups_end_at_the_deadline_and_keep_what_was_pasted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A lookup its own timeout does not end is stopped soon after the deadline."""
    monkeypatch.setattr(package_pins, "LOOKUP_DEADLINE_S", 0.5)
    monkeypatch.setattr(package_pins, "LOOKUP_BACKSTOP_S", 0.05)
    asked: list[str] = []

    async def slow(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        await asyncio.sleep(3600)
        return httpx.Response(200, json={"version": "1.0.0"})

    releases = package_pins.Releases(transport=httpx.MockTransport(slow))
    monkeypatch.setattr(package_pins, "releases", releases)
    async with asyncio.timeout(5):
        result = await package_pins.pin_import(parse_import(json.dumps(_servers(40, "-y"))))

    assert 0 < len(asked) <= package_pins.CONCURRENT_LOOKUPS
    for draft in result.drafts:
        assert draft.launch is not None
        assert draft.launch.args == ("-y", draft.label.replace("server", "package"))
        assert "could not be looked up" in (draft.unpinned or "")
