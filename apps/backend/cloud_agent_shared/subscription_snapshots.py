"""Non-secret subscription account metadata and passive CLI quota window snapshots.

Account identity (``account_label``, ``plan_tier``) is extracted purely locally
from non-secret display claims in a keepable sign-in file (for example, the
standard OIDC ``id_token`` payload in Codex ``auth.json`` or safe top-level
``email``/``username``/``plan`` fields in Grok/Muse ``auth.json``). Secrets
such as ``access_token`` and ``refresh_token`` are never decoded or logged.

Quota windows and reset times are parsed purely from passive ``rate_limit``
lifecycle events emitted natively by unmodified official CLIs during normal
turns. No network calls are made.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent_shared.kept_logins import keepable_vendor

if TYPE_CHECKING:
    from collections.abc import Sequence

#: Lifecycle phase emitted by runtimes carrying a passive CLI rate-limit update.
RATE_LIMIT_PHASE = "rate_limit"

MAX_ACCOUNT_LABEL_CHARS = 128
MAX_PLAN_TIER_CHARS = 64
MAX_SNAPSHOT_WINDOWS = 16
MAX_WINDOW_ID_CHARS = 64
MAX_WINDOW_LABEL_CHARS = 32
_MAX_JWT_PAYLOAD_BYTES = 16 * 1024
#: Reject timestamps beyond year 2100 or negative epochs.
_MAX_EPOCH_SECONDS = 4_102_444_800.0

QuotaWindowStatus = Literal["allowed", "warning", "rejected"]

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_SECRET_PREFIXES = ("eyj", "sk-", "bearer ", "oauth", "gho_", "ghp_", "xai-")

_PLAN_ALIASES: dict[str, str] = {
    "free": "Free",
    "go": "Go",
    "plus": "Plus",
    "pro": "Pro",
    "max": "Max",
    "team": "Team",
    "edu": "Edu",
    "business": "Business",
    "enterprise": "Enterprise",
    "supergrok": "SuperGrok",
    "super_grok": "SuperGrok",
    "super-grok": "SuperGrok",
}

_CLAUDE_WINDOW_LABELS: dict[str, str] = {
    "five_hour": "5h",
    "seven_day": "7d",
    "seven_day_opus": "7d Opus",
    "seven_day_sonnet": "7d Sonnet",
    "seven_day_oauth_apps": "7d OAuth",
    "overage": "Overage",
}


class SubscriptionQuotaWindow(BaseModel):
    """One passive rate-limit window reported by a vendor CLI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(..., min_length=1, max_length=MAX_WINDOW_ID_CHARS)
    label: str = Field(..., min_length=1, max_length=MAX_WINDOW_LABEL_CHARS)
    used_percent: float | None = Field(..., ge=0.0, le=100.0)
    resets_at: str | None = Field(..., max_length=64)
    status: QuotaWindowStatus


class SubscriptionAccountMetadata(BaseModel):
    """Non-secret account identity parsed locally from a keepable sign-in file."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    account_label: str | None = None
    plan_tier: str | None = None


def _clean_text(value: Any, *, max_chars: int) -> str | None:
    """Return a safe, bounded single-line display string, or ``None`` if unsafe/empty."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > max_chars or _CONTROL_CHARS.search(text):
        return None
    lowered = text.lower()
    if any(lowered.startswith(prefix) for prefix in _SECRET_PREFIXES):
        return None
    return text


def _clean_account_label(value: Any) -> str | None:
    text = _clean_text(value, max_chars=MAX_ACCOUNT_LABEL_CHARS)
    if text is None:
        return None
    # Guard against opaque credential blobs accidentally stored in a label field.
    if "@" not in text and " " not in text and len(text) > 64:
        return None
    return text


def _normalize_plan_tier(value: Any) -> str | None:
    text = _clean_text(value, max_chars=MAX_PLAN_TIER_CHARS)
    if text is None:
        return None
    slug = text.lower()
    for prefix in ("chatgpt_", "chatgpt-", "codex_", "codex-"):
        if slug.startswith(prefix):
            slug = slug.removeprefix(prefix)
            break
    if slug in _PLAN_ALIASES:
        return _PLAN_ALIASES[slug]
    if text == text.lower():
        return " ".join(part.capitalize() for part in re.split(r"[\s_-]+", slug) if part) or None
    return text


def _decode_oidc_id_token_payload(token: Any) -> dict[str, Any] | None:
    """Decode only the unverified JSON claims payload of a standard 3-part OIDC ``id_token``.

    Never inspects signatures, headers, ``access_token``, or ``refresh_token``.
    """
    if not isinstance(token, str):
        return None
    parts = token.split(".")
    if len(parts) != 3 or not parts[1]:
        return None
    segment = parts[1]
    if len(segment) > (_MAX_JWT_PAYLOAD_BYTES * 4) // 3:
        return None
    padded = segment + "=" * (-len(segment) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (UnicodeEncodeError, binascii.Error, ValueError):
        return None
    if len(raw) > _MAX_JWT_PAYLOAD_BYTES:
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return payload if isinstance(payload, dict) else None


def _first_string(sources: Sequence[Mapping[str, Any]], keys: tuple[str, ...]) -> Any:
    for source in sources:
        for key in keys:
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return None


def _safe_sub_objects(document: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    sources: list[Mapping[str, Any]] = [document]
    for key in ("user", "account", "profile"):
        sub = document.get(key)
        if isinstance(sub, Mapping):
            sources.append(sub)
    return sources


def extract_login_account_metadata(runtime: str, raw_bytes: bytes) -> SubscriptionAccountMetadata:
    """Extract non-secret ``account_label`` and ``plan_tier`` locally from ``raw_bytes``.

    Only runs for keepable runtimes (never Claude Code or Antigravity). Never decodes
    ``access_token`` or ``refresh_token`` and never raises on malformed input.
    """
    if keepable_vendor(runtime) is None or not raw_bytes:
        return SubscriptionAccountMetadata()
    try:
        document = json.loads(raw_bytes)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return SubscriptionAccountMetadata()
    if not isinstance(document, dict):
        return SubscriptionAccountMetadata()

    account_label: str | None = None
    plan_tier: str | None = None

    tokens = document.get("tokens")
    id_token = tokens.get("id_token") if isinstance(tokens, Mapping) else None
    if not isinstance(id_token, str):
        id_token = document.get("id_token")

    if runtime == "codex" or isinstance(id_token, str):
        claims = _decode_oidc_id_token_payload(id_token)
        if claims is not None:
            account_label = _clean_account_label(
                claims.get("email") or claims.get("preferred_username") or claims.get("name")
            )
            openai_auth = claims.get("https://api.openai.com/auth")
            raw_plan = (
                openai_auth.get("chatgpt_plan_type") if isinstance(openai_auth, Mapping) else None
            ) or claims.get("chatgpt_plan_type")
            plan_tier = _normalize_plan_tier(raw_plan)

    sources = _safe_sub_objects(document)
    if account_label is None:
        account_label = _clean_account_label(
            _first_string(
                sources,
                ("email", "user_email", "account_email", "username", "handle"),
            )
        )
    if plan_tier is None:
        plan_tier = _normalize_plan_tier(
            _first_string(
                sources,
                (
                    "plan_tier",
                    "plan",
                    "plan_name",
                    "tier",
                    "subscription_tier",
                    "chatgpt_plan_type",
                ),
            )
        )
    return SubscriptionAccountMetadata(account_label=account_label, plan_tier=plan_tier)


def _format_utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_reset_timestamp(value: Any) -> str | None:
    """Normalize an epoch (seconds or milliseconds) or ISO-8601 timestamp to UTC ISO-8601."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
        if not math.isfinite(numeric) or numeric <= 0:
            return None
        if numeric > 1e12:
            numeric /= 1000.0
        if numeric > _MAX_EPOCH_SECONDS:
            return None
        return _format_utc_iso(datetime.fromtimestamp(numeric, tz=UTC))
    if isinstance(value, str):
        text = value.strip()
        if not text or len(text) > 64:
            return None
        if text.isdigit():
            return _parse_reset_timestamp(int(text))
        candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return _format_utc_iso(parsed)
    return None


def _parse_percent(value: Any, *, fraction: bool = False) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0.0:
        return None
    if fraction and numeric <= 1.0:
        numeric *= 100.0
    return round(min(100.0, max(0.0, numeric)), 1)


def _window_status(raw_status: Any, used_percent: float | None) -> QuotaWindowStatus:
    if isinstance(raw_status, str):
        normalized = raw_status.strip().lower()
        if normalized in ("rejected", "rate_limited", "exhausted", "blocked"):
            return "rejected"
        if normalized in ("allowed_warning", "warning", "near_limit"):
            return "warning"
        if normalized == "allowed":
            return "allowed"
    if used_percent is not None:
        if used_percent >= 100.0:
            return "rejected"
        if used_percent >= 80.0:
            return "warning"
    return "allowed"


def _sanitize_window_id(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._:-]+", "_", value.strip()).strip("_")
    return cleaned[:MAX_WINDOW_ID_CHARS] or fallback


def _claude_window_identity(raw_type: Any) -> tuple[str, str]:
    if isinstance(raw_type, str) and raw_type.strip():
        slug = raw_type.strip().lower()
        window_id = _sanitize_window_id(slug, "primary")
        if slug in _CLAUDE_WINDOW_LABELS:
            return window_id, _CLAUDE_WINDOW_LABELS[slug]
        label = " ".join(part.capitalize() for part in re.split(r"[\s_-]+", slug) if part)
        return window_id, label[:MAX_WINDOW_LABEL_CHARS] or "Limit"
    return "primary", "Limit"


def parse_claude_rate_limit(info: Any) -> list[SubscriptionQuotaWindow]:
    """Parse one Claude Code ``rate_limit_info`` object into quota windows."""
    if not isinstance(info, Mapping):
        return []
    raw_type = info.get("rateLimitType") or info.get("rate_limit_type")
    used_percent = _parse_percent(info.get("utilization"), fraction=True)
    if used_percent is None:
        used_percent = _parse_percent(
            info.get("usedPercent") if "usedPercent" in info else info.get("used_percent"),
            fraction=False,
        )
    resets_at = _parse_reset_timestamp(
        info.get("resetsAt") if "resetsAt" in info else info.get("resets_at")
    )
    raw_status = info.get("status")
    status = _window_status(raw_status, used_percent)

    # Ignore bare keepalive/status-only "allowed" notices with no window, usage, or reset time.
    if raw_type is None and used_percent is None and resets_at is None and status == "allowed":
        return []

    window_id, label = _claude_window_identity(raw_type)
    return [
        SubscriptionQuotaWindow(
            id=window_id,
            label=label,
            used_percent=used_percent,
            resets_at=resets_at,
            status=status,
        )
    ]


def _format_duration_label(duration_mins: Any, fallback: str) -> str:
    if isinstance(duration_mins, bool) or not isinstance(duration_mins, (int, float)):
        return fallback
    minutes = round(duration_mins)
    if minutes <= 0:
        return fallback
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def _codex_window(
    slot: str,
    bucket: Any,
    *,
    id_prefix: str = "",
    label_prefix: str = "",
) -> SubscriptionQuotaWindow | None:
    if not isinstance(bucket, Mapping):
        return None
    used_percent = _parse_percent(
        bucket.get("usedPercent") if "usedPercent" in bucket else bucket.get("used_percent"),
        fraction=False,
    )
    resets_at = _parse_reset_timestamp(
        bucket.get("resetsAt") if "resetsAt" in bucket else bucket.get("resets_at")
    )
    if used_percent is None and resets_at is None:
        return None
    duration = (
        bucket.get("windowDurationMins")
        if "windowDurationMins" in bucket
        else bucket.get("window_duration_mins")
    )
    duration_label = _format_duration_label(duration, slot.capitalize())
    label = f"{label_prefix} {duration_label}".strip() if label_prefix else duration_label
    window_id = _sanitize_window_id(f"{id_prefix}:{slot}" if id_prefix else slot, slot)
    status = _window_status(bucket.get("status"), used_percent)
    return SubscriptionQuotaWindow(
        id=window_id,
        label=label[:MAX_WINDOW_LABEL_CHARS],
        used_percent=used_percent,
        resets_at=resets_at,
        status=status,
    )


def _codex_snapshot_entries(params: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    entries: list[tuple[str, Mapping[str, Any]]] = []
    seen_ids: set[str] = set()

    primary_snapshot = params.get("rateLimits") or params.get("rate_limits")
    if isinstance(primary_snapshot, Mapping):
        limit_id = str(
            primary_snapshot.get("limitId") or primary_snapshot.get("limit_id") or ""
        ).strip()
        entries.append((limit_id, primary_snapshot))
        if limit_id:
            seen_ids.add(limit_id)
    elif "primary" in params or "secondary" in params:
        limit_id = str(params.get("limitId") or params.get("limit_id") or "").strip()
        entries.append((limit_id, params))
        if limit_id:
            seen_ids.add(limit_id)

    by_id = params.get("rateLimitsByLimitId") or params.get("rate_limits_by_limit_id")
    if isinstance(by_id, Mapping):
        for key, value in by_id.items():
            if not isinstance(value, Mapping):
                continue
            limit_id = str(value.get("limitId") or value.get("limit_id") or key or "").strip()
            if limit_id and limit_id in seen_ids:
                continue
            entries.append((limit_id, value))
            if limit_id:
                seen_ids.add(limit_id)

    return entries


def parse_codex_rate_limits(params: Any) -> list[SubscriptionQuotaWindow]:
    """Parse Codex ``account/rateLimits/updated`` params into quota windows."""
    if not isinstance(params, Mapping):
        return []
    entries = _codex_snapshot_entries(params)
    if not entries:
        return []

    windows: list[SubscriptionQuotaWindow] = []
    seen_window_ids: set[str] = set()
    multi = len(entries) > 1
    for index, (limit_id, snapshot) in enumerate(entries):
        use_prefix = multi and index > 0 and bool(limit_id)
        id_prefix = limit_id if use_prefix else ""
        raw_name = snapshot.get("limitName") or snapshot.get("limit_name")
        label_prefix = (
            _clean_text(raw_name, max_chars=20) or _clean_text(limit_id, max_chars=20) or ""
            if use_prefix
            else ""
        )
        for slot in ("primary", "secondary"):
            window = _codex_window(
                slot,
                snapshot.get(slot),
                id_prefix=id_prefix,
                label_prefix=label_prefix,
            )
            if window is not None and window.id not in seen_window_ids:
                seen_window_ids.add(window.id)
                windows.append(window)
                if len(windows) >= MAX_SNAPSHOT_WINDOWS:
                    return windows
    return windows


def extract_codex_rate_limit_plan(params: Any) -> str | None:
    """Extract optional ``planType`` carried in a Codex ``account/rateLimits/updated`` payload."""
    if not isinstance(params, Mapping):
        return None
    for _, snapshot in _codex_snapshot_entries(params):
        plan = _normalize_plan_tier(snapshot.get("planType") or snapshot.get("plan_type"))
        if plan is not None:
            return plan
    return _normalize_plan_tier(params.get("planType") or params.get("plan_type"))


def parse_rate_limit_snapshot(
    runtime: str, info: Any
) -> tuple[list[SubscriptionQuotaWindow], str | None, bool]:
    """Parse one passive CLI ``rate_limit`` payload for ``runtime``.

    Returns ``(windows, plan_tier, merge_windows)``. Claude Code emits one window
    per event so its windows merge by ``id``; Codex emits its complete window set.
    """
    if runtime == "claude-code":
        return parse_claude_rate_limit(info), None, True
    if runtime == "codex":
        return parse_codex_rate_limits(info), extract_codex_rate_limit_plan(info), False
    return [], None, False


def merge_quota_windows(
    existing: Sequence[Mapping[str, Any]],
    incoming: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Merge ``incoming`` windows into ``existing`` by ``id``, preserving order and bounds."""
    merged: list[dict[str, Any]] = [dict(item) for item in existing if item.get("id")]
    positions = {str(item["id"]): idx for idx, item in enumerate(merged)}
    for item in incoming:
        window_id = item.get("id")
        if not window_id:
            continue
        key = str(window_id)
        if key in positions:
            merged[positions[key]] = dict(item)
        elif len(merged) < MAX_SNAPSHOT_WINDOWS:
            positions[key] = len(merged)
            merged.append(dict(item))
    return merged[:MAX_SNAPSHOT_WINDOWS]
