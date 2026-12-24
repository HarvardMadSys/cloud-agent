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
    client_max_body_size 16m;
    location = /v1/agent/uploads {
        return 201 '{"path":"$uri","body_bytes":$http_content_length}';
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
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 201, response.text
        assert response.json() == {"path": "/v1/agent/uploads", "body_bytes": len(body)}

    oversized = client.post(base + "/v1/agent/uploads", content=bytes(8 * 1024 * 1024 + 1))
    assert oversized.status_code == 413
    other_route = client.post(base + "/other", content=bytes(1024 * 1024 + 1))
    assert other_route.status_code == 413, "the larger cap is confined to uploads"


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
