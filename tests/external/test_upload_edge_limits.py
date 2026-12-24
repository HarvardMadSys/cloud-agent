"""Exercise shipped nginx routes against local mocks on an isolated Docker network.

The default image is the one the control plane's edge runs, as
deploy/control-plane/docker-compose.yml pins it. Pull it before selecting this
external tier, or set AGENT_UPLOAD_TEST_NGINX_IMAGE to an already available
nginx image. No live deployment, credential, or external HTTP endpoint is used.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path

import httpx
import pytest
import yaml

from cloud_agent.attachments.models import MAX_ATTACHMENT_FILE_BYTES

pytestmark = pytest.mark.external
REPO_ROOT = Path(__file__).resolve().parents[2]


def _edge_image() -> str:
    """The nginx the control plane's edge runs, pinned in its Compose file."""
    stack = yaml.safe_load((REPO_ROOT / "deploy/control-plane/docker-compose.yml").read_text())
    return str(stack["services"]["edge"]["image"])


IMAGE = os.environ.get("AGENT_UPLOAD_TEST_NGINX_IMAGE") or _edge_image()
CASES = [
    ("deploy/control-plane/edge.nginx.conf", "/api", 80),
    ("deploy/local/nginx.conf", "/api", 8088),
]
MOCKS = r"""
server {
    listen 8000;
    # The mock must not impose its own 1 MiB default behind the edge under test.
    client_max_body_size 64m;
    location = /v1/agent/uploads {
        return 201 '{"path":"$uri","body_bytes":$http_content_length}';
    }
    location = /v1/agent/profile {
        return 201 '{"path":"$request_uri","body_bytes":"$http_content_length"}';
    }
    # Two more routes whose sign-in the edge asks about first, and the questions. A
    # question that carries a body fails, which the edge answers as 503.
    location ~ ^/v1/agent/jobs/[^/]+/files$ {
        return 201 '{"path":"$request_uri","body_bytes":"$http_content_length"}';
    }
    location = /admin/agent/compute-deployment-profiles {
        return 201 '{"path":"$request_uri","body_bytes":"$http_content_length"}';
    }
    location ~ ^/(v1/session/file-save-access|admin/agent/compute-deployment-profiles/access)$ {
        if ($http_content_length) { return 500; }
        if ($http_transfer_encoding) { return 500; }
        if ($request_method != POST) { return 500; }
        if ($http_cookie = "session=broken") { return 503; }
        if ($http_cookie = "session=switched") { return 409; }
        if ($http_cookie = "session=owner") { return 204; }
        if ($http_cookie) { return 403; }
        return 401;
    }
    # Which upstream connection served this request, and how many it has served.
    location = /v1/agent/connection {
        default_type application/json;
        return 200 '{"connection":"$connection","requests":"$connection_requests","pad":"PAD"}';
    }
    # An event stream on a route the edge lists as a stream, and on one it does not.
    location ~ ^/v1/agent/(changes|other/stream)$ {
        default_type text/event-stream;
        return 200 'data: $uri PAD';
    }
    # An admin route, with the request line exactly as the edge sent it.
    location /admin/agent/ {
        default_type application/json;
        return 200 '{"path":"$request_uri"}';
    }
    location / { return 404; }
}
server { listen 3000; return 200 'web'; }
server { listen 3002; return 200 'web'; }
""".replace("PAD", "x" * 1100)  # past the edge's 1 KiB gzip threshold


def docker(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Use only the local daemon, retaining registry/proxy configuration."""
    environment = os.environ.copy()
    for selector in (
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_TLS",
        "DOCKER_TLS_VERIFY",
        "DOCKER_CERT_PATH",
    ):
        environment.pop(selector, None)
    return subprocess.run(
        ["docker", "--host=unix:///var/run/docker.sock", *arguments],
        env=environment,
        capture_output=True,
        text=True,
        check=check,
        timeout=30,
    )


@pytest.fixture(scope="module")
def nginx_network():
    if not shutil.which("docker") or docker("info", check=False).returncode:
        pytest.skip("the isolated upload test requires the local Docker daemon")
    if docker("image", "inspect", IMAGE, check=False).returncode:
        pytest.skip(f"pull the test image first: {IMAGE}")
    network = "review-test-upload-" + uuid.uuid4().hex[:12]
    docker("network", "create", network)
    try:
        yield network
    finally:
        docker("network", "rm", network, check=False)


@pytest.fixture(params=CASES, ids=["standalone", "local"])
def edge(request, tmp_path: Path, nginx_network):
    source, prefix, port = request.param
    configuration = (REPO_ROOT / source).read_text()
    config = tmp_path / "nginx.conf"
    config.write_text("events {}\nhttp { access_log off;\n" + configuration + MOCKS + "\n}")
    name = "review-test-upload-" + uuid.uuid4().hex[:12]
    try:
        docker(
            "run",
            "-d",
            "--pull",
            "never",
            "--name",
            name,
            "--network",
            nginx_network,
            "--network-alias",
            "control-plane",
            "--network-alias",
            "web",
            "--mount",
            f"type=bind,src={config},dst=/etc/nginx/nginx.conf,readonly",
            "-p",
            f"127.0.0.1::{port}",
            "--entrypoint",
            "nginx",
            IMAGE,
            "-g",
            "daemon off;",
        )
        mapped = docker("port", name, f"{port}/tcp").stdout.strip()
        origin = "http://" + mapped
        deadline = time.monotonic() + 15
        with httpx.Client(trust_env=False, timeout=15) as client:
            while True:
                try:
                    client.get(origin)
                    break
                except httpx.TransportError:
                    if time.monotonic() >= deadline:
                        pytest.fail(docker("logs", name, check=False).stderr)
                    time.sleep(0.05)
            syntax = docker("exec", name, "nginx", "-t")
            assert "test is successful" in syntax.stderr
            yield client, origin + prefix
    finally:
        docker("rm", "-fv", name, check=False)


def test_shipped_edges_accept_advertised_uploads_and_enforce_bounded_limits(edge):
    """All prefixes preserve the upload path and honor encoded request size."""
    client, base = edge
    for file_bytes in (768 * 1024, MAX_ATTACHMENT_FILE_BYTES):
        body = json.dumps(
            {
                "path": "sample.bin",
                "content_base64": base64.b64encode(bytes(file_bytes)).decode(),
                "content_type": "application/octet-stream",
            }
        ).encode()
        assert len(body) > 1024 * 1024
        response = client.post(
            base + "/v1/agent/uploads",
            content=body,
            headers={"Content-Type": "application/json", "Cookie": "session=owner"},
        )
        assert response.status_code == 201, response.text
        assert response.json() == {"path": "/v1/agent/uploads", "body_bytes": len(body)}

    oversized = client.post(base + "/v1/agent/uploads", content=bytes(8 * 1024 * 1024 + 1))
    assert oversized.status_code == 413
    other_route = client.post(base + "/other", content=bytes(1024 * 1024 + 1))
    assert other_route.status_code == 413, "the larger caps are confined to their routes"


def _unfinished(base: str, method: str, path: str, length: int, cookie: str) -> socket.socket:
    """A connection on which only the head of a request with a body has been sent."""
    url = httpx.URL(base)
    head = (
        f"{method} {url.path}{path} HTTP/1.1\r\nHost: edge\r\n"
        f"Content-Type: application/json\r\nContent-Length: {length}\r\n"
    ) + (f"Cookie: {cookie}\r\n" if cookie else "")
    connection = socket.create_connection((url.host, url.port), timeout=5)
    connection.sendall(head.encode() + b"\r\n")
    return connection


#: The size of each request body that nginx holds on disk. It removes a file's name as soon as
#: it made the file, so only the descriptors show them.
KEPT_BODIES = """
for file in /proc/[0-9]*/fd/*; do
    case "$(readlink "$file" 2>/dev/null)" in
        */client_temp/*|*/client_body/*) stat -Lc %s "$file" ;;
    esac
done
"""


def _kept_body_bytes(network: str) -> int:
    container = docker("ps", "--quiet", "--filter", f"network={network}").stdout.strip()
    # Privileged, to read the descriptors of the workers, which are another user's.
    sizes = docker("exec", "--privileged", container, "sh", "-c", KEPT_BODIES).stdout
    return sum(int(size) for size in sizes.split())


#: The bodies of which the edge keeps four for one address.
COUNTED = [
    ("PUT", "/v1/agent/jobs/ajob_1/files?path=src%2Fa%20b.txt", 13 << 20),
    ("POST", "/admin/agent/compute-deployment-profiles", 16 << 20),
]
#: Several people at one address may attach files at the same time.
NOT_COUNTED = [("POST", "/v1/agent/uploads", 8 << 20), ("PATCH", "/v1/agent/profile", 3 << 20)]
COUNTED_BODIES = pytest.mark.parametrize(("method", "path", "largest"), COUNTED)
LARGE_BODIES = pytest.mark.parametrize(("method", "path", "largest"), COUNTED + NOT_COUNTED)


@LARGE_BODIES
def test_shipped_edges_pass_a_large_body_of_a_signed_in_caller(edge, method, path, largest):
    client, base = edge
    signed_in = {"Cookie": "session=owner"}
    accepted = client.request(method, base + path, content=bytes(largest), headers=signed_in)
    assert accepted.status_code == 201, accepted.text
    answer = accepted.json()
    assert (answer["path"], str(answer["body_bytes"])) == (path, str(largest))
    larger = client.request(method, base + path, content=bytes(largest + 1), headers=signed_in)
    assert larger.status_code == 413
    # Reading the same address is not asked about; any request with a body is.
    assert client.get(base + path).status_code == 201
    for other in ("GET", "PATCH", "DELETE"):
        assert client.request(other, base + path, content=b"{}").status_code == 401


@LARGE_BODIES
@pytest.mark.parametrize(
    ("cookie", "status"),
    [("", 401), ("session=other", 403), ("session=switched", 409), ("session=broken", 503)],
)
def test_shipped_edges_answer_a_refused_caller_before_the_body(
    edge, method, path, largest, cookie, status
):
    """Only the head is sent; the answer does not wait for the rest."""
    with _unfinished(edge[1], method, path, largest, cookie) as connection:
        answer = connection.recv(65536).decode()
    assert answer.startswith(f"HTTP/1.1 {status} "), answer
    assert "application/json" in answer and '{"detail":' in answer
    # The web app reads this type and shows that another account signed in.
    assert ('"type":"account_switched"' in answer) is (status == 409)


@pytest.mark.parametrize(
    "path",
    [
        "/v1/session/file-save-access",
        "/admin/agent/compute-deployment-profiles/access",
        "/admin/agent/com%70ute-deployment-profiles//access",
    ],
)
def test_shipped_edges_keep_their_own_questions_to_themselves(edge, path):
    client, base = edge
    for cookie in ("", "session=owner"):
        assert client.post(base + path, headers={"Cookie": cookie}).status_code == 404


@LARGE_BODIES
def test_shipped_edges_keep_nothing_of_a_refused_body(edge, nginx_network, method, path, largest):
    """However many wait with an unfinished body, and none takes a place of a signed-in caller."""
    client, base = edge
    waiting = [_unfinished(base, method, path, largest, "") for _ in range(10)]
    try:
        for connection in waiting:
            assert connection.recv(65536).startswith(b"HTTP/1.1 401 ")
            connection.sendall(bytes(largest // 2))
        assert _kept_body_bytes(nginx_network) == 0
        accepted = client.request(
            method, base + path, content=bytes(largest), headers={"Cookie": "session=owner"}
        )
        assert accepted.status_code == 201
    finally:
        for connection in waiting:
            connection.close()


def test_shipped_edges_do_not_count_attachments(edge):
    base, size = edge[1], 1 << 20
    waiting = [
        _unfinished(base, "POST", "/v1/agent/uploads", size, "session=owner") for _ in range(20)
    ]
    try:
        for connection in waiting:
            connection.sendall(bytes(size - 1))
        for connection in waiting:
            connection.sendall(b"0")
            assert connection.recv(65536).startswith(b"HTTP/1.1 201 ")
    finally:
        for connection in waiting:
            connection.close()


@COUNTED_BODIES
def test_shipped_edges_keep_four_bodies_of_an_address(edge, nginx_network, method, path, largest):
    waiting = [_unfinished(edge[1], method, path, largest, "session=owner") for _ in range(10)]
    try:
        for connection in waiting:
            connection.sendall(bytes(largest - 1))
        answers = []
        for connection in waiting:
            connection.settimeout(1)
            try:
                answers.append(connection.recv(65536).split(b" ")[1])
            except TimeoutError:
                answers.append(b"waits for the rest")
        assert sorted(answers) == [b"429"] * 6 + [b"waits for the rest"] * 4
        assert 0 < _kept_body_bytes(nginx_network) <= 4 * largest
    finally:
        for connection in waiting:
            connection.close()


def test_the_edges_command_raises_the_connections_of_the_pinned_image(tmp_path):
    """The image's file is changed by its text, so a new image must still have that line.

    Its entrypoint still runs, and a relative include in the mounted file is found in /etc/nginx.
    """
    if not shutil.which("docker") or docker("image", "inspect", IMAGE, check=False).returncode:
        pytest.skip(f"needs the local Docker daemon and the image {IMAGE}")
    (tmp_path / "default.conf").write_text("include snippets/extra.conf;\n")
    (tmp_path / "extra.conf").write_text("server { listen 80; }\n")
    stack = yaml.safe_load((REPO_ROOT / "deploy/control-plane/docker-compose.yml").read_text())
    shell, flag, script = stack["services"]["edge"]["command"]
    mounts = [
        f"--volume={tmp_path}/default.conf:/etc/nginx/conf.d/default.conf:ro",
        f"--volume={tmp_path}/extra.conf:/etc/nginx/snippets/extra.conf:ro",
    ]
    # `-T` prints the configuration in place of starting.
    started = docker(
        *("run", "--rm", "--pull", "never", "--network", "none", *mounts, IMAGE),
        *(shell, flag, script.replace("'daemon off;'", "'daemon off;' -T")),
    )
    assert re.findall(r"worker_connections\s+(\d+);", started.stdout) == ["8192"]
    assert "listen 80;" in started.stdout
    assert "docker-entrypoint.d" in started.stdout + started.stderr
    # A container whose /etc/nginx cannot be written starts with the image's own limit.
    started = docker(
        *("run", "--rm", "--pull", "never", "--network", "none", "--read-only"),
        *("--tmpfs", "/var/cache/nginx", "--tmpfs", "/var/run", *mounts, IMAGE),
        *(shell, flag, script.replace("'daemon off;'", "'daemon off;' -T")),
    )
    assert re.findall(r"worker_connections\s+(\d+);", started.stdout) == ["1024"]
    assert "worker_connections stays as in the image" in started.stderr


@pytest.mark.parametrize("edge", [CASES[0]], ids=["standalone"], indirect=True)
def test_the_standalone_edge_reuses_its_upstream_connection(edge):
    """With `Connection: close` upstream, every request opened a new connection."""
    client, base = edge
    first = client.get(base + "/v1/agent/connection").json()
    second = client.get(base + "/v1/agent/connection").json()
    assert second["connection"] == first["connection"]
    assert int(second["requests"]) == int(first["requests"]) + 1


@pytest.mark.parametrize("edge", [CASES[0]], ids=["standalone"], indirect=True)
def test_the_standalone_edge_gzips_json_and_no_event_stream(edge):
    """An event stream is never compressed, on a listed stream route or any other."""
    client, base = edge
    gzip = {"Accept-Encoding": "gzip"}
    json_answer = client.get(base + "/v1/agent/connection", headers=gzip)
    assert json_answer.headers.get("content-encoding") == "gzip"
    for route in ("/v1/agent/changes", "/v1/agent/other/stream"):
        stream = client.get(base + route, headers=gzip)
        assert stream.status_code == 200, route
        assert "content-encoding" not in stream.headers, route
        assert stream.text.startswith(f"data: {route} "), "the /api prefix is stripped"


def test_shipped_edges_refuse_a_dot_segment_hidden_by_an_escape(edge):
    """nginx resolves one after decoding the path; a browser and its CSP do not.

    Under pgAdmin's path, such a request would reach another API route than the
    one the page's Content-Security-Policy allowed, with the prefix escaped too.
    """
    client, base = edge
    origin = httpx.URL(base.removesuffix("/api"))
    for path in (
        "/api/admin/agent/pgadmin/..%2Fsettings",
        "/api/admin/agent/pgadmin/..%2fsettings",
        "/api/admin/agent/pgadmin/%2E%2E%2Fsettings",
        "/api/admin/agent/pgadmin/..%5Csettings",
        "/api/admin/agent/pgadmin%2F..%2Fsettings",
        "/api/admin/agent/pgadmi%6E/..%2Fsettings",
        "/api%2Fadmin%2Fagent%2Fpgadmin%2F..%2Fsettings",
    ):
        response = client.get(origin.copy_with(raw_path=path.encode()))
        assert response.status_code == 400, (path, response.text)
    page = "/api/admin/agent/pgadmin/browser/?next=%2F..%2Fsettings"
    response = client.get(origin.copy_with(raw_path=page.encode()))
    assert response.status_code == 200, response.text
    assert response.json() == {"path": page.removeprefix("/api")}
