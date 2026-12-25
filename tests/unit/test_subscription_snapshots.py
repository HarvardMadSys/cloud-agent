"""Unit tests for subscription account metadata extraction, quota parsers, Codex capture, and API."""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.unit.test_live_sessions import _live, _LiveProcess, _turn_lines

from cloud_agent import settings
from cloud_agent.api import kept_logins as kept_logins_api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.application.kept_logins import keep_chat_login, keep_new_sign_in
from cloud_agent.domain.subscriptions import enabled_key
from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes import LIFECYCLE, USAGE, CodexRuntime
from cloud_agent_host.runtimes.base import SubscriptionBaseUrl
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_shared.kept_logins import encode_login
from cloud_agent_shared.subscription_snapshots import (
    MAX_SNAPSHOT_WINDOWS,
    RATE_LIMIT_PHASE,
    SubscriptionAccountMetadata,
    SubscriptionQuotaWindow,
    extract_codex_rate_limit_plan,
    extract_login_account_metadata,
    merge_quota_windows,
    parse_claude_rate_limit,
    parse_codex_rate_limits,
    parse_rate_limit_snapshot,
)

_KEY = "snapshot-test-user-credential-key-" + "0" * 16
_SIGNING = "snapshot-test-worker-signing-secret-0123456789"


def _make_jwt(payload: dict[str, Any]) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').decode("ascii").rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii").rstrip("=")
    return f"{header}.{body}.signature-ignored"


def test_extract_codex_oidc_id_token_metadata_locally() -> None:
    id_token = _make_jwt(
        {
            "email": "alice@example.com",
            "https://api.openai.com/auth": {"chatgpt_plan_type": "pro"},
        }
    )
    raw = json.dumps(
        {
            "auth_mode": "chatgpt",
            "tokens": {
                "id_token": id_token,
                "access_token": "eyJhbGciOiJSUzI1NiJ9.secret.sig",
                "refresh_token": "rt_do_not_read",
            },
        }
    ).encode("utf-8")

    meta = extract_login_account_metadata("codex", raw)

    assert meta == SubscriptionAccountMetadata(account_label="alice@example.com", plan_tier="Pro")


def test_extract_never_decodes_access_token_or_non_keepable_runtimes() -> None:
    access_jwt = _make_jwt({"email": "secret-access@example.com", "chatgpt_plan_type": "pro"})
    codex_raw = json.dumps({"tokens": {"access_token": access_jwt}}).encode("utf-8")
    assert extract_login_account_metadata("codex", codex_raw) == SubscriptionAccountMetadata()

    claude_raw = json.dumps({"email": "alice@example.com", "plan": "max"}).encode("utf-8")
    assert (
        extract_login_account_metadata("claude-code", claude_raw) == SubscriptionAccountMetadata()
    )
    assert (
        extract_login_account_metadata("antigravity", claude_raw) == SubscriptionAccountMetadata()
    )


def test_extract_grok_and_muse_safe_fields_and_rejects_secrets_or_junk() -> None:
    grok_raw = json.dumps(
        {"email": "bob@x.ai", "plan": "supergrok", "access_token": "xai-secret"}
    ).encode("utf-8")
    assert extract_login_account_metadata("grok", grok_raw) == SubscriptionAccountMetadata(
        account_label="bob@x.ai", plan_tier="SuperGrok"
    )

    muse_raw = json.dumps({"user": {"username": "carol_m", "tier": "plus"}}).encode("utf-8")
    assert extract_login_account_metadata("muse", muse_raw) == SubscriptionAccountMetadata(
        account_label="carol_m", plan_tier="Plus"
    )

    # Secret-like strings or control chars in label/plan fields are refused.
    unsafe = json.dumps(
        {
            "email": "eyJhbGciOiJIUzI1NiJ9.payload.sig",
            "plan": "sk-1234567890",
        }
    ).encode("utf-8")
    assert extract_login_account_metadata("grok", unsafe) == SubscriptionAccountMetadata()

    opaque = json.dumps({"username": "a" * 80, "plan": "bad\nplan"}).encode("utf-8")
    assert extract_login_account_metadata("grok", opaque) == SubscriptionAccountMetadata()

    # Malformed bytes / JSON never raise.
    for broken in (b"", b"\xff\xfe", b"not json", b"[]", b'{"tokens":{"id_token":"bad.jwt"}}'):
        assert extract_login_account_metadata("codex", broken) == SubscriptionAccountMetadata()


def test_parse_claude_rate_limit_variants() -> None:
    five_hour = parse_claude_rate_limit(
        {
            "status": "allowed",
            "rateLimitType": "five_hour",
            "utilization": 0.425,
            "resetsAt": 1776105600,
        }
    )
    assert five_hour == [
        SubscriptionQuotaWindow(
            id="five_hour",
            label="5h",
            used_percent=42.5,
            resets_at="2026-04-13T18:40:00Z",
            status="allowed",
        )
    ]

    warning = parse_claude_rate_limit(
        {
            "status": "allowed_warning",
            "rateLimitType": "seven_day_opus",
            "utilization": 0.88,
            "resetsAt": 1776105600000,  # milliseconds
        }
    )
    assert warning == [
        SubscriptionQuotaWindow(
            id="seven_day_opus",
            label="7d Opus",
            used_percent=88.0,
            resets_at="2026-04-13T18:40:00Z",
            status="warning",
        )
    ]

    rejected = parse_claude_rate_limit(
        {
            "status": "rejected",
            "rateLimitType": "five_hour",
            "resetsAt": "2026-04-13T18:40:00+00:00",
        }
    )
    assert rejected == [
        SubscriptionQuotaWindow(
            id="five_hour",
            label="5h",
            used_percent=None,
            resets_at="2026-04-13T18:40:00Z",
            status="rejected",
        )
    ]

    # Minimal keepalive with no window/usage/reset returns empty list.
    assert parse_claude_rate_limit({"status": "allowed", "isUsingOverage": False}) == []
    assert parse_claude_rate_limit(None) == []
    assert parse_claude_rate_limit("invalid") == []


def test_parse_codex_rate_limits_and_plan() -> None:
    params = {
        "rateLimits": {
            "limitId": "codex",
            "primary": {
                "usedPercent": 25,
                "windowDurationMins": 300,
                "resetsAt": 1776105600,
            },
            "secondary": {
                "usedPercent": 82.4,
                "windowDurationMins": 10080,
                "resetsAt": 1776710400,
            },
            "planType": "plus",
        }
    }

    windows = parse_codex_rate_limits(params)
    assert windows == [
        SubscriptionQuotaWindow(
            id="primary",
            label="5h",
            used_percent=25.0,
            resets_at="2026-04-13T18:40:00Z",
            status="allowed",
        ),
        SubscriptionQuotaWindow(
            id="secondary",
            label="7d",
            used_percent=82.4,
            resets_at="2026-04-20T18:40:00Z",
            status="warning",
        ),
    ]
    assert extract_codex_rate_limit_plan(params) == "Plus"

    # 100% used marks status as rejected; multi-bucket rateLimitsByLimitId keeps unique IDs.
    multi = {
        "rateLimits": {
            "limitId": "codex",
            "primary": {"usedPercent": 100, "windowDurationMins": 60, "resetsAt": 1776105600},
        },
        "rateLimitsByLimitId": {
            "codex": {
                "limitId": "codex",
                "primary": {"usedPercent": 100, "windowDurationMins": 60, "resetsAt": 1776105600},
            },
            "spark": {
                "limitId": "spark",
                "limitName": "Spark",
                "primary": {"usedPercent": 10, "windowDurationMins": 300, "resetsAt": 1776105600},
            },
        },
    }
    parsed_multi = parse_codex_rate_limits(multi)
    assert [(w.id, w.label, w.status) for w in parsed_multi] == [
        ("primary", "1h", "rejected"),
        ("spark:primary", "Spark 5h", "allowed"),
    ]
    assert parse_codex_rate_limits({}) == []
    assert parse_codex_rate_limits(None) == []


def test_parse_rate_limit_snapshot_dispatch_and_merge() -> None:
    claude_windows, claude_plan, claude_merge = parse_rate_limit_snapshot(
        "claude-code", {"rateLimitType": "five_hour", "utilization": 0.5, "status": "allowed"}
    )
    assert len(claude_windows) == 1 and claude_plan is None and claude_merge is True

    codex_windows, codex_plan, codex_merge = parse_rate_limit_snapshot(
        "codex",
        {
            "rateLimits": {
                "primary": {"usedPercent": 12, "windowDurationMins": 300},
                "planType": "pro",
            }
        },
    )
    assert len(codex_windows) == 1 and codex_plan == "Pro" and codex_merge is False

    merged = merge_quota_windows(
        [{"id": "five_hour", "label": "5h", "used_percent": 10.0}],
        [
            {"id": "seven_day", "label": "7d", "used_percent": 20.0},
            {"id": "five_hour", "label": "5h", "used_percent": 40.0},
        ],
    )
    assert merged == [
        {"id": "five_hour", "label": "5h", "used_percent": 40.0},
        {"id": "seven_day", "label": "7d", "used_percent": 20.0},
    ]

    many = [{"id": f"w-{i}", "label": f"{i}h"} for i in range(MAX_SNAPSHOT_WINDOWS + 5)]
    assert len(merge_quota_windows([], many)) == MAX_SNAPSHOT_WINDOWS


def test_codex_session_captures_rate_limits_without_breaking_usage(tmp_path) -> None:
    process = _LiveProcess()
    context, _ = _live(process, tmp_path)
    subscribed = replace(
        context, model_base_url=SubscriptionBaseUrl("https://chatgpt.com"), credential=""
    )
    session = driver_for(CodexRuntime()).launch_live(subscribed)
    rate_limit_params = {
        "rateLimits": {
            "limitId": "codex",
            "primary": {"usedPercent": 30, "windowDurationMins": 300, "resetsAt": 1776105600},
            "secondary": {"usedPercent": 55, "windowDurationMins": 10080, "resetsAt": 1776710400},
            "planType": "pro",
        }
    }
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "models-2", "result": {"data": [{"id": "gpt-6.2-sol"}]}},
        {"id": "thread-3", "result": {"thread": {"id": "thread-a"}}},
        {"id": "turn-4", "result": {"turn": {"id": "turn-a"}}},
        {"method": "account/rateLimits/updated", "params": rate_limit_params},
        {
            "method": "thread/tokenUsage/updated",
            "params": {
                "threadId": "thread-a",
                "turnId": "turn-a",
                "tokenUsage": {
                    "last": {
                        "inputTokens": 100,
                        "cachedInputTokens": 20,
                        "outputTokens": 40,
                        "reasoningOutputTokens": 10,
                    },
                    "total": {
                        "inputTokens": 100,
                        "cachedInputTokens": 20,
                        "outputTokens": 40,
                        "reasoningOutputTokens": 10,
                        "totalTokens": 140,
                    },
                },
            },
        },
        {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": "completed"}}},
    )

    turn = session.start_turn(TurnInput(prompt="hello", model="gpt-6.2-sol"))
    events = list(turn.iter_events())

    rate_events = [
        e
        for e in events
        if e.event_type == LIFECYCLE and e.payload.get("phase") == RATE_LIMIT_PHASE
    ]
    usage_events = [e for e in events if e.event_type == USAGE]
    assert len(rate_events) == 1
    assert rate_events[0].payload == {"phase": RATE_LIMIT_PHASE, "info": rate_limit_params}
    assert len(usage_events) == 1
    assert usage_events[0].payload["input_tokens"] == 100
    assert usage_events[0].payload["output_tokens"] == 40
    assert session.line_only_reports(
        {"method": "account/rateLimits/updated", "params": rate_limit_params}
    )


class _SnapshotLogins:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.snapshots: list[dict[str, Any]] = []
        self.upserted: list[dict[str, Any]] = []
        self.job_snapshots: list[dict[str, Any]] = []
        self.deleted_snapshots: list[tuple[str, str]] = []

    async def kept_login(self, *, user_id: str, runtime: str) -> dict[str, Any] | None:
        return None

    async def keep_login(self, **_values: Any) -> str:
        return "kept"

    async def keep_owner_login(self, **_values: Any) -> str:
        return "kept"

    async def list_kept_logins(self, *, user_id: str) -> list[dict[str, Any]]:
        return list(self.rows)

    async def forget_login(self, *, user_id: str, runtime: str) -> bool:
        return any(r["runtime"] == runtime for r in self.rows)

    async def upsert_snapshot(self, **values: Any) -> None:
        self.upserted.append(values)

    async def record_job_snapshot(self, **values: Any) -> bool:
        self.job_snapshots.append(values)
        return True

    async def record_job_rate_limit(self, **_values: Any) -> bool:
        return True

    async def list_snapshots(self, *, user_id: str) -> list[dict[str, Any]]:
        return list(self.snapshots)

    async def delete_snapshot(self, *, user_id: str, runtime: str) -> bool:
        self.deleted_snapshots.append((user_id, runtime))
        return True


class _Store:
    def __init__(self, logins: _SnapshotLogins) -> None:
        self.subscription_logins = logins


@pytest.fixture
def configured_subscriptions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "snapshot-test-settings-key-over-32-bytes")
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    settings.apply_settings(
        1,
        settings.encode_changes(
            {
                enabled_key("codex"): True,
                enabled_key("claude-code"): True,
                "source_control_encryption_key": _KEY,
                "control_signing_secret": _SIGNING,
            }
        ),
    )


@pytest.mark.asyncio
async def test_keep_logins_extract_and_upsert_account_metadata(
    configured_subscriptions: None,
) -> None:
    id_token = _make_jwt(
        {
            "email": "alice@example.com",
            "https://api.openai.com/auth": {"chatgpt_plan_type": "pro"},
        }
    )
    content = encode_login(json.dumps({"tokens": {"id_token": id_token}}).encode("utf-8"))
    logins = _SnapshotLogins()

    outcome_chat = await keep_chat_login(
        _Store(logins),
        job_id="ajob_1",
        attempt_id=7,
        lease_generation=3,
        runtime="codex",
        content=content,
        base_digest=None,
    )
    assert outcome_chat == "kept"
    assert logins.job_snapshots == [
        {
            "job_id": "ajob_1",
            "attempt_id": 7,
            "lease_generation": 3,
            "runtime": "codex",
            "account_label": "alice@example.com",
            "plan_tier": "Pro",
        }
    ]

    outcome_new = await keep_new_sign_in(
        _Store(logins),
        user_id="owner",
        job_id=None,
        runtime="codex",
        content=content,
    )
    assert outcome_new == "kept"
    assert logins.upserted == [
        {
            "user_id": "owner",
            "runtime": "codex",
            "account_label": "alice@example.com",
            "plan_tier": "Pro",
        }
    ]


def test_list_subscription_logins_returns_offered_snapshots_and_forgets_cleanly(
    configured_subscriptions: None,
) -> None:
    logins = _SnapshotLogins()
    logins.rows = [{"runtime": "codex"}]
    now = datetime(2026, 12, 25, 14, 0, tzinfo=UTC)
    logins.snapshots = [
        {
            "runtime": "claude-code",
            "account_label": None,
            "plan_tier": None,
            "windows": [
                {
                    "id": "five_hour",
                    "label": "5h",
                    "used_percent": 40.0,
                    "resets_at": "2026-12-25T19:00:00Z",
                    "status": "allowed",
                }
            ],
            "updated_at": now,
        },
        {
            "runtime": "codex",
            "account_label": "alice@example.com",
            "plan_tier": "Pro",
            "windows": [
                {
                    "id": "primary",
                    "label": "5h",
                    "used_percent": 25.0,
                    "resets_at": "2026-12-25T18:00:00Z",
                    "status": "allowed",
                }
            ],
            "updated_at": now,
        },
        # Grok is not enabled in configured_subscriptions -> omitted from response.
        {
            "runtime": "grok",
            "account_label": "hidden@x.ai",
            "plan_tier": "SuperGrok",
            "windows": [],
            "updated_at": now,
        },
    ]

    app = FastAPI()
    app.include_router(kept_logins_api.router)
    app.dependency_overrides[get_storage] = lambda: _Store(logins)
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "owner"}

    with TestClient(app) as client:
        resp = client.get("/v1/agent/subscription-logins")
        assert resp.status_code == 200
        assert resp.json() == {
            "kept": [{"runtime": "codex", "agent": "Codex", "account": "ChatGPT"}],
            "snapshots": [
                {
                    "runtime": "claude-code",
                    "account_label": None,
                    "plan_tier": None,
                    "windows": [
                        {
                            "id": "five_hour",
                            "label": "5h",
                            "used_percent": 40.0,
                            "resets_at": "2026-12-25T19:00:00Z",
                            "status": "allowed",
                        }
                    ],
                    "updated_at": "2026-12-25T14:00:00Z",
                },
                {
                    "runtime": "codex",
                    "account_label": "alice@example.com",
                    "plan_tier": "Pro",
                    "windows": [
                        {
                            "id": "primary",
                            "label": "5h",
                            "used_percent": 25.0,
                            "resets_at": "2026-12-25T18:00:00Z",
                            "status": "allowed",
                        }
                    ],
                    "updated_at": "2026-12-25T14:00:00Z",
                },
            ],
        }

        deleted = client.delete("/v1/agent/subscription-logins/codex")
        assert deleted.status_code == 204
    assert logins.deleted_snapshots == [("owner", "codex")]
