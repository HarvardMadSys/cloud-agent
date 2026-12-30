"""An administrator's archive settings are refused exactly when the archive policy refuses them."""

from __future__ import annotations

from itertools import product

import pytest

from cloud_agent.sandbox_archive.archive_values import ARCHIVE_SETTINGS, unfit_archive_values
from cloud_agent_shared.sandbox_archive_settings import (
    SandboxArchivePolicy,
    SandboxArchivePolicyError,
)

_DEFAULTS = {setting.key: setting.default for setting in ARCHIVE_SETTINGS.values()}
_ARN = "arn:aws:kms:{}:{}:key/00000000-0000-0000-0000-000000000000"
#: Values to try, with some that no combination makes right.
_TRIED = {
    "enabled": (True, False, 1),
    "bucket": ("example-archives", "No_Bucket"),
    "region": ("", "us-east-1", " us-east-1"),
    "kms_key_arn": (
        "",
        _ARN.format("us-east-1", "123456789012"),
        _ARN.format("us-west-2", "123456789012"),
        "arn:aws:kms:us-east-1:123456789012:alias/mine",
    ),
    "expected_bucket_owner": ("", "123456789012", "210987654321", "mine"),
    "aws_access_key_id": ("", "AKIAIOSFODNN7EXAMPLE", "short"),
    "aws_secret_access_key": ("", "x" * 40, "short"),
}
_AMOUNTS = {
    "max_archive_bytes": (0, 1, 5 * 1024**2, 4 * 1024**3, 4 * 1024**3 + 1, 1.5, True),
    "multipart_threshold_bytes": (0, 1, 8 * 1024**2, 64 * 1024**2, 64 * 1024**2 + 1),
    "multipart_part_bytes": (1, 5 * 1024**2, 64 * 1024**2, 64 * 1024**2 + 1),
}


def _refused(values: dict) -> set[str]:
    alone = set()
    for key, value in values.items():
        try:
            ARCHIVE_SETTINGS[key].validate(value)
        except ValueError:
            alone.add(key)
    fit = {key: _DEFAULTS[key] if key in alone else value for key, value in values.items()}
    return alone | set(unfit_archive_values(fit, alone))


def _policy_refuses(values: dict) -> bool:
    try:
        SandboxArchivePolicy(**values)
    except SandboxArchivePolicyError:
        return True
    return False


@pytest.mark.parametrize("tried", [_TRIED, _AMOUNTS], ids=["texts", "amounts"])
def test_what_is_refused_is_what_the_policy_refuses(tried) -> None:
    for chosen in product(*tried.values()):
        values = {**_DEFAULTS, **dict(zip(tried, chosen, strict=True))}
        assert bool(_refused(values)) == _policy_refuses(values), values


def test_the_defaults_are_those_of_the_policy() -> None:
    policy = SandboxArchivePolicy()
    # Archives start off, and the policy then calls checkpoints off.
    assert {key: getattr(policy, key) for key in _DEFAULTS} == {
        **_DEFAULTS,
        "checkpoints_enabled": False,
    }


def test_a_value_that_is_wrong_alone_brings_no_second_refusal() -> None:
    on = {**_DEFAULTS, "enabled": True}
    assert set(unfit_archive_values(on, ())) == {"region", "expected_bucket_owner", "kms_key_arn"}
    assert unfit_archive_values(on, {"region", "aws_access_key_id", "aws_secret_access_key"}) == {}
