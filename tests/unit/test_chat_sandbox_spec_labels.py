"""A shared group's identity survives the round trip through its Docker labels (#799)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_SHARED_LABEL,
    CHAT_STOP_TIMEOUT_LABEL,
    ENVIRONMENT_TEST_LABEL,
    ChatSandboxSpec,
)

_SPEC = ChatSandboxSpec(
    thread_id="athr_01",
    sandbox_id="asbx_01",
    generation=3,
    runtime_id="claude-code",
    runtime_version="2.1.220",
    sandbox_image_digest="sha256:" + "a" * 64,
    memory_limit="6g",
    cpu_limit="3.5",
    disk_limit_mib=20480,
    stop_timeout_s=20,
    resident_slot_capacity=16,
)


@pytest.mark.parametrize(
    "spec",
    [
        _SPEC,
        # What docker_labels leaves out when unset reads back as unset.
        replace(_SPEC, runtime_version=None, sandbox_image_digest=None, disk_limit_mib=0),
        replace(_SPEC, labels={ENVIRONMENT_TEST_LABEL: "aenv_run_1"}),
    ],
    ids=["full", "optional-unset", "environment-test"],
)
def test_from_labels_reads_back_what_docker_labels_wrote(spec):
    assert ChatSandboxSpec.from_labels(spec.docker_labels()) == spec


def test_from_labels_keeps_only_the_environment_test_label_of_the_extras():
    labels = {**_SPEC.docker_labels(), "custom": "kept-by-docker-only"}

    assert ChatSandboxSpec.from_labels(labels).labels == {}


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({CHAT_SHARED_LABEL: "false"}, ValueError),
        ({CHAT_STOP_TIMEOUT_LABEL: "soon"}, ValueError),
    ],
)
def test_from_labels_refuses_a_container_that_is_not_a_complete_shared_group(change, error):
    with pytest.raises(error):
        ChatSandboxSpec.from_labels({**_SPEC.docker_labels(), **change})


def test_from_labels_refuses_a_missing_identity_label():
    labels = _SPEC.docker_labels()
    del labels[CHAT_STOP_TIMEOUT_LABEL]

    with pytest.raises(KeyError):
        ChatSandboxSpec.from_labels(labels)
