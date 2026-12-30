"""An administrator creates the deployment's GitHub App through GitHub's manifest flow.

``start_manifest`` issues a single-use state and the manifest to post to GitHub, which
sends the administrator back with a one-time code. ``finish_manifest`` exchanges it and
saves every setting in one write: an App ID saved before a usable key turns every job
creation into ``503 source_control_unavailable``.

The conversion is GitHub's only answer that carries the secrets, and it works once. A
refusal after it names the App GitHub created, for the administrator to delete or finish
by hand. Only github.com is supported.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

import httpx
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from cloud_agent import settings
from cloud_agent.application.configuration import use_saved_settings
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.logging_utils import get_logger
from cloud_agent.outbound.clients import AddressPolicy, outbound_client
from cloud_agent.outbound.tls import shared_tls_context
from cloud_agent.setting_definition import SettingsRevisionConflict
from cloud_agent.source_control.github_app import GITHUB_API
from cloud_agent.source_control.source_control import (
    OAuthStateError,
    consume_oauth_state,
    issue_oauth_state,
    oauth_state_note,
)

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.application.github_app_manifest")

#: The ``agent_oauth_states.provider`` of a manifest, apart from every other flow.
STATE_PROVIDER = "github-app-manifest"
#: Where GitHub sends the administrator back with the code, on the web app.
SETUP_PATH = "/admin/settings/github-app"
#: The connect flow's callback, which the App must list first (``operations.md``).
CONNECT_CALLBACK_PATH = "/connected?provider=github"
GITHUB_WEB = "https://github.com"
#: GitHub refuses a longer App name.
MAX_NAME_CHARS = 34
#: How many manifests one administrator may start in an hour.
STARTS_PER_HOUR = 10
_HOUR_SECONDS = 3600
_MAX_CONVERSION_BYTES = 64 * 1024

#: What the platform asks of the App (``operations.md``, *App permissions*).
#:
#: Not ``workflows``: an owner's user token holds only what both the App and the owner may
#: do, so without it GitHub refuses any push that changes ``.github/workflows/``. With it,
#: code in a sandbox could push a workflow that runs with the repository's secrets and a
#: ``GITHUB_TOKEN`` that may do what the relay refuses.
PERMISSIONS: dict[str, str] = {
    "actions": "write",
    "checks": "read",
    "contents": "write",
    "issues": "write",
    "metadata": "read",
    "pull_requests": "write",
    "repository_creation": "write",
    "statuses": "read",
}

# A GitHub login: letters, digits and single inner hyphens, at most 39.
_LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")
_SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,98}[a-z0-9])?$")
# GitHub's manifest codes are short hex strings; this bounds what goes in a path.
_CODE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_CLIENT_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_SECRET = re.compile(r"^[A-Za-z0-9._-]{1,256}$")
# What a co-author's display name may hold without breaking ``Name <email>``.
_COAUTHOR_NAME = re.compile(r"[^A-Za-z0-9 ._-]+")


class ManifestLimitReached(Exception):
    """The administrator started :data:`STARTS_PER_HOUR` manifests in the last hour."""


@dataclass(frozen=True)
class ManifestStart:
    """The GitHub page to post to, and the manifest to post as its ``manifest`` field."""

    action_url: str
    manifest: str


@dataclass(frozen=True)
class CreatedApp:
    """The App GitHub created and this deployment now uses; no secret."""

    app_id: int
    slug: str
    name: str
    owner: str
    html_url: str
    install_url: str
    coauthor: str
    revision: int


def _web_base_url() -> str:
    return settings.text_setting("web_base_url").strip().rstrip("/")


def _github_ready() -> str:
    """The web address GitHub sends people back to; refuse what the flow cannot serve."""
    web = _web_base_url()
    if not web:
        raise Refused(
            "invalid",
            "github_app_manifest_unavailable",
            "Set the web address first: GitHub sends you and every user back to it.",
        )
    if settings.text_setting("github_api_url").strip().rstrip("/") != GITHUB_API:
        raise Refused(
            "invalid",
            "github_app_manifest_unsupported",
            "Creating the App from here works on github.com only. Register it on your "
            "GitHub server and enter its details below.",
        )
    return web


def github_app_configured() -> bool:
    """Whether a GitHub App ID is saved, which is what turns GitHub on."""
    return bool(settings.text_setting("github_app_id").strip())


def build_manifest(*, web: str, name: str, public: bool) -> dict[str, Any]:
    """The App this deployment needs, addressed to its own web app."""
    return {
        "name": name,
        "url": web,
        "redirect_url": f"{web}{SETUP_PATH}",
        "callback_urls": [f"{web}{CONNECT_CALLBACK_PATH}"],
        # Without it GitHub sends no browser back after an installation, which then goes
        # unrecorded until the user connects again.
        "request_oauth_on_install": True,
        "setup_on_update": False,
        "public": public,
        "hook_attributes": {"url": web, "active": False},
        "default_events": [],
        "default_permissions": dict(PERMISSIONS),
    }


def _checked_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned or len(cleaned) > MAX_NAME_CHARS:
        raise Refused(
            "invalid",
            "github_app_name_invalid",
            f"Give the App a name of 1 to {MAX_NAME_CHARS} characters.",
        )
    return cleaned


def _checked_owner(organization: str | None) -> str | None:
    """The organization's login, or ``None`` for the administrator's own account.

    Only an empty value names that account: white space alone is a login typed wrong.
    """
    if not organization:
        return None
    owner = organization.strip()
    if not _LOGIN.fullmatch(owner):
        raise Refused(
            "invalid",
            "github_app_owner_invalid",
            "Enter the organization's GitHub login, such as my-org.",
        )
    return owner


async def start_manifest(
    store: Storage,
    *,
    admin_id: str,
    name: str,
    organization: str | None,
    public: bool,
    replace: bool,
) -> ManifestStart:
    """Issue the administrator's state; answer the page and the manifest to post."""
    web = _github_ready()
    app_name = _checked_name(name)
    owner = _checked_owner(organization)
    if github_app_configured() and not replace:
        raise Refused(
            "conflict",
            "github_app_configured",
            "A GitHub App is already configured. Creating another replaces it: users "
            "connect and install the new App again.",
        )
    started = await store.source_control.count_recent_oauth_states(
        user_id=admin_id, provider=STATE_PROVIDER, seconds=_HOUR_SECONDS
    )
    if started >= STARTS_PER_HOUR:
        raise ManifestLimitReached
    # The App that the administrator agreed to replace, or none; ``finish_manifest`` compares it.
    state = await issue_oauth_state(
        store.source_control,
        user_id=admin_id,
        provider=STATE_PROVIDER,
        note=settings.text_setting("github_app_id").strip(),
    )
    page = (
        f"{GITHUB_WEB}/organizations/{quote(owner, safe='')}/settings/apps/new"
        if owner
        else f"{GITHUB_WEB}/settings/apps/new"
    )
    manifest = build_manifest(web=web, name=app_name, public=public)
    logger.info(
        "github_app_manifest_started",
        extra={"event": "github_app_manifest_started", "organization": owner or ""},
    )
    return ManifestStart(
        action_url=f"{page}?{urlencode({'state': state})}",
        manifest=json.dumps(manifest, separators=(",", ":")),
    )


@dataclass(frozen=True)
class _Conversion:
    app_id: int
    slug: str
    name: str
    owner: str
    html_url: str
    client_id: str
    client_secret: str
    pem: str


def _text(body: dict[str, Any], key: str, pattern: re.Pattern[str]) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(key)
    return value


def parse_conversion(body: Any) -> _Conversion:
    """GitHub's answer, checked field by field; ``ValueError`` names the first bad one."""
    if not isinstance(body, dict):
        raise ValueError("body")
    app_id = body.get("id")
    if type(app_id) is not int or app_id <= 0:
        raise ValueError("id")
    pem = body.get("pem")
    if not isinstance(pem, str) or "PRIVATE KEY" not in pem:
        raise ValueError("pem")
    try:
        load_pem_private_key(pem.strip().encode(), password=None)
    except Exception as exc:
        raise ValueError("pem") from exc
    owner = body.get("owner")
    login = owner.get("login") if isinstance(owner, dict) else None
    name = body.get("name")
    html_url = body.get("html_url")
    return _Conversion(
        app_id=app_id,
        slug=_text(body, "slug", _SLUG),
        name=name.strip() if isinstance(name, str) and name.strip() else str(body["slug"]),
        owner=login if isinstance(login, str) else "",
        html_url=(
            html_url
            if isinstance(html_url, str) and html_url.startswith(f"{GITHUB_WEB}/")
            else f"{GITHUB_WEB}/apps/{body['slug']}"
        ),
        client_id=_text(body, "client_id", _CLIENT_ID),
        client_secret=_text(body, "client_secret", _SECRET),
        pem=pem.strip() + "\n",
    )


def github_transport() -> httpx.AsyncBaseTransport | None:
    """The transport the GitHub calls use: httpx's own; tests put GitHub's stand-in here."""
    return None


def _client() -> httpx.AsyncClient:
    return outbound_client(
        AddressPolicy.CODE_NAMED,
        timeout=_timeout(),
        transport=github_transport(),
        verify=shared_tls_context(),
    )


def _timeout() -> httpx.Timeout:
    seconds = settings.number_setting("github_request_timeout_s")
    return httpx.Timeout(seconds, connect=min(seconds, 10.0))


def _conversion_unavailable() -> Unavailable:
    return Unavailable(
        "github_app_manifest_unavailable_upstream",
        "GitHub could not be reached to finish creating the App. If GitHub shows the "
        "App, delete it there and start again.",
    )


async def convert_code(code: str) -> _Conversion:
    """Exchange the one-time code for the App GitHub created, with its secrets."""
    try:
        async with _client() as client:
            response = await client.post(
                f"{GITHUB_API}/app-manifests/{code}/conversions",
                headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
    except httpx.HTTPError:
        raise _conversion_unavailable() from None
    if response.status_code in {404, 422}:
        raise Refused(
            "invalid",
            "github_app_manifest_code_invalid",
            "GitHub did not accept this setup link: it expired or was already used. "
            "Start again from Admin Settings.",
        )
    if response.status_code != 201 or len(response.content) > _MAX_CONVERSION_BYTES:
        logger.warning(
            "github_app_manifest_conversion_failed",
            extra={
                "event": "github_app_manifest_conversion_failed",
                "status": response.status_code,
            },
        )
        raise _conversion_unavailable()
    try:
        return parse_conversion(response.json())
    except ValueError as exc:
        logger.warning(
            "github_app_manifest_conversion_invalid",
            extra={"event": "github_app_manifest_conversion_invalid", "field": str(exc)},
        )
        raise Unavailable(
            "github_app_manifest_invalid_upstream",
            "GitHub created the App but answered something this service cannot use. "
            "Delete the App on GitHub and start again.",
        ) from None


async def bot_coauthor(created: _Conversion) -> str:
    """The App's bot as ``Name <noreply>``, or empty when GitHub does not name it yet."""
    try:
        async with _client() as client:
            response = await client.get(
                f"{GITHUB_API}/users/{quote(created.slug + '[bot]', safe='')}",
                headers={"Accept": "application/vnd.github+json"},
            )
        bot_id = response.json().get("id") if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        bot_id = None
    if type(bot_id) is not int or bot_id <= 0:
        return ""
    display = " ".join(_COAUTHOR_NAME.sub(" ", created.name).split()) or created.slug
    return f"{display} <{bot_id}+{created.slug}[bot]@users.noreply.github.com>"


def _save_failed(created: _Conversion) -> Unavailable:
    return Unavailable(
        "github_app_manifest_save_failed",
        f"GitHub created the App {created.slug}, but it could not be saved here, and GitHub "
        f"shows its secrets only once. Delete it at {created.html_url} and start again, or "
        "generate a private key and client secret there and enter them below.",
    )


def _app_changed(what_to_do: str) -> Refused:
    return Refused(
        "conflict",
        "github_app_changed",
        "The GitHub App settings were changed after you started, so nothing was replaced. "
        f"{what_to_do}",
    )


async def _reviewed_revision(store: Storage, state: str) -> int:
    """The settings' revision, at which the App is still the one configured at the start.

    Read from the database: this process may not have heard yet of what another one saved.
    """
    revision, values = await store.settings.read_settings()
    if str(values.get("github_app_id") or "").strip() != oauth_state_note(state):
        raise _app_changed("If GitHub shows the new App, delete it there and start again.")
    return revision


async def finish_manifest(
    store: Storage,
    *,
    admin_id: str,
    admin_ip: str,
    code: str,
    state: str,
) -> CreatedApp:
    """Consume the administrator's state, exchange the code and save the App.

    Refused when another App was configured since the start, which nobody agreed to replace.
    """
    _github_ready()
    if not _CODE.fullmatch(code):
        raise Refused(
            "invalid",
            "github_app_manifest_code_invalid",
            "GitHub did not accept this setup link: it expired or was already used. "
            "Start again from Admin Settings.",
        )
    try:
        await consume_oauth_state(
            store.source_control, state=state, user_id=admin_id, provider=STATE_PROVIDER
        )
    except OAuthStateError:
        raise Refused(
            "invalid",
            "github_app_manifest_state_invalid",
            "This setup link expired or was already used. Start again from Admin Settings.",
        ) from None
    reviewed = await _reviewed_revision(store, state)
    created = await convert_code(code)
    coauthor = await bot_coauthor(created)
    install_url = f"{GITHUB_WEB}/apps/{created.slug}/installations/new"
    values: dict[str, Any] = {
        "github_app_private_key": created.pem,
        "github_app_client_secret": created.client_secret,
        "github_app_client_id": created.client_id,
        "github_app_install_url": install_url,
        "github_app_id": str(created.app_id),
    }
    if coauthor:
        values["github_coauthor"] = coauthor
    try:
        revision, encoded = await store.settings.update_settings(
            settings.encode_changes(values),
            actor_id=admin_id,
            admin_ip=admin_ip,
            expected_revision=reviewed,
        )
    except SettingsRevisionConflict:
        raise _app_changed(
            f"GitHub created the App {created.slug}: delete it at {created.html_url} and start "
            "again."
        ) from None
    except (ValueError, settings.SettingsEncryptionError):
        logger.exception(
            "github_app_manifest_save_failed",
            extra={"event": "github_app_manifest_save_failed", "app_id": created.app_id},
        )
        raise _save_failed(created) from None
    logger.info(
        "github_app_manifest_saved",
        extra={
            "event": "github_app_manifest_saved",
            "app_id": created.app_id,
            "slug": created.slug,
        },
    )
    use_saved_settings(revision, encoded)
    return CreatedApp(
        app_id=created.app_id,
        slug=created.slug,
        name=created.name,
        owner=created.owner,
        html_url=created.html_url,
        install_url=install_url,
        coauthor=coauthor,
        revision=revision,
    )
