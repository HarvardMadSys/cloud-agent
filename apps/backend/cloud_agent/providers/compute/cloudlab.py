"""CloudLab Portal API adapter.

Wire contract: https://gitlab.flux.utah.edu/emulab/portal-api/-/blob/master/openapi.json
Its example server is a development HTTP endpoint; production must name the
verified HTTPS one.
"""

from __future__ import annotations

import json
import re
import socket
import ssl
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Literal, cast
from urllib.parse import urlencode, urlsplit
from uuid import UUID
from xml.etree import ElementTree

import httpx
from pydantic import Field, field_validator, model_validator

from cloud_agent.domain.cloudlab import MAX_CLOUDLAB_NODE_TYPES
from cloud_agent.domain.compute import CREDENTIAL_ADDRESS_CHANGED
from cloud_agent.outbound.http_body import IDENTITY_ENCODING_HEADERS
from cloud_agent.outbound.network_failure import (
    certificate_problem,
    failure_causes,
)
from cloud_agent.ports.external.compute_provider import (
    AcquireRequest,
    AcquisitionResolution,
    ComputeProvider,
    ExtendRequest,
    NodeObservation,
    OperationIntent,
    ProviderCapabilities,
    ProviderError,
    ProviderReceipt,
    ResourceObservation,
    ResourceRef,
    UnsupportedCapability,
    safe_diagnostic_label,
)
from cloud_agent.providers.compute import cloud_common
from cloud_agent.providers.compute.cloud_common import (
    CloudNodeConfig,
    exchange,
    observed,
    observed_extension,
    validated_https_url,
)
from cloud_agent.providers.compute.compute_secrets import CredentialElsewhere
from cloud_agent.providers.compute.ssh import server_public_key

if TYPE_CHECKING:
    from collections.abc import Callable
    from urllib.parse import SplitResult

    from cloud_agent.ports.external.compute_provider import DiagnosticReason, SecretResolver


class CloudLabConfig(CloudNodeConfig):
    """CloudLab experiment scope and credential references, never token values."""

    project: str = Field(min_length=1, max_length=128)
    name: str | None = Field(default=None, max_length=16, pattern=r"^[a-zA-Z][a-zA-Z0-9-]*$")
    profile_name: str | None = None
    profile_project: str | None = None
    group: str | None = None
    duration: int = Field(default=4, ge=1, le=168)
    bindings: dict[str, Any] = Field(default_factory=dict)
    # Empty submits the profile's own hardware choice.
    node_types: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")]] = Field(
        default_factory=list, max_length=MAX_CLOUDLAB_NODE_TYPES
    )
    node_type_binding: str = Field(default="phystype", pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

    @model_validator(mode="after")
    def validate_node_types(self) -> CloudLabConfig:
        """Reject ambiguous preference orders before any allocation request."""
        if len(self.node_types) != len(set(self.node_types)):
            raise ValueError("CloudLab preferred node types must be distinct")
        return self

    @field_validator("external_id")
    @classmethod
    def validate_external_id(cls, value: str | None) -> str | None:
        """Canonicalize an experiment UUID before constructing a request URL."""
        return str(UUID(value)) if value else None


#: Points a failure the administrator can correct at the setting that causes it.
_CHECK_URL = "Check the CloudLab API address in Admin Settings."
_SENSITIVE_LABEL = re.compile(
    r"token|secret|password|credential|bearer|api[_-]?key|jwt", re.IGNORECASE
)
#: Node or resource shortages, named explicitly in a completed rejection.
_CAPACITY = re.compile(
    r"\b(?:insufficient|not enough)\s+"
    r"(?:(?:available|free|physical|matching)\s+)*(?:nodes?|resources?)\b"
    r"|\b(?:node|resource) capacity (?:is )?(?:unavailable|exhausted|insufficient)\b",
    re.IGNORECASE,
)
#: The Portal's 401 for a token whose CloudLab user was removed or deactivated
#: ("No such user: <uid index>"): only a token made by an active user helps.
_USER_GONE = re.compile(r"\bno such user\b", re.IGNORECASE)
TOKEN_REJECTED = (
    "CloudLab rejected this API token. Save a current Portal API token on this CloudLab account."
)
TOKEN_USER_GONE = (
    "CloudLab no longer has the user this API token belongs to. Sign in to CloudLab as an "
    "active user, create a Portal API token, and save it on this CloudLab account."
)
#: How long an unanswered create may still land. CloudLab has answered a
#: create only after its 60-second read limit; none has been seen to appear
#: later than a few minutes.
_UNANSWERED_CREATE_GRACE = timedelta(minutes=15)
#: CloudLab stamps creation itself; allow for its clock running behind.
_CREATE_CLOCK_SKEW = timedelta(minutes=5)
_MAX_MANIFEST_CHARS = 2 * 1024 * 1024
_REASON_CODES = frozenset(
    {
        "capacity_unavailable",
        "invalid_parameter",
        "invalid_profile_binding",
        "permission_denied",
        "profile_not_found",
        "rate_limited",
        "reservation_conflict",
    }
)
_STATES: dict[str, Literal["pending", "ready", "failed", "terminated"]] = {
    "ready": "ready",
    "terminated": "terminated",
    "destroyed": "terminated",
    "failed": "failed",
    "failure": "failed",
    **dict.fromkeys(
        (
            "created",
            "creating",
            "provisioning",
            "provisioned",
            "imaging",
            "booting",
            "scheduled",
            "deferred",
            "terminating",
        ),
        "pending",
    ),
}


def _portal_error(body: dict[str, Any]) -> str:
    """The Portal's short error, or "": never a body that could echo a credential."""
    error = body.get("error")
    text = " ".join(error.split()) if isinstance(error, str) else ""
    return "" if text == "Internal server error" or len(text) > 300 else text


def _wire_bindings(bindings: dict[str, Any]) -> dict[str, Any]:
    """Send parameter values the way the Portal stores them.

    Since 2026-10-09 the Portal answers a JSON boolean binding with HTTP 400
    ("Not a HASH reference"); it parses booleans from "True"/"False" itself.
    """
    return {
        key: ("True" if value else "False") if isinstance(value, bool) else value
        for key, value in bindings.items()
    }


def _operation_name(method: str, path: str) -> str:
    """Name the Portal operation without its IDs or query values."""
    resource, *rest = path.split("?", 1)[0].strip("/").split("/")
    if len(rest) == 2:
        return f"{resource}.manifests.read"
    if rest:
        verb = {"GET": "read", "PUT": "update", "DELETE": "delete"}[method]
    elif resource == "profiles":
        verb = "read"
    else:
        verb = "create" if method == "POST" else "list"
    return f"{resource}.{verb}"


def _error_text(body: dict[str, Any]) -> str:
    """The public messages of a provider error body, for classification only."""
    parts: list[str] = []
    for key in ("error", "message", "detail"):
        value = body.get(key)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            # FastAPI lists validation errors as objects. Read only their
            # message: ``input`` can echo submitted credentials.
            parts.extend(
                item["msg"]
                for item in value
                if isinstance(item, dict) and isinstance(item.get("msg"), str)
            )
    return " ".join(" ".join(parts).split()).lower()


def _reason_code(status: int, body: dict[str, Any]) -> DiagnosticReason:
    """Map provider text to a stable reason code; never return that text."""
    text = _error_text(body)
    if status == 401 and _USER_GONE.search(text):
        return "account_not_found"
    if status in {401, 403}:
        return "authorization_denied"
    if status == 404:
        return "resource_not_found"
    if isinstance(code := body.get("code"), str) and code in _REASON_CODES:
        return cast("DiagnosticReason", code)
    if status == 429:
        if "rate limit" in text or "too many requests" in text:
            return "rate_limited"
        if any(word in text for word in ("capacity", "free node", "physical node", "reservation")):
            return "capacity_unavailable"
        return "rate_limited_or_capacity"
    if status in {400, 422}:
        if "not a hash reference" in text or (
            any(word in text for word in ("binding", "parameter"))
            and any(word in text for word in ("invalid", "unknown", "required", "not a"))
        ):
            return "invalid_profile_binding"
        if "profile" in text:
            return "profile_rejected"
        if "project" in text and any(word in text for word in ("permission", "member", "denied")):
            return "project_access_denied"
        return "invalid_parameter" if status == 422 else "invalid_request"
    return "provider_server_error" if status >= 500 else "http_rejected"


def _connection_failure(error: BaseException, url: SplitResult) -> tuple[DiagnosticReason, str]:
    """Name why no byte reached CloudLab: a fixed reason code and message.

    The message names the configured endpoint, never provider exception text,
    which is inspected only to choose among fixed phrases.
    """
    endpoint, host = url.netloc, url.hostname
    causes = failure_causes(error)
    unreachable = "CloudLab could not be reached:"
    certificate = certificate_problem(causes)
    if certificate is not None:
        problem = {
            "expired": "has expired.",
            "name_mismatch": f"is not valid for {host}. {_CHECK_URL}",
        }.get(certificate, "could not be verified.")
        return "tls_verification_failed", f"{unreachable} the certificate at {endpoint} {problem}"
    if any(isinstance(cause, socket.gaierror) for cause in causes):
        return "connect_failed", f"{unreachable} {host} does not resolve. {_CHECK_URL}"
    if any(isinstance(cause, ConnectionRefusedError) for cause in causes):
        return "connect_failed", f"{unreachable} {endpoint} refused the connection. {_CHECK_URL}"
    if isinstance(error, httpx.ConnectTimeout | httpx.PoolTimeout):
        # Checked before other TLS errors: a handshake the timeout cut short
        # leaves an SSLWantReadError behind, which is no certificate problem.
        return "connect_failed", (
            f"{unreachable} {endpoint} did not accept a connection within "
            f"{cloud_common.STEP_TIMEOUT_S:g} seconds. Check the CloudLab API address in Admin Settings and "
            "any firewall between this server and CloudLab."
        )
    if any(isinstance(cause, ConnectionResetError) for cause in causes):
        return "connect_failed", (
            f"{unreachable} the connection to {endpoint} was reset. "
            "Check for a firewall or proxy between this server and CloudLab."
        )
    if any(
        isinstance(cause, ssl.SSLError)
        and not isinstance(cause, ssl.SSLWantReadError | ssl.SSLWantWriteError)
        for cause in causes
    ):
        return "tls_verification_failed", (
            f"{unreachable} the TLS handshake with {endpoint} failed. "
            "Check that the CloudLab API address in Admin Settings names CloudLab's HTTPS port."
        )
    return "connect_failed", f"CloudLab could not be reached at {endpoint}."


def _response_failure(error: BaseException, endpoint: str) -> str:
    """Name why a read sent to CloudLab got no complete response, in fixed phrases."""
    if isinstance(error, httpx.ProxyError):
        return (
            "CloudLab could not be reached: the outbound proxy refused the connection "
            f"to {endpoint}."
        )
    if isinstance(error, httpx.TimeoutException):
        return (
            f"CloudLab at {endpoint} did not answer within {cloud_common.STEP_TIMEOUT_S:g} seconds."
        )
    if isinstance(error, TimeoutError):
        return (
            f"CloudLab at {endpoint} did not finish answering within "
            f"{cloud_common.REQUEST_DEADLINE_S:g} seconds."
        )
    return f"CloudLab at {endpoint} did not return a complete response."


def _safe_label(value: object) -> str | None:
    """A short label, refusing obvious and opaque credential values."""
    if (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value)
        and not _SENSITIVE_LABEL.search(value)
        and not re.fullmatch(r"[A-Za-z0-9_-]{32,}", value)
    ):
        return value
    return None


def _labels(
    config: CloudLabConfig, *, external_id: str | None = None, intent: OperationIntent | None = None
) -> dict[str, str]:
    """What a diagnostic says about the call: IDs, and configured names that are safe to keep."""

    def binding(*keys: str) -> object:
        values = (config.bindings.get(key) for key in keys)
        return next((value for value in values if isinstance(value, str)), None)

    labels = {
        "requested_project": _safe_label(config.project),
        "requested_profile": _safe_label(config.profile_name),
        "requested_profile_project": _safe_label(config.profile_project),
        "requested_site": _safe_label(binding("site", "cluster")),
        "requested_hardware": _safe_label(binding("phystype", "hardware", "node_type")),
        "external_id": external_id,
        "operation_id": intent and intent.operation_id,
        "allocation_id": intent and intent.allocation_id,
    }
    return {key: value for key, value in labels.items() if value}


def _registration_bindings(config: CloudLabConfig, request: AcquireRequest) -> dict[str, str]:
    """Parameters of deploy/cloudlab/cloud-agent-node.py that register the node's host keys.

    Only the outgoing request carries the token, never the persisted configuration.
    """
    if config.host_key_source != "registration":
        return {}
    if request.registration is None:
        raise ProviderError("registration_unavailable", "Node registration is not configured")
    return {
        "registrationUrl": request.registration.url,
        "registrationToken": request.registration.token.get_secret_value(),
    }


def _attempt_name(
    name: str, node_types: list[str], node_type: str | None, skipped: tuple[str, ...]
) -> str:
    """The experiment name for one submission of an acquisition.

    CloudLab may still hold a deleted experiment's name while it tears it
    down. So once a type was skipped, each submission is named after its type's
    place in the list: a type is tried again only an hour after its experiment
    was deleted. The first submission keeps the plain name, within CloudLab's
    16 characters.
    """
    if not skipped or node_type is None:
        return name
    return f"{name[:13].rstrip('-')}-{node_types.index(node_type):02d}"


def _experiment_name(config: CloudLabConfig, intent: OperationIntent) -> str:
    return config.name or "ca-" + intent.allocation_id.replace("-", "")[:13]


def _created_since(value: object, earliest: datetime) -> bool:
    try:
        created = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return False
    if created is None:
        return False
    return (created if created.tzinfo else created.replace(tzinfo=UTC)) >= earliest


@dataclass(frozen=True)
class _Reply:
    """A Portal response, and the labels a diagnostic may keep about its call."""

    status: int
    body: bytes
    too_large: bool
    request_id: str | None
    labels: dict[str, str]
    #: Whether it answers a read, which may be sent again when nobody can read its answer.
    read: bool

    def diagnostics(self, reason_code: DiagnosticReason) -> dict[str, str | int | bool]:
        return {
            "http_status": self.status,
            "provider_reason_code": reason_code,
            **({"provider_request_id": self.request_id} if self.request_id else {}),
            **self.labels,
        }

    def error(
        self,
        message: str,
        reason_code: DiagnosticReason = "invalid_response_shape",
        code: str = "invalid_response",
    ) -> ProviderError:
        return ProviderError(
            code,
            message,
            retryable=self.read and code == "invalid_response",
            diagnostics=self.diagnostics(reason_code),
        )

    def error_body(self) -> dict[str, Any]:
        with suppress(ValueError):
            body = json.loads(self.body)
            if isinstance(body, dict):
                return body
        return {}

    def json(self) -> dict[str, Any]:
        if self.too_large:
            raise self.error("CloudLab response exceeds the size limit", "response_too_large")
        try:
            value = json.loads(self.body)
        except ValueError:
            raise self.error("CloudLab returned invalid JSON", "invalid_json_response") from None
        if not isinstance(value, dict):
            raise self.error("CloudLab returned an invalid object")
        return value


def _refusal(reply: _Reply, method: str) -> ProviderError:
    """What an unsuccessful status means, with the Portal's own error only for a 5xx."""
    status = reply.status
    body = reply.error_body()
    reason = _reason_code(status, body)
    detail = _portal_error(body)
    retryable = False
    if status == 401:
        code = "credential_invalid"
        message = TOKEN_USER_GONE if reason == "account_not_found" else TOKEN_REJECTED
    elif status == 403:
        code, message = "permission_denied", "CloudLab denied access"
    elif status == 404:
        code, message = "not_found", "CloudLab experiment was not found"
    elif status == 429 and _CAPACITY.search(detail):
        code = reason = "capacity_unavailable"
        message, retryable = "CloudLab has no matching node capacity", True
    elif status == 429:
        code, message, retryable = "rate_limited", "CloudLab request limit reached", True
    elif status >= 500:
        # A server error after a mutation may follow a committed create.
        # Without a provider idempotency key, a name match cannot prove
        # that the returned experiment belongs to this operation.
        retryable = method == "GET"
        code = "temporarily_unavailable" if retryable else "result_unknown"
        message = detail or "CloudLab could not confirm the request"
    else:
        code, message = "request_rejected", "CloudLab rejected the request"
    return ProviderError(code, message, retryable=retryable, diagnostics=reply.diagnostics(reason))


class CloudLabProvider(ComputeProvider):
    """Adapt CloudLab experiments to the common resource lifecycle contract."""

    def __init__(
        self,
        *,
        api_url: Callable[[], str],
        resolver: SecretResolver,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_url = api_url
        self._resolver = resolver
        self._client = client

    @staticmethod
    def observation_diagnostics(
        observation: ResourceObservation, *, reason_code: DiagnosticReason
    ) -> dict[str, str | int | bool]:
        """Summarize a successful CloudLab read without retaining provider text."""
        config = observation.ref.config
        details: dict[str, str | int | bool] = {
            "provider_operation": "experiments.read",
            "provider_reason_code": reason_code,
            "external_id": observation.ref.external_id,
            "provider_state": observation.state,
            "provider_observed_at": observation.observed_at.isoformat(),
        }
        project = config.get("project")
        if isinstance(project, str) and safe_diagnostic_label(project):
            details["requested_project"] = project
        if observation.provider_http_status is not None:
            details["http_status"] = observation.provider_http_status
        if observation.provider_request_id is not None:
            details["provider_request_id"] = observation.provider_request_id
        for source, target in (
            ("profile_name", "requested_profile"),
            ("profile_project", "requested_profile_project"),
        ):
            value = config.get(source)
            if isinstance(value, str) and safe_diagnostic_label(value):
                details[target] = value
        bindings = config.get("bindings")
        if isinstance(bindings, dict):
            for keys, target in (
                (("site", "cluster"), "requested_site"),
                (("phystype", "hardware", "node_type"), "requested_hardware"),
            ):
                value = next(
                    (bindings[key] for key in keys if isinstance(bindings.get(key), str)), None
                )
                if isinstance(value, str) and safe_diagnostic_label(value):
                    details[target] = value
        return details

    def capabilities(self) -> ProviderCapabilities:
        """Return the actions this adapter implements."""
        return ProviderCapabilities(
            acquisition_modes=("attach", "provision"),
            can_extend=True,
            can_release=True,
            recovers_unanswered_create=True,
            places_after_accepting=True,
            lists_resources=True,
        )

    def validate_config(self, mode: str, config: dict[str, Any]) -> dict[str, Any]:
        """Validate a specific acquisition mode and return persistable parameters."""
        if mode not in self.capabilities().acquisition_modes:
            raise UnsupportedCapability(mode)
        parsed = CloudLabConfig.model_validate(config)
        if mode == "attach" and parsed.external_id is None:
            raise ProviderError(
                "invalid_configuration", "An experiment UUID is required for attach"
            )
        if mode == "provision" and (
            not parsed.profile_name or not parsed.profile_project or parsed.external_id
        ):
            raise ProviderError(
                "invalid_configuration",
                "Provision requires a profile and its project, without an existing experiment ID",
            )
        parsed.check_ssh_access(mode)
        return parsed.model_dump(mode="json", exclude_none=True)

    async def validate_connection(self, credential_ref: str) -> None:
        """Validate token access without creating or changing any experiment."""
        await self._list("experiments", {}, credential_ref, {})

    async def _call(
        self,
        method: str,
        path: str,
        credential_ref: str,
        labels: dict[str, str],
        payload: dict[str, Any] | None = None,
    ) -> _Reply:
        """Send one request and return its reply, or raise for one that did not succeed.

        Collections need their trailing slash: a redirect must never carry the
        account's token.
        """
        # Read the endpoint before awaiting the credential, so an admin edit
        # cannot change the destination midway through this request.
        api_url = validated_https_url(self._api_url())
        if not api_url:
            raise ProviderError(
                "provider_unavailable", "CloudLab API endpoint is not configured correctly"
            )
        try:
            token = (await self._resolver.resolve(credential_ref, address=api_url)).strip()
        except CredentialElsewhere as exc:
            raise ProviderError(CREDENTIAL_ADDRESS_CHANGED, str(exc)) from None
        if not token or "\n" in token or "\r" in token:
            raise ProviderError("credential_invalid", "CloudLab credential is missing or malformed")
        labels = {"provider_operation": _operation_name(method, path), **labels}
        headers = {"X-Api-Token": token, "X-Api-Elaborate": "true", **IDENTITY_ENCODING_HEADERS}
        try:
            answer = await exchange(self._client, method, api_url + path, headers, payload)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            # No byte of the request left this process: the TCP or TLS
            # handshake failed (the API host has intermittently served an
            # expired certificate). Even a mutation is safe to send again.
            reason, message = _connection_failure(exc, urlsplit(api_url))
            raise ProviderError(
                "temporarily_unavailable",
                message,
                retryable=True,
                diagnostics={"provider_reason_code": reason, **labels},
            ) from None
        except (httpx.RequestError, TimeoutError) as exc:
            if method != "GET":
                raise ProviderError(
                    "result_unknown",
                    "CloudLab request outcome is unknown",
                    diagnostics={"provider_reason_code": "request_outcome_unknown", **labels},
                ) from None
            raise ProviderError(
                "temporarily_unavailable",
                _response_failure(exc, urlsplit(api_url).netloc),
                retryable=True,
                diagnostics={"provider_reason_code": "request_failed", **labels},
            ) from None
        request_id = None
        with suppress(ValueError):
            request_id = str(UUID(answer.headers.get("x-request-id", "")))
        reply = _Reply(
            answer.status, answer.body, answer.too_large, request_id, labels, method == "GET"
        )
        if reply.status >= 300:
            raise _refusal(reply, method)
        return reply

    async def _list(
        self,
        collection: str,
        query: dict[str, str],
        credential_ref: str,
        labels: dict[str, str],
    ) -> tuple[_Reply, list[Any]]:
        path = f"/{collection}/" + ("?" + urlencode(query) if query else "")
        reply = await self._call("GET", path, credential_ref, labels)
        listed = reply.json().get(collection)
        if not isinstance(listed, list):
            raise reply.error(f"CloudLab API endpoint did not return a list of {collection}")
        return reply, listed

    async def _require_profile(self, config: CloudLabConfig, labels: dict[str, str]) -> None:
        """Reject a missing profile before create. A 500 from that create is not recoverable."""
        query = {
            "project": config.profile_project or "",
            "profile_name": config.profile_name or "",
        }
        reply, profiles = await self._list("profiles", query, config.credential_ref, labels)
        if not any(
            isinstance(item, dict)
            and item.get("name") == config.profile_name
            and item.get("project") == config.profile_project
            for item in profiles
        ):
            raise reply.error(
                f"CloudLab project {config.profile_project} has no profile {config.profile_name}.",
                "profile_not_found",
                "request_rejected",
            )

    @staticmethod
    def _candidates(
        config: CloudLabConfig, skip: tuple[str, ...], labels: dict[str, str]
    ) -> list[str | None]:
        """The node types to submit, most preferred first.

        Whether a type has a node free for the experiment's whole duration is
        known only once CloudLab places the experiment: one whose free nodes
        other projects have reserved is accepted, then failed within a minute.
        Its reservation search cannot tell beforehand, since a project whose
        reservations need approval gets no slot before the next business
        morning. So the preferences go in order, less the types this
        acquisition was refused (``skip``). An explicit node type binding wins
        over them; None submits the bindings unchanged.
        """
        explicit = config.bindings.get(config.node_type_binding)
        pinned = explicit.strip() if isinstance(explicit, str) else explicit is not None
        if pinned or not config.node_types:
            return [None]
        candidates: list[str | None] = [t for t in config.node_types if t not in skip]
        if not candidates:
            raise ProviderError(
                "capacity_unavailable",
                "CloudLab could not place any preferred node type in the last hour.",
                retryable=True,
                diagnostics={
                    "provider_operation": "experiments.create",
                    "provider_reason_code": "preferred_types_refused",
                    **labels,
                },
            )
        return candidates

    async def acquire(self, request: AcquireRequest, intent: OperationIntent) -> ProviderReceipt:
        """Create the experiment, or attach to an existing one.

        No vendor idempotency key exists. The orchestrator must call this only
        on an unsent persisted intent; recovery must never re-POST it.
        """
        validated = self.validate_config(request.mode, request.config)
        config = CloudLabConfig.model_validate(validated)
        if request.mode == "attach":
            observation = await self.inspect(
                ResourceRef(external_id=str(config.external_id), config=validated)
            )
            if observation.state == "terminated":
                raise ProviderError("not_found", "The experiment no longer exists")
            return observed(observation)
        payload: dict[str, Any] = {
            "project": config.project,
            "profile_name": config.profile_name,
            "profile_project": config.profile_project,
            "duration": config.duration,
        }
        if config.group:
            payload["group"] = config.group
        registration = _registration_bindings(config, request)
        if config.ssh_credential_ref:
            # CloudLab installs this one extra key for the SSH user, so the
            # node accepts the server's key without the account holding it.
            payload["sshpubkey"] = server_public_key(
                await self._resolver.resolve(config.ssh_credential_ref)
            )
        labels = _labels(config, intent=intent)
        candidates = self._candidates(config, request.skip_node_types, labels)
        await self._require_profile(config, labels)
        name = _experiment_name(config, intent)
        for index, node_type in enumerate(candidates):
            bindings = dict(config.bindings)
            if node_type is not None:
                bindings[config.node_type_binding] = node_type
            payload["name"] = _attempt_name(
                name, config.node_types, node_type, request.skip_node_types
            )
            payload["bindings"] = _wire_bindings({**bindings, **registration})
            try:
                reply = await self._call(
                    "POST", "/experiments/", config.credential_ref, labels, payload
                )
                experiment = reply.json()
            except ProviderError as exc:
                if exc.code in {"result_unknown", "invalid_response"}:
                    return ProviderReceipt(outcome="unknown", diagnostics=exc.diagnostics)
                if exc.code == "capacity_unavailable" and index + 1 < len(candidates):
                    continue
                if exc.code == "request_rejected" and intent.unresolved_creates > 1:
                    return await self._refused_after_unanswered(config, intent, exc)
                raise
            try:
                external_id = str(UUID(str(experiment.get("id"))))
            except ValueError:
                return ProviderReceipt(
                    outcome="unknown",
                    diagnostics=reply.diagnostics("missing_or_invalid_experiment_id"),
                )
            # Save the resource ID and selected type at once, even if its
            # subsequent status request fails.
            return ProviderReceipt(
                outcome="pending",
                resource=self._experiment_ref(validated, external_id, payload["name"], bindings),
                diagnostics={**reply.diagnostics("request_accepted"), "external_id": external_id},
            )
        raise AssertionError("CloudLab acquisition has no hardware candidates")

    @staticmethod
    def _experiment_ref(
        validated: dict[str, Any], external_id: str, name: str, bindings: dict[str, Any]
    ) -> ResourceRef:
        return ResourceRef(
            external_id=external_id,
            config={**validated, "bindings": bindings, "name": name, "external_id": external_id},
        )

    async def _refused_after_unanswered(
        self, config: CloudLabConfig, intent: OperationIntent, refusal: ProviderError
    ) -> ProviderReceipt:
        """Read a create refused after an unanswered one; raise when it stands.

        The refusal may be the unanswered create's name, taken after all. While
        that cannot be read the outcome stays open rather than become a
        refusal. A create found is an earlier one: its node holds an older
        registration token than the newest, so an administrator decides.
        """
        try:
            taken = await self._experiments_named(config, intent)
        except ProviderError as lookup:
            return ProviderReceipt(outcome="unknown", diagnostics=lookup.diagnostics)
        if taken:
            raise ProviderError(
                "result_unknown",
                "An earlier create of this server went through after it was sent "
                "again. Find its experiment in the CloudLab project and resolve "
                "the operation with it, or delete it and confirm nothing was created.",
                diagnostics=refusal.diagnostics,
            ) from None
        raise refusal

    async def recover_acquire(self, intent: OperationIntent) -> AcquisitionResolution:
        """Resolve a previous acquisition without blindly creating another resource."""
        if intent.acquisition is None:
            return AcquisitionResolution(outcome="unknown")
        config = self.validate_config(intent.acquisition.mode, intent.acquisition.config)
        external_id = intent.known_external_id or config.get("external_id")
        if external_id:
            ref = ResourceRef(external_id=external_id, config=config)
        else:
            found = await self._unanswered_create(intent, config)
            if not isinstance(found, ResourceRef):
                return found
            ref = found
        receipt = observed(await self.inspect(ref))
        return AcquisitionResolution(outcome=receipt.outcome, receipt=receipt)

    async def _unanswered_create(
        self, intent: OperationIntent, validated: dict[str, Any]
    ) -> ResourceRef | AcquisitionResolution:
        """Identify a create CloudLab never answered, by the name it carried.

        CloudLab refuses a second experiment with a name the project already
        uses, so an experiment that carries this acquisition's name, profile
        and server key, created after it began, is the create's. Exactly one is
        adopted while it can still be the newest create's. None means not yet:
        a stuck create can still land, so a create is sent again only once none
        has appeared for the grace period, and a late one then makes CloudLab
        refuse the new one by its name rather than make a second experiment.
        """
        config = CloudLabConfig.model_validate(validated)
        if config.name:
            # Only a name made from the allocation's ID proves the experiment is
            # this create's; one an administrator chose may name another's.
            raise ProviderError(
                "result_unknown",
                "CloudLab did not answer the create of an experiment with a chosen name. "
                "Find it in the CloudLab project and resolve the operation with it, or "
                "confirm nothing was created.",
            )
        matches = await self._experiments_named(config, intent)
        if len(matches) > 1 or (matches and intent.unresolved_creates > 1):
            raise ProviderError(
                "result_unknown",
                "Several CloudLab experiments carry this server's name, or one appeared "
                "after the server was created again. Resolve the operation with the "
                "right experiment, then delete the others in the CloudLab project.",
            )
        if matches:
            experiment = matches[0]
            bindings = dict(config.bindings)
            listed = experiment.get("bindings")
            node_type = listed.get(config.node_type_binding) if isinstance(listed, dict) else None
            if node_type in config.node_types:
                bindings[config.node_type_binding] = node_type
            return self._experiment_ref(
                validated, str(UUID(str(experiment["id"]))), experiment["name"], bindings
            )
        sent = intent.submitted_at or intent.requested_at
        if datetime.now(UTC) - sent < _UNANSWERED_CREATE_GRACE:
            return AcquisitionResolution(outcome="unknown")
        if intent.unresolved_names_vary:
            # A create sent again might carry another name, which CloudLab
            # would accept beside a late one.
            raise ProviderError(
                "result_unknown",
                "A create sent after a node type was skipped was never answered, and a "
                "new one could carry another name. Find its experiment in the CloudLab "
                "project and resolve the operation with it, or confirm nothing was created.",
            )
        return AcquisitionResolution(outcome="not_created")

    async def _experiments_named(
        self, config: CloudLabConfig, intent: OperationIntent
    ) -> list[dict[str, Any]]:
        """The project's experiments this acquisition may have created."""
        name = _experiment_name(config, intent)
        # Every name a submission may have carried: recovery does not know
        # which types the acquisition had skipped when the create was sent.
        names = {name} | {
            _attempt_name(name, config.node_types, node_type, (node_type,))
            for node_type in config.node_types
        }
        _, listed = await self._list(
            "experiments",
            {"project": config.project},
            config.credential_ref,
            _labels(config, intent=intent),
        )
        key: list[str] = []
        if config.ssh_credential_ref:
            key = server_public_key(
                await self._resolver.resolve(config.ssh_credential_ref)
            ).split()[:2]

        def same_key(item: dict[str, Any]) -> bool:
            shown = item.get("sshpubkey")
            return not (key and shown) or (isinstance(shown, str) and shown.split()[:2] == key)

        earliest = intent.requested_at - _CREATE_CLOCK_SKEW
        return [
            item
            for item in listed
            if isinstance(item, dict)
            and item.get("name") in names
            and item.get("project") in {None, config.project}
            and item.get("profile_name") in {None, config.profile_name}
            and item.get("profile_project") in {None, config.profile_project}
            and same_key(item)
            and _created_since(item.get("created_at"), earliest)
        ]

    async def still_lists(self, ref: ResourceRef) -> bool:
        """Whether the project's list shows this experiment.

        Matched by UUID. The name would not do: a node type that is tried again after an
        hour gives the next experiment the name of the first.
        """
        config = CloudLabConfig.model_validate(ref.config)
        external_id = str(UUID(ref.external_id))
        query = {"project": config.project}
        labels = _labels(config, external_id=external_id)
        try:
            _, listed = await self._list(
                "experiments",
                {**query, "experiment_id": external_id},
                config.credential_ref,
                labels,
            )
        except ProviderError as exc:
            if exc.code != "not_found":
                raise
            # The filter may look it up as a read does, and that is the answer in question.
            _, listed = await self._list("experiments", query, config.credential_ref, labels)
        return any(
            isinstance(item, dict)
            and item.get("id") == external_id
            and _STATES.get(str(item.get("status", "")).lower()) != "terminated"
            for item in listed
        )

    async def inspect(self, ref: ResourceRef) -> ResourceObservation:
        """Observe the exact resource identity and its full known node scope."""
        config = CloudLabConfig.model_validate(ref.config)
        external_id = str(UUID(ref.external_id))
        labels = _labels(config, external_id=external_id)
        try:
            reply = await self._call(
                "GET", f"/experiments/{external_id}", config.credential_ref, labels
            )
        except ProviderError as exc:
            if exc.code != "not_found":
                raise
            # A 404 does not prove absence: credentials and project membership
            # can change what this token sees.
            raise ProviderError(
                "resource_visibility_unknown",
                "CloudLab cannot confirm this experiment's existence or visibility",
                diagnostics=exc.diagnostics,
            ) from None
        data = reply.json()
        if data.get("id") != external_id or data.get("project") != config.project:
            raise reply.error(
                "CloudLab experiment identity or project differs from the authorized scope",
                "resource_identity_mismatch",
                "resource_identity_mismatch",
            )
        raw = str(data.get("status", "unknown")).lower()
        expires = None
        if data.get("expires_at"):
            with suppress(TypeError, ValueError):
                expires = datetime.fromisoformat(data["expires_at"])
            if expires is None or expires.tzinfo is None:
                raise reply.error(
                    "CloudLab expiry is not a timezone-aware timestamp", "invalid_expiry_timestamp"
                )
        ready = raw == "ready"
        logins = (
            await self._manifest_logins(external_id, config, labels)
            if ready and config.ssh_username and data.get("aggregates")
            else {}
        )
        nodes, every_node_read = self._nodes(external_id, config, data.get("aggregates"), logins)
        return ResourceObservation(
            ref=ref,
            state=_STATES.get(raw, "unknown"),
            raw_state=raw[:128],
            observed_at=datetime.now(UTC),
            expires_at=expires,
            lease_known=expires is not None,
            nodes=tuple(nodes),
            scope_complete=ready and every_node_read,
            provider_http_status=reply.status,
            provider_request_id=reply.request_id,
        )

    async def _manifest_logins(
        self, external_id: str, config: CloudLabConfig, labels: dict[str, str]
    ) -> dict[tuple[str, str], tuple[str, int]]:
        """Read each node's SSH login for the configured user from the manifests."""
        reply = await self._call(
            "GET", f"/experiments/{external_id}/manifests", config.credential_ref, labels
        )
        logins: dict[tuple[str, str], tuple[str, int]] = {}
        for aggregate_id, manifest in reply.json().items():
            if (
                not isinstance(manifest, str)
                or len(manifest) > _MAX_MANIFEST_CHARS
                or "<!DOCTYPE" in manifest.upper()
                or "<!ENTITY" in manifest.upper()
            ):
                raise reply.error("CloudLab returned an invalid manifest", "invalid_manifest")
            try:
                for node in ElementTree.fromstring(manifest).findall("{*}node"):
                    for login in node.findall("{*}services/{*}login"):
                        if (
                            login.get("authentication") == "ssh-keys"
                            and login.get("username") == config.ssh_username
                            and (address := login.get("hostname"))
                        ):
                            logins[(aggregate_id, str(node.get("client_id")))] = (
                                address,
                                int(login.get("port", "22")),
                            )
            except (ElementTree.ParseError, ValueError):
                raise reply.error(
                    "CloudLab returned an invalid SSH manifest", "invalid_ssh_manifest"
                ) from None
        return logins

    @staticmethod
    def _nodes(
        external_id: str,
        config: CloudLabConfig,
        aggregates: object,
        logins: dict[tuple[str, str], tuple[str, int]],
    ) -> tuple[list[NodeObservation], bool]:
        """The experiment's nodes, and whether every aggregate and node could be read."""
        if not isinstance(aggregates, dict) or not aggregates:
            return [], False
        found: dict[str, NodeObservation] = {}
        complete = True
        for aggregate_id, aggregate in aggregates.items():
            nodes = aggregate.get("nodes") if isinstance(aggregate, dict) else None
            if not isinstance(nodes, list) or not nodes:
                complete = False
                continue
            for node in nodes:
                if not isinstance(node, dict) or not node.get("urn") or not node.get("client_id"):
                    complete = False
                    continue
                node_id = f"{aggregate_id}:{node['client_id']}"
                if node_id in found:
                    raise ProviderError(
                        "invalid_response", "CloudLab returned duplicate node identities"
                    )
                # The manifest is authoritative for forwarded VM SSH ports:
                # never assume port 22 for a login it does not show.
                login = logins.get((aggregate_id, str(node["client_id"])))
                found[node_id] = NodeObservation(
                    provider_node_id=node_id,
                    instance_identity=f"{external_id}:{node_id}:{node['urn']}",
                    display_name=str(node.get("hostname") or node["client_id"]),
                    connection=config.connection(*login) if login else None,
                )
        return list(found.values()), complete and bool(found)

    async def extend(self, ref: ResourceRef, request: ExtendRequest) -> ProviderReceipt:
        """Request the fixed expiration target and preserve its actual observed result."""
        config = CloudLabConfig.model_validate(ref.config)
        if request.target_expires_at.tzinfo is None:
            raise ProviderError("invalid_configuration", "Extension target must include a timezone")
        external_id = str(UUID(ref.external_id))
        try:
            reply = await self._call(
                "PUT",
                f"/experiments/{external_id}",
                config.credential_ref,
                _labels(config, external_id=external_id),
                {
                    "expires_at": request.target_expires_at.astimezone(UTC).isoformat(),
                    "reason": request.reason,
                },
            )
            # The documented success body is an Experiment. Any other leaves
            # the mutation uncertain: never replay it blindly or accept it.
            accepted = reply.json().get("id") == external_id and reply.status == 200
        except ProviderError as exc:
            if exc.code in {"result_unknown", "invalid_response"}:
                return ProviderReceipt(outcome="unknown", resource=ref, diagnostics=exc.diagnostics)
            raise
        if not accepted:
            return ProviderReceipt(
                outcome="unknown",
                resource=ref,
                diagnostics=reply.diagnostics("resource_identity_mismatch"),
            )
        return await observed_extension(self, ref, request)

    async def release(self, ref: ResourceRef, intent: OperationIntent) -> ProviderReceipt:
        """Terminate the immutable experiment UUID; exact-ID DELETE replay is safe.

        A second DELETE cannot affect a later experiment with the same name.
        Only the documented 204 proves deletion. A 404 may reflect lost
        visibility and cannot confirm a previously ambiguous operation.
        """
        config = CloudLabConfig.model_validate(ref.config)
        external_id = str(UUID(ref.external_id))
        try:
            reply = await self._call(
                "DELETE",
                f"/experiments/{external_id}",
                config.credential_ref,
                _labels(config, external_id=external_id),
            )
        except ProviderError as exc:
            if exc.code in {"result_unknown", "not_found"}:
                return ProviderReceipt(outcome="unknown", resource=ref, diagnostics=exc.diagnostics)
            raise
        if reply.status != 204:
            return ProviderReceipt(
                outcome="unknown", resource=ref, diagnostics=reply.diagnostics("http_rejected")
            )
        # Keep that evidence at once rather than lose it to a failing GET.
        return ProviderReceipt(
            outcome="confirmed",
            resource=ref,
            diagnostics=reply.diagnostics("request_accepted"),
            observation=ResourceObservation(
                ref=ref,
                state="terminated",
                raw_state="delete_acknowledged",
                observed_at=datetime.now(UTC),
                provider_http_status=reply.status,
                lease_known=True,
                scope_complete=True,
            ),
        )
