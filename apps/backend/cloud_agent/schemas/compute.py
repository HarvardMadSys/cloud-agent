"""Write contracts for administrator-owned compute resources."""

from __future__ import annotations

import base64
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    field_validator,
    model_validator,
)

from cloud_agent.domain.compute import LastCopyReason, validate_sandbox_storage_path
from cloud_agent.domain.compute_values import (
    ChameleonDefaults,
    CloudLabAutoscalingPolicy,
    CloudLabDefaults,
    RenewalPolicy,
)
from cloud_agent.schemas._datetimes import (
    AwareUtcDatetime,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.storable_fields import DbBigint


class ComputeRequest(BaseModel):
    """Reject misspelled commands rather than silently dropping controls."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _keep_exact_text(value: Any, handler: ValidatorFunctionWrapHandler) -> SecretStr:
    # Deployment inputs are stored byte for byte: an OpenSSH key needs its final newline.
    secret = handler(value)
    if isinstance(value, str) and secret.get_secret_value():
        return SecretStr(value)
    return secret


#: A server setup entered by hand, its release bundle included. This release's bundle makes it
#: 3.4 MiB; as base64, the limit holds one of about 11 MiB beside the setup's files.
MAX_DEPLOYMENT_PROFILE_REQUEST_BYTES = 16 * 1024 * 1024


DeploymentInput = Annotated[
    SecretStr, WrapValidator(_keep_exact_text), Field(min_length=1, max_length=65536)
]


class UpdateCloudLabAutoscaling(ComputeRequest):
    """Compare and replace the autoscaling policy observed by an administrator."""

    expected_revision: DbBigint = Field(ge=0)
    policy: CloudLabAutoscalingPolicy


class AddComputeConnection(ComputeRequest):
    """Create a named, write-only credential in the control plane."""

    name: str = Field(min_length=1, max_length=120)
    provider_id: Literal["existing_ssh", "cloudlab", "chameleon"]
    configuration: dict[str, Any] = Field(default_factory=dict)
    secret: SecretStr = Field(min_length=1, max_length=65536)


class GenerateSshKey(ComputeRequest):
    """Name an SSH key the control plane makes; only its public half is shown."""

    name: str = Field(min_length=1, max_length=120)


class UpdateComputeConnection(ComputeRequest):
    """Replace a credential only against the revision the editor observed."""

    expected_revision: DbBigint = Field(ge=0)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    configuration: dict[str, Any] | None = None
    secret: SecretStr | None = Field(default=None, min_length=1, max_length=65536)


class AddDeploymentProfile(ComputeRequest):
    """Create a reviewed Host deployment profile from write-only Admin inputs."""

    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    label: str = Field(min_length=1, max_length=120)
    deployment_sha: str = Field(pattern=r"^[a-f0-9]{40}$")
    deploy_root: str = Field(default="/opt/cloud-agent", pattern=r"^/[a-zA-Z0-9/_-]+$")
    environment: DeploymentInput
    files: dict[str, DeploymentInput] = Field(min_length=1, max_length=24)
    source_bundle_base64: SecretStr = Field(min_length=1)
    install_prerequisites: bool = True
    timeout_seconds: int = Field(default=3600, ge=60, le=7200)
    data_mount: str | None = Field(default=None, pattern=r"^/[a-zA-Z0-9/_-]+$")

    def bundle(self) -> bytes:
        """Decode the bundle; the route bounds the request it comes in."""
        try:
            encoded = self.source_bundle_base64.get_secret_value().encode("ascii")
            payload = base64.b64decode(encoded, validate=True)
        except (UnicodeError, ValueError):
            raise ValueError("invalid deployment bundle") from None
        if not payload:
            raise ValueError("invalid deployment bundle")
        return payload


class SignInKey(ComputeRequest):
    """The one saved SSH key every server and Server setup's machine sign in with."""

    ssh_connection_id: str = Field(min_length=1, max_length=128)


#: The revision of the defaults the administrator reviewed. Without one the save replaces whatever is
#: saved. It is none of the values, so no dump of them holds it.
_ReviewedRevision = Annotated[DbBigint | None, Field(ge=0, exclude=True)]


class SaveCloudLabDefaults(CloudLabDefaults):
    """Every CloudLab default, and the revision they were reviewed at."""

    expected_revision: _ReviewedRevision = None


class SaveChameleonDefaults(ChameleonDefaults):
    """Every Chameleon default, and the revision they were reviewed at."""

    expected_revision: _ReviewedRevision = None


class AddServerRequest(ComputeRequest):
    """Acquire or attach a resource and deploy a configured Host profile."""

    request_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=120)
    provider_id: Literal["existing_ssh", "cloudlab", "chameleon"]
    mode: Literal["attach", "provision"]
    connection_id: str | None = Field(default=None, min_length=1, max_length=128)
    configuration: dict[str, Any] = Field(default_factory=dict)
    deployment_profile: str | None = Field(default=None, min_length=1, max_length=120)
    sandbox_storage_path: str | None = Field(default=None, max_length=4096)
    policy: RenewalPolicy = Field(default_factory=RenewalPolicy)

    @field_validator("sandbox_storage_path")
    @classmethod
    def validate_storage_path(cls, value: str | None) -> str | None:
        """An omitted value preserves the selected deployment profile's storage."""
        return None if value is None else validate_sandbox_storage_path(value)

    @model_validator(mode="after")
    def validate_account(self) -> Self:
        """A cloud server names its account; an existing SSH one names nothing."""
        if self.provider_id == "existing_ssh" and self.connection_id is not None:
            raise ValueError("existing SSH servers sign in with the SSH key in Settings")
        if self.provider_id != "existing_ssh" and self.connection_id is None:
            raise ValueError("choose the provider account")
        return self


class CheckServerRequest(ComputeRequest):
    """Check an existing SSH machine against server setup before it is added."""

    provider_id: Literal["existing_ssh"]
    configuration: dict[str, Any] = Field(default_factory=dict)
    deployment_profile: str | None = Field(default=None, min_length=1, max_length=120)
    sandbox_storage_path: str | None = Field(default=None, max_length=4096)

    @field_validator("sandbox_storage_path")
    @classmethod
    def validate_storage_path(cls, value: str | None) -> str | None:
        """An omitted value checks the selected deployment profile's storage."""
        return None if value is None else validate_sandbox_storage_path(value)


class ImportComputeRequest(ComputeRequest):
    """Observe an explicitly named existing cloud allocation without deploying."""

    request_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=120)
    provider_id: Literal["cloudlab", "chameleon"]
    connection_id: str = Field(min_length=1, max_length=128)
    configuration: dict[str, Any] = Field(default_factory=dict)


class UpdateComputePolicy(ComputeRequest):
    """Compare and replace the renewal policy and explicit management scope."""

    expected_revision: DbBigint = Field(ge=0)
    policy: RenewalPolicy
    management_mode: Literal["observe", "manage"] | None = None


class ExtendComputeRequest(ComputeRequest):
    """A fixed absolute deadline survives retries without adding more hours."""

    request_id: str = Field(min_length=1, max_length=128)
    target_expires_at: AwareUtcDatetime
    reason: str = Field(min_length=1, max_length=2000)


class RotateComputeRequest(ComputeRequest):
    """Move the Host to a replacement node now, before its lease forces it."""

    request_id: str = Field(min_length=1, max_length=128)
    expected_revision: DbBigint = Field(ge=0)


class RetireComputeRequest(ComputeRequest):
    """Request retirement against the allocation scope the admin reviewed."""

    request_id: str = Field(min_length=1, max_length=128)
    expected_revision: DbBigint = Field(ge=0)


class RemoveComputeRequest(ComputeRequest):
    """Remove a server's, account's or setup's records at the revision the admin reviewed."""

    expected_revision: DbBigint = Field(ge=0)


class ComputeOperationAction(ComputeRequest):
    """An explicit action whose current state is checked under the operation lock."""


class CancelComputeOperation(ComputeOperationAction):
    """Cancel an operation, naming the loss the administrator was shown when there is one."""

    acknowledged_reason: LastCopyReason | None = Field(
        default=None,
        description=(
            "The operation's cancel_acknowledgement. A cancel that may delete the last copy of a "
            "Host's files is refused without it."
        ),
    )


class ResolveComputeOperation(ComputeRequest):
    """Adopt an explicitly identified result after an acquisition response was lost."""

    external_id: str = Field(min_length=1, max_length=512)
