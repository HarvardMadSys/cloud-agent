"""The standalone edge's connections and answers, and the control plane's logs.

`deploy/control-plane/edge.nginx.conf` splits one hostname between the API and
the web app. What it must get right besides the split (which
`test_deploy_config.py` pins):

- **Connections are reused, and nginx lets go first.** Each upstream keeps idle
  connections, and closes one before the server behind it would: a request
  written to a connection the server is closing fails, and nginx does not
  retry a POST.
- **Streams stay streams.** The SSE routes and the workspace archive are
  neither buffered nor compressed, so each event leaves when it arrives.
- **Everything else is buffered in memory and JSON is gzipped**, except
  pgAdmin's pages, which carry its CSRF token.
- **Routes only a Host calls are not served.** A Host reaches registration,
  claims and each job's calls through its control tunnel; the edge answers
  404 for those prefixes, and only for them.
- **A path reaches the route the browser checked.** A dot segment that an
  escape hides from the browser is refused before nginx resolves it.

And the control plane's Docker logs rotate, while the API keeps the access log
that is the only record of requests that never pass the edge.

- **Each client is recorded as itself.** The edge believes ``X-Forwarded-For``
  only from its local hops, and the control plane believes the edge, which it
  finds by the service name the Compose file gives it.
"""

from __future__ import annotations

import inspect
import json
import math
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.routing import APIRoute
from pydantic import TypeAdapter
from tests.support.storage import partial_storage

from cloud_agent.api._admitted_bodies import AdmittedBodyRoute
from cloud_agent.api._host_paths import HOST_PREFIX, served_path

REPO_ROOT = Path(__file__).resolve().parents[2]
EDGE = REPO_ROOT / "deploy/control-plane/edge.nginx.conf"
COMPOSE = REPO_ROOT / "deploy/control-plane/docker-compose.yml"
HOST_COMPOSE = REPO_ROOT / "deploy/host/docker-compose.sandbox.yml"
API_DOCKERFILE = REPO_ROOT / "deploy/control-plane/Dockerfile"
WEB_DOCKERFILE = REPO_ROOT / "deploy/control-plane/Dockerfile.web"

#: The main API's streams: answers that arrive a piece at a time, which the
#: edge must pass on as they come. The archive and the database backup can be
#: gigabytes, and the others are SSE.
STREAMS = {
    "/v1/admin/database-backup",
    "/v1/changes",
    "/v1/tasks/{task_id}/terminals/open",
    "/v1/tasks/{task_id}/terminals/{terminal_id}/stream",
    "/v1/turns/{turn_id}/trajectory/stream",
    "/v1/tasks/{task_id}/workspace/archive",
    "/v1/subscription-logins/{runtime}/sign-in/{session_id}/stream",
}

#: Node's http server closes an idle connection after `keepAliveTimeout`, 5 s
#: by default, and the web app's standalone `server.js` changes that only when
#: `KEEP_ALIVE_TIMEOUT` (milliseconds) is set.
NODE_KEEP_ALIVE_TIMEOUT_S = 5.0


# --- A small reader for the nginx file --------------------------------------


def _parse(text: str) -> list[tuple[list[str], list | None]]:
    """The file as (arguments, children) pairs; children is None for a directive."""
    tokens = re.findall(r"'[^']*'|\"[^\"]*\"|[{};]|[^\s{};'\"]+", re.sub(r"#[^\n]*", "", text))

    def block(position: int) -> tuple[list, int]:
        items: list = []
        arguments: list[str] = []
        while position < len(tokens):
            token = tokens[position]
            if token == ";":
                items.append((arguments, None))
                arguments = []
            elif token == "{":
                children, position = block(position + 1)
                items.append((arguments, children))
                arguments = []
            elif token == "}":
                return items, position
            else:
                arguments.append(token)
            position += 1
        return items, position

    return block(0)[0]


def _unquote(value: str) -> str:
    return value[1:-1] if value[:1] in {"'", '"'} and value[-1:] == value[:1] else value


def _directives(items: list, name: str) -> list[list[str]]:
    """Each directive called `name` directly in this block, without its name."""
    return [
        arguments[1:] for arguments, children in items if children is None and arguments[0] == name
    ]


def _directive(items: list, name: str) -> list[str] | None:
    found = _directives(items, name)
    assert len(found) <= 1, f"{name} is set {len(found)} times in one block"
    return found[0] if found else None


def _blocks(items: list, *heading: str) -> list[list]:
    return [
        children
        for arguments, children in items
        if children is not None and arguments[: len(heading)] == list(heading)
    ]


def _block(items: list, *heading: str) -> list:
    found = _blocks(items, *heading)
    assert len(found) == 1, f"expected one {' '.join(heading)} block, found {len(found)}"
    return found[0]


#: The part of the pinned image's /etc/nginx/nginx.conf that the edge changes.
_IMAGE_NGINX_CONF = """
user  nginx;
worker_processes  auto;

events {
    worker_connections  1024;
}

http {
    include /etc/nginx/conf.d/*.conf;
}
"""


def _start_edge(tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run the service's command with stand-ins for the image's files and its entrypoint."""
    shell, flag, script = yaml.safe_load(COMPOSE.read_text())["services"]["edge"]["command"]
    assert (shell, flag) == ("sh", "-c")
    (tmp_path / "image.conf").write_text(_IMAGE_NGINX_CONF)
    (tmp_path / "entrypoint").write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    (tmp_path / "entrypoint").chmod(0o755)
    script = script.replace("/etc/nginx/nginx.conf", str(tmp_path / "image.conf"))
    # In the same directory, which a relative `include` starts from.
    script = script.replace("/etc/nginx/edge-main.conf", str(tmp_path / "edge.conf"))
    # The image's entrypoint, which runs /docker-entrypoint.d only for the command `nginx`.
    script = script.replace("/docker-entrypoint.sh", str(tmp_path / "entrypoint"))
    return subprocess.run(
        ["sh", "-c", script.replace("$$", "$")], capture_output=True, text=True, check=True
    )


def test_the_edge_holds_the_streams_of_several_thousand_pages(tmp_path):
    """The image's 1,024 connections per worker are used up by about 500 open pages."""
    started = _start_edge(tmp_path)
    assert started.stdout.splitlines() == [
        *("nginx", "-c", str(tmp_path / "edge.conf"), "-g", "daemon off;")
    ]
    assert not started.stderr
    written = _parse((tmp_path / "edge.conf").read_text())
    connections = _directive(_block(written, "events"), "worker_connections")
    assert connections is not None
    # Nothing else of the image's file changes.
    assert (
        _IMAGE_NGINX_CONF.replace(" 1024;", f"{connections[0]};")
        == (tmp_path / "edge.conf").read_text()
    )
    # Two for each stream, on the smallest machine's two workers.
    assert int(connections[0]) * 2 / 2 >= 5000
    service = yaml.safe_load(COMPOSE.read_text())["services"]["edge"]
    assert service["ulimits"]["nofile"]["soft"] > int(connections[0])


def test_an_edge_that_cannot_write_its_configuration_starts_with_the_image_s(tmp_path):
    """As with an override that makes the container read-only."""
    (tmp_path / "edge.conf").mkdir()
    started = _start_edge(tmp_path)
    assert started.stdout.splitlines() == ["nginx", "-g", "daemon off;"]
    assert "worker_connections stays as in the image" in started.stderr


@pytest.fixture(scope="module")
def edge() -> list:
    return _parse(EDGE.read_text())


@pytest.fixture(scope="module")
def server(edge: list) -> list:
    return _block(edge, "server")


@pytest.fixture(scope="module")
def api(server: list) -> list:
    return _block(server, "location", "/api/")


def _stream_location(api: list) -> tuple[re.Pattern[str], list]:
    regular = [
        (arguments, children)
        for arguments, children in api
        if children is not None
        and arguments[:2] == ["location", "~"]
        and _directive(children, "proxy_buffering") == ["off"]
    ]
    assert len(regular) == 1, "the streams need exactly one location of their own"
    arguments, children = regular[0]
    return re.compile(_unquote(arguments[2])), children


def _locations(items: list, inherited: dict[str, list[str]] | None = None):
    """Every location with the proxy directives it sets or inherits, nested ones included."""
    for arguments, children in items:
        if children is None or arguments[0] != "location":
            continue
        settings = dict(inherited or {})
        for name in ("proxy_http_version",):
            value = _directive(children, name)
            if value is not None:
                settings[name] = value
        headers = _directives(children, "proxy_set_header")
        if headers:
            # nginx inherits proxy_set_header only into a level that sets none.
            settings["proxy_set_header"] = headers
        yield arguments[1:], children, settings
        yield from _locations(children, settings)


# --- Where the servers' idle timeouts come from ------------------------------


def _api_command() -> list[str]:
    text = API_DOCKERFILE.read_text()
    command = re.search(r"^CMD (\[.*?\])", text, re.MULTILINE | re.DOTALL)
    assert command is not None
    return json.loads(command.group(1).replace("\\\n", " "))


def _uvicorn_keep_alive_s() -> float:
    """What the control plane's uvicorn waits before closing an idle connection."""
    command = _api_command()
    if "--timeout-keep-alive" in command:
        return float(command[command.index("--timeout-keep-alive") + 1])
    import uvicorn

    return float(uvicorn.Config(app="cloud_agent.app:create_app").timeout_keep_alive)


def _web_keep_alive_s() -> float:
    """What the web app's Node server waits before closing an idle connection."""
    web = yaml.safe_load(COMPOSE.read_text())["services"]["web"]
    configured = (web.get("environment") or {}).get("KEEP_ALIVE_TIMEOUT")
    image = re.search(r"KEEP_ALIVE_TIMEOUT=(\d+)", WEB_DOCKERFILE.read_text())
    milliseconds = configured or (image.group(1) if image else None)
    return int(milliseconds) / 1000 if milliseconds else NODE_KEEP_ALIVE_TIMEOUT_S


def _seconds(value: str) -> float:
    number, unit = re.fullmatch(r"(\d+)(ms|s|m)?", value).groups()
    return int(number) * {"ms": 0.001, "s": 1, "m": 60, None: 1}[unit]


# --- Connections --------------------------------------------------------------


@pytest.mark.parametrize(
    ("upstream", "server_idle_s"),
    [("cloud_agent_api", _uvicorn_keep_alive_s), ("cloud_agent_web", _web_keep_alive_s)],
)
def test_each_upstream_reuses_connections_and_lets_an_idle_one_go_first(
    edge: list, upstream: str, server_idle_s
) -> None:
    """Without `keepalive` the edge opens a connection per request.

    With it, nginx keeps idle connections for `keepalive_timeout` (60 s unless
    set), while uvicorn and Node close theirs after 5 s. A request nginx writes
    to a connection the server is closing fails, and nginx does not retry a
    POST, so nginx must always close first.
    """
    block = _block(edge, "upstream", upstream)
    idle = _directive(block, "keepalive")
    assert idle is not None and int(idle[0]) > 0, f"{upstream} keeps no idle connections"
    timeout = _directive(block, "keepalive_timeout")
    assert timeout is not None, f"{upstream} keeps idle connections for nginx's default 60 s"
    assert _seconds(timeout[0]) < server_idle_s()


def test_no_request_asks_an_upstream_to_close_its_connection(edge: list, server: list) -> None:
    """A kept-alive upstream connection needs HTTP/1.1 and no `Connection: close`.

    The map turns an upgrade into `Connection: upgrade` and anything else into
    an empty value, which nginx does not send.
    """
    maps = [
        children
        for arguments, children in edge
        if children is not None and arguments == ["map", "$http_upgrade", "$connection_upgrade"]
    ]
    assert len(maps) == 1
    entries = {_unquote(arguments[0]): _unquote(arguments[1]) for arguments, _ in maps[0]}
    assert entries == {"default": "upgrade", "": ""}

    proxied = [entry for entry in _locations(server) if _directive(entry[1], "proxy_pass")]
    assert proxied
    for where, children, settings in proxied:
        target = _directive(children, "proxy_pass")[0]
        assert re.fullmatch(r"http://cloud_agent_(api|web)(/.*)?", target), (where, target)
        assert settings.get("proxy_http_version") == ["1.1"], where
        headers = settings.get("proxy_set_header", [])
        connection = [header for header in headers if header[0] == "Connection"]
        assert connection == [["Connection", "$connection_upgrade"]], where


# --- Buffering and streams ----------------------------------------------------


def test_api_answers_are_buffered_in_memory_and_never_spooled_to_disk(
    edge: list, api: list
) -> None:
    """Buffered, nginx takes a whole answer and frees the upstream connection.

    `proxy_max_temp_file_size 0` keeps that in memory: an answer larger than
    the buffers streams through instead of being written to the container's
    disk with a warning per answer. And nothing may tell nginx to ignore
    `X-Accel-Buffering`, which every SSE answer sends.
    """
    assert _directive(api, "proxy_buffering") in (None, ["on"])
    assert _directive(api, "proxy_max_temp_file_size") == ["0"]
    ignored = " ".join(
        " ".join(arguments)
        for arguments, _ in _walk(edge)
        if arguments[:1] == ["proxy_ignore_headers"]
    )
    assert "X-Accel-Buffering" not in ignored


def _walk(items: list):
    for arguments, children in items:
        yield arguments, children
        if children is not None:
            yield from _walk(children)


def _main_api_routes() -> list[tuple[str, APIRoute]]:
    """Every route of the main listener (port 8000, behind `/api/`), with its full path."""
    from cloud_agent.app import create_app

    def routes(entries, prefix=""):
        for entry in entries:
            if type(entry).__name__ == "_IncludedRouter":
                nested = getattr(entry.include_context, "prefix", "") or ""
                yield from routes(entry.original_router.routes, prefix + nested)
            else:
                yield prefix, entry

    return [
        (prefix + route.path, route)
        for prefix, route in routes(create_app().router.routes)
        if isinstance(route, APIRoute)
    ]


def _main_api_streams() -> set[str]:
    """The routes of the main listener whose endpoints answer with a stream."""
    found = set()
    for path, route in _main_api_routes():
        annotation = inspect.signature(route.endpoint).return_annotation
        if "StreamingResponse" in str(getattr(annotation, "__name__", annotation)):
            found.add(path)
    return found


def test_the_listed_streams_are_every_stream_the_main_api_serves() -> None:
    assert _main_api_streams() == STREAMS


def test_every_stream_is_neither_buffered_nor_compressed(api: list) -> None:
    """Buffered and gzipped, a stream waits for gzip's buffer to fill.

    Measured through the edge: buffered and gzipped, events sent 0.3 s apart all
    arrived at the end; unbuffered, nginx flushes each one as it arrives. The
    stream location turns both off and strips the `/api` prefix, as
    `proxy_pass http://cloud_agent_api/` does for the rest.
    """
    for route in sorted(STREAMS):
        pattern, location = _stream_location(api)
        concrete = re.sub(r"\{[^}]+\}", "0f3c2a9e-1b7d-4e6a-9c58-2d4b7a1e6f90", route)
        assert pattern.fullmatch("/api" + concrete), f"{route} would be buffered and compressed"
        assert not pattern.fullmatch("/api" + concrete + "/x"), (
            "the location should match only the stream"
        )
        assert _directive(location, "proxy_buffering") == ["off"]
        assert _directive(location, "gzip") == ["off"]
        assert _directive(location, "rewrite") == ["^/api(/.*)$", "$1", "break"]
        assert _directive(location, "proxy_pass") == ["http://cloud_agent_api"]


class _Connected:
    async def is_disconnected(self) -> bool:
        return False


async def test_event_streams_also_tell_nginx_not_to_buffer_them() -> None:
    """`X-Accel-Buffering: no` keeps an SSE answer unbuffered on any path.

    It covers a stream the edge's location does not list yet, and a parent
    site's nginx that has no such location at all.
    """
    from cloud_agent.api import _live_stream, changes, turn_stream, workspace
    from cloud_agent.workers.owner_change_signal import OwnerChangeSignal

    owner = {"user_id": "edge-buffering-owner"}

    async def owns_job(**_scope: str) -> bool:
        return True

    store = partial_storage(conversation_queries=SimpleNamespace(owns_job=owns_job))
    turn = await turn_stream.stream_turn_trajectory(
        job_id="j1",
        request=_Connected(),  # type: ignore[arg-type]
        user=owner,
        store=store,
        signal=None,
    )
    change_stream = await changes.stream_owner_changes(
        request=_Connected(),  # type: ignore[arg-type]
        user=owner,
        store=partial_storage(conversation_queries=None),
        signal=OwnerChangeSignal(),
    )
    for response in (turn, change_stream):
        assert response.media_type == "text/event-stream"
        assert response.headers["x-accel-buffering"] == "no"
    # The terminal relay answers with the same headers.
    assert workspace.SSE_HEADERS is _live_stream.SSE_HEADERS


# --- Compression --------------------------------------------------------------


def test_the_api_gzips_json_but_no_stream_or_archive(api: list) -> None:
    """Compression is chosen by content type, so a stream is never compressed.

    `gzip_proxied any`, because nginx's default compresses nothing for a
    request that arrives through a proxy (one with `Via`), which a tunnel or
    load balancer in front may add.
    """
    assert _directive(api, "gzip") == ["on"]
    types = _directive(api, "gzip_types")
    assert types is not None and "application/json" in types
    for never in ("text/event-stream", "application/gzip", "application/octet-stream", "*"):
        assert never not in types, never
    assert _directive(api, "gzip_proxied") == ["any"]
    assert _directive(api, "gzip_vary") == ["on"]


def test_pgadmin_pages_are_never_compressed(api: list) -> None:
    """BREACH reads a secret from a compressed page that reflects the request.

    pgAdmin's pages carry its CSRF token, and nginx compresses `text/html`
    whenever gzip is on, whatever `gzip_types` says.
    """
    location = _block(api, "location", "/api/v1/admin/pgadmin/")
    assert _directive(location, "gzip") == ["off"]
    assert _directive(location, "proxy_pass") == ["http://cloud_agent_api/v1/admin/pgadmin/"]


# --- Paths ----------------------------------------------------------------------

#: Paths with a dot segment that an escape hides from a browser and its
#: Content-Security-Policy, some with the prefix escaped as well. nginx
#: resolves each once it has decoded the path (a backslash, where a proxy
#: reads it as a slash).
HIDDEN_DOT_SEGMENTS = [
    "/api/v1/admin/pgadmin/..%2Fsettings",
    "/api/v1/admin/pgadmin/..%2fsettings",
    "/api/v1/admin/pgadmin/%2E%2E%2Fsettings",
    "/api/v1/admin/pgadmin/..%5Csettings",
    "/api/v1/admin/pgadmin/x%2F..%2F..%2Fsettings",
    "/api/v1/admin/pgadmin/.%2e/settings",
    "/api/v1/admin/pgadmin%2F..%2Fsettings",
    "/api/v1/admin/pgadmi%6E/..%2Fsettings",
    "/%61pi/v1/admin/pgadmin/..%2Fsettings",
    "/api%2Fadmin%2Fagent%2Fpgadmin%2F..%2Fsettings",
    "/api/v1/admin/pgadmin/browser%2F..",
    "/api/v1/admin/pgadmin/browser%2F..?next=%2F",
    # No browser sends a dot segment it can see, and nginx would resolve it.
    "/api/v1/admin/pgadmin/../settings",
]

#: Paths that name what they reach: escapes in the query or in a name, and dots
#: within a name.
PLAIN_PATHS = [
    "/api/v1/admin/pgadmin/",
    "/api/v1/admin/pgadmin/browser/?next=%2F..%2Fsettings",
    "/api/v1/admin/pgadmin/static/js/generated/app.bundle.js",
    "/api/v1/admin/pgadmin/browser/a%2Fb%5Cc%2E",
    "/api/v1/admin/pgadmin/..x/.y/z../...",
    "/.well-known/security.txt",
]


def test_a_dot_segment_hidden_by_an_escape_is_refused_before_any_location() -> None:
    """nginx decodes a path and resolves its dot segments before choosing a location.

    A browser resolves only the dot segments it can see, so `..%2F` under
    pgAdmin's path passes the Content-Security-Policy that keeps pgAdmin there,
    and nginx would send it to another API route. A server-level check runs
    before any location, and it checks every path: the browser and nginx both
    decode escapes in the prefix too.
    """
    server = _block(_parse(EDGE.read_text()), "server")
    checks = [
        (arguments, children)
        for arguments, children in server
        if children is not None and arguments[0] == "if"
    ]
    assert len(checks) == 1, "one check, in the server block itself"
    arguments, children = checks[0]
    assert arguments[1:3] == ["($request_uri", "~*"], "the raw path, before nginx decodes it"
    assert arguments[4:] == [")"]
    assert children == [(["return", "400"], None)]
    pattern = re.compile(_unquote(arguments[3]), re.IGNORECASE)
    for path in HIDDEN_DOT_SEGMENTS:
        assert pattern.search(path), path
    for path in PLAIN_PATHS:
        assert not pattern.search(path), path


# --- Routes only a Host calls -------------------------------------------------

#: Where the main API serves the routes only a Host calls. The edge refuses
#: these prefixes: a Host reaches them through its control tunnel.
HOST_ONLY_PREFIXES = ("/v1/agent/worker/", "/v1/agent/host/", "/v1/agent/hosts/")


def _host_authenticated(route: APIRoute) -> bool:
    """Whether only a Host can call this route: by enrollment, host credential or job token."""
    from cloud_agent.api.hosts import authenticate_host

    host_checks = {authenticate_host}

    def depends_on_host(dependant) -> bool:
        return any(
            dependency.call in host_checks or depends_on_host(dependency)
            for dependency in dependant.dependencies
        )

    def spends_enrollment(dependant) -> bool:
        # Registration: the request body carries a one-time enrollment token.
        return any(
            "enroll_token" in getattr(parameter.field_info.annotation, "model_fields", {})
            for parameter in dependant.body_params
        )

    def reads_job_token(dependant) -> bool:
        # A job's calls check its worker token, in the endpoint or a dependency.
        calls = [route.endpoint, *(dependency.call for dependency in _dependencies(dependant))]
        return any(
            callable(call) and "worker_claims(" in inspect.getsource(call)
            for call in calls
            if inspect.isfunction(call) or inspect.ismethod(call)
        )

    return (
        depends_on_host(route.dependant)
        or spends_enrollment(route.dependant)
        or reads_job_token(route.dependant)
    )


def _dependencies(dependant):
    for dependency in dependant.dependencies:
        yield dependency
        yield from _dependencies(dependency)


def test_every_route_a_host_authenticates_is_under_a_host_only_prefix() -> None:
    """A new Host route outside these prefixes would be served at the edge."""
    outside = [
        path
        for path, route in _main_api_routes()
        if _host_authenticated(route) and not path.startswith(HOST_ONLY_PREFIXES)
    ]
    assert outside == []


def test_every_host_route_answers_under_the_one_prefix() -> None:
    """Hosts change to it a release after the control plane takes it."""
    former = [path for path, _route in _main_api_routes() if path.startswith(HOST_ONLY_PREFIXES)]
    under_one = {
        HOST_PREFIX + path.removeprefix(prefix): path
        for path in former
        for prefix in HOST_ONLY_PREFIXES
        if path.startswith(prefix)
    }
    assert len(under_one) == len(set(former))
    assert {path: served_path(path) for path in under_one} == under_one
    # No route of anyone else's is there, since the edge refuses all of it.
    assert [path for path, _route in _main_api_routes() if path.startswith(HOST_PREFIX)] == []


def test_the_host_only_prefixes_hold_no_route_a_browser_calls() -> None:
    """The edge refuses the whole prefix, so a user route there would be unreachable."""
    routes = [
        (path, route) for path, route in _main_api_routes() if path.startswith(HOST_ONLY_PREFIXES)
    ]
    assert routes, "the main API serves no Host route"
    assert [path for path, route in routes if not _host_authenticated(route)] == []


#: What only the edge itself asks the API. A question added here needs a refusal of its own.
EDGE_QUESTIONS = (
    "/v1/session/file-save-access",
    "/v1/admin/compute-deployment-profiles/access",
)


def _refusals(items: list) -> list[str]:
    """The prefixes of the locations inside `/api/` that answer 404 without a proxy."""
    found = []
    for arguments, children in items:
        if children is None or arguments[0] != "location":
            continue
        if (
            _directive(children, "proxy_pass") is None
            and (_directive(children, "return") or [""])[0] == "404"
        ):
            if arguments[1:] in [["=", "/api" + path] for path in EDGE_QUESTIONS]:
                continue
            # `^~` ends nginx's search at this prefix: no regex can take the path.
            assert arguments[1:2] == ["^~"] and len(arguments) == 3, (
                f"a refusal is a `location ^~ <prefix>`: {arguments}"
            )
            found.append(arguments[2])
    return found


def _regex_locations(items: list):
    """Each `location ~` or `location ~*` directly in this block, as a compiled pattern."""
    for arguments, children in items:
        if children is not None and arguments[:1] == ["location"] and arguments[1] in {"~", "~*"}:
            flags = re.IGNORECASE if arguments[1] == "~*" else 0
            yield re.compile(_unquote(arguments[2]), flags)


def test_the_edge_refuses_every_host_route_and_no_other() -> None:
    """Each Host route gets the 404, and nothing else does.

    nginx first picks the longest prefix location, then lets a matching regex
    location win unless that prefix is `^~`. A server-level regex is checked
    before `/api/` is entered at all, so none may match a Host route; inside
    `/api/` the refusals' `^~` rules regexes out.
    """
    server = _block(_parse(EDGE.read_text()), "server")
    api_block = _block(server, "location", "/api/")
    refused = _refusals(api_block)
    assert sorted(refused) == sorted(
        "/api" + prefix for prefix in (HOST_PREFIX, *HOST_ONLY_PREFIXES)
    )
    host_paths = []
    for path, _route in _main_api_routes():
        concrete = "/api" + re.sub(r"\{[^}]+\}", "0f3c2a9e", path)
        assert concrete.startswith(tuple(refused)) == path.startswith(HOST_ONLY_PREFIXES), path
        if path.startswith(HOST_ONLY_PREFIXES):
            host_paths.append(concrete)
    assert host_paths
    for pattern in _regex_locations(server):
        for concrete in host_paths:
            assert not pattern.search(concrete), f"{pattern.pattern} takes {concrete} first"


def test_the_edge_s_own_questions_are_closed_to_everybody_else() -> None:
    server = _block(_parse(EDGE.read_text()), "server")
    served = {path for path, _route in _main_api_routes()}
    for path in EDGE_QUESTIONS:
        assert path in served
        closed = _block(_block(server, "location", "/api/"), "location", "=", "/api" + path)
        assert (_directive(closed, "return") or [""])[0] == "404"
    asked = [
        proxied[0].removeprefix("http://cloud_agent_api")
        for arguments, children in server
        if children is not None
        and _directive(children, "internal") == []
        and (proxied := _directive(children, "proxy_pass"))
    ]
    assert sorted(asked) == sorted(EDGE_QUESTIONS)


# --- Large bodies ---------------------------------------------------------------

#: What the edge accepts for a route that names no larger limit: nginx's own default.
MIB = 1024 * 1024


def _depends_on(route: APIRoute) -> set:
    """Every function among the route's dependencies, the nested ones included."""
    found, todo = set(), [route.dependant]
    while todo:
        dependant = todo.pop()
        found.add(dependant.call)
        todo.extend(dependant.dependencies)
    return found


def _most_characters(schema: dict, definitions: dict, seen: tuple[str, ...] = ()) -> float:
    """The most text a value of this JSON schema holds; infinite when nothing bounds it."""
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        if name in seen:
            return math.inf
        return _most_characters(definitions[name], definitions, (*seen, name))
    for choice in ("anyOf", "oneOf", "allOf"):
        if choice in schema:
            return max(_most_characters(each, definitions, seen) for each in schema[choice])
    kind = schema.get("type")
    if kind in {"integer", "number", "boolean", "null"} or {"enum", "const"} & schema.keys():
        return 0
    if kind == "string":
        return schema.get("maxLength", math.inf)
    if kind == "array":
        each = _most_characters(schema.get("items", {}), definitions, seen)
        return schema.get("maxItems", math.inf) * max(each, 1)
    if kind == "object" and "properties" in schema:
        fields = schema["properties"].values()
        return sum(_most_characters(field, definitions, seen) for field in fields)
    return math.inf


def test_a_route_that_takes_more_than_a_mebibyte_confirms_its_caller_first() -> None:
    """FastAPI alone reads and parses a body before it runs the access check.

    A route with a field that nothing bounds is held to 1 MiB by the edge.
    """
    unconfirmed = []
    for path, route in _main_api_routes():
        if route.body_field is None or path.startswith(HOST_ONLY_PREFIXES):
            continue
        schema = TypeAdapter(route.body_field.field_info.annotation).json_schema()
        most = _most_characters(schema, schema.get("$defs", {}))
        if MIB < most < math.inf and not isinstance(route, AdmittedBodyRoute):
            unconfirmed.append(path)
    assert unconfirmed == []


def test_the_edge_takes_a_large_body_only_after_the_route_s_own_check() -> None:
    """Each larger limit belongs to routes that confirm the caller, and the edge asks first."""
    server = _block(_parse(EDGE.read_text()), "server")
    routes = _main_api_routes()
    served = {path: route for path, route in routes if "POST" in route.methods}
    taken = set()
    for arguments, children in _block(server, "location", "/api/"):
        if children is None or not (limit := _directive(children, "client_max_body_size")):
            continue
        assert arguments[1] in {"=", "~"}, f"{arguments} would raise the limit of other routes"
        where = re.escape(arguments[2]) + "$" if arguments[1] == "=" else _unquote(arguments[2])
        (check,) = _directive(children, "auth_request")
        asked = _block(server, "location", "=", check)
        question = served[_directive(asked, "proxy_pass")[0].removeprefix("http://cloud_agent_api")]
        assert _bytes(_directive(asked, "client_max_body_size")[0]) >= _bytes(limit[0])
        for path, route in routes:
            concrete = "/api" + re.sub(r"\{[^}]+\}", "0f3c2a9e", path)
            if route.body_field is None or not re.match(where, concrete):
                continue
            assert isinstance(route, AdmittedBodyRoute), path
            assert route.body_limit <= _bytes(limit[0]) < route.body_limit + MIB, path
            assert route.admit in _depends_on(question) & _depends_on(route), path
            taken.add(path)
    assert taken == {path for path, route in routes if isinstance(route, AdmittedBodyRoute)}


def test_node_registration_stays_on_the_edge() -> None:
    """A new CloudLab node registers its host keys over public HTTPS at first boot."""
    paths = {path for path, _route in _main_api_routes()}
    assert any(path.startswith("/v1/compute/node-registrations") for path in paths)
    assert not any(
        path.startswith(HOST_ONLY_PREFIXES) for path in paths if "node-registrations" in path
    )


# --- Logs -----------------------------------------------------------------------


def _bytes(size: str) -> int:
    number, unit = re.fullmatch(r"(\d+)([kmg]?)", size.lower()).groups()
    return int(number) * {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}[unit]


@pytest.mark.parametrize("compose", [COMPOSE, HOST_COMPOSE], ids=["control plane", "host"])
def test_every_service_rotates_its_docker_log(compose: Path) -> None:
    """Docker's default json-file log grows for as long as its container lives.

    The API's access log alone writes a line per request.
    """
    services = yaml.safe_load(compose.read_text())["services"]
    for name, service in services.items():
        logging = service.get("logging")
        assert logging is not None, f"{name} logs without rotation"
        assert logging["driver"] == "json-file", name
        options = logging["options"]
        kept = _bytes(options["max-size"]) * int(options["max-file"])
        assert 0 < kept <= 1024**3, f"{name} keeps {kept} bytes of log"


def test_the_api_keeps_its_access_log() -> None:
    """The edge sees only what browsers send through it, and only where it runs.

    Hosts reach the API over their tunnels and the web app's server over the
    Compose network, so uvicorn's access log is the only record of their
    requests, and of every request where no edge runs.
    """
    assert "command" not in yaml.safe_load(COMPOSE.read_text())["services"]["control-plane"]
    command = _api_command()
    assert command[:2] == ["uvicorn", "cloud_agent.app:create_control_plane_app"]
    assert "--no-access-log" not in command


# --- Client addresses ---------------------------------------------------------

#: Where a tunnel or reverse proxy of the deployment connects to the edge from.
TRUSTED_HOPS = {"127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1", "fc00::/7"}


def test_the_edge_believes_a_forwarded_address_from_its_local_hops_only(
    edge: list, server: list
) -> None:
    """A client cannot choose its address; a local tunnel's client is recorded as itself.

    A peer outside these ranges is the client, and its own header is ignored;
    reading recursively, the nearest address that is not such a hop wins, so
    whatever a caller wrote to the left of it is never believed.
    """
    assert _directives(edge, "set_real_ip_from") == []
    assert {value for (value,) in _directives(server, "set_real_ip_from")} == TRUSTED_HOPS
    assert _directive(server, "real_ip_header") == ["X-Forwarded-For"]
    assert _directive(server, "real_ip_recursive") == ["on"]
    for _arguments, children, _settings in _locations(server):
        assert _directives(children, "set_real_ip_from") == []
        assert _directive(children, "real_ip_header") is None


def test_every_hop_the_edge_believes_is_one_the_control_plane_keys_no_window_on() -> None:
    """An address the edge cannot see past is a proxy's: it must never be one client's bucket."""
    from ipaddress import ip_network

    from cloud_agent.api.client_address import LOCAL_NETWORKS

    for hop in TRUSTED_HOPS:
        network = ip_network(hop)
        assert any(
            network.version == local.version and network.subnet_of(local)  # type: ignore[arg-type]
            for local in LOCAL_NETWORKS
        ), hop


def test_the_control_plane_finds_the_edge_by_its_service_name() -> None:
    """Renamed, the edge would be believed by nobody: its requests would key no window."""
    from cloud_agent.api.client_address import EDGE_SERVICE

    services = yaml.safe_load(COMPOSE.read_text())["services"]
    edge_service = services[EDGE_SERVICE]
    assert edge_service["image"].startswith("nginx:")
    assert set(edge_service["networks"]) & set(services["control-plane"]["networks"])
    assert "cloud_agent_api" in EDGE.read_text()
