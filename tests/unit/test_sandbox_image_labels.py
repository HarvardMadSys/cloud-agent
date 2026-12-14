"""The sandbox image's version labels, locked to the registry and the pins.

The stamp pipeline (issue #54) is only as truthful as these labels: the
runner reads them, the heartbeat reports them, the claim copies them onto
attempts, and native-session admission compares them before resuming a
session. A runtime added to the registry without a label becomes ineligible to
claim work; this test catches that configuration error at build time.

The one exception is a vendor release no image may carry
(``runtime_catalog.release_runtimes``): it has no label at all, and runs only
the version an admin installs from Agent versions.
"""

from __future__ import annotations

import pathlib
import re

from cloud_agent_host.container.sandbox import RUNTIME_VERSION_LABEL_PREFIX
from cloud_agent_host.runtimes import registered_runtimes
from cloud_agent_shared.runtime_catalog import release_runtimes

_DOCKERFILE = (
    pathlib.Path(__file__).resolve().parents[2] / "deploy" / "sandbox" / "Dockerfile.agent-sandbox"
)


def test_every_registered_runtime_has_a_pinned_version_label():
    dockerfile = _DOCKERFILE.read_text()
    pinned_args = set(re.findall(r"^ARG ([A-Z_]+_VERSION)=\S+$", dockerfile, re.MULTILINE))
    for runtime_id in registered_runtimes():
        label = re.escape(f"{RUNTIME_VERSION_LABEL_PREFIX}{runtime_id}.")
        match = re.search(rf'{label}version="\$\{{([A-Z_]+)\}}"', dockerfile)
        if runtime_id in release_runtimes():
            # No image carries it, so none may claim to.
            assert match is None, f"{runtime_id!r} is in no image but has a version label"
            assert f"{RUNTIME_VERSION_LABEL_PREFIX}{runtime_id}." not in dockerfile
            continue
        assert match, f"no version label for registered runtime {runtime_id!r}"
        # Derived from a pin, not typed by hand: a label carrying a literal
        # could drift from what npm actually installed.
        assert match.group(1) in pinned_args, f"{runtime_id!r} label names an unpinned ARG"
        # An unlabelled menu is a host that reports one option and holds several.
        assert re.search(rf'{label}versions="\$\{{[A-Z0-9_]+\}}"', dockerfile), (
            f"{runtime_id!r} has no .versions label"
        )
