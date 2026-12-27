"""An owner's own vendor sign-in, kept across their chats on one agent.

Kept only for an agent whose vendor allows a platform to store it
(``SubscriptionVendor.kept_login_file``), and only that one file: it is written
nowhere but the member's tmpfs and the control plane's encrypted row, and is
masked in output.

Beside the login, the chat's *marker* (:data:`KEPT_LOGIN_MARKER`) says where it
comes from: a kept file's SHA-256 it descends from, :data:`KEPT_LOGIN_NEW` for a
new sign-in not sent yet, ``new`` and a SHA-256 for one that was sent as that file
and is not known to be stored, or nothing for the chat's own login, made where
nothing was kept, which is never read or replaced. The file time of a ``new``
marker is when its owner signed in.

- **Out**, when a Terminal sign-in succeeds and at the end of each turn. A new
  sign-in goes with its time, and the owner's latest sign-in or Forget wins. The
  chat is marked before it is sent. While its answer is unknown it is given again
  with the SHA-256 it was first sent as, so a copy that did arrive is recognised,
  and one that did not still counts as new. A refresh goes with the file it
  descends from as its base, and loses to another chat's change since then.
- **In**, before the CLI starts (:func:`kept_login_action`). A claim can be older than the
  chat's login, so it says which copies came before its own (``KeptLogin.previous``) and when
  the owner last signed in or forgot, and only an older login is ever replaced or dropped.
- **Forgotten** by the owner, or keeping **off**: each chat drops a login that
  descends from a kept file at its CLI's next start.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent_shared.secret_redaction import MASKED
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS, SubscriptionVendor

#: The largest login file kept.
KEPT_LOGIN_MAX_BYTES = 64 * 1024
KEPT_LOGIN_MAX_CHARS = 4 * ((KEPT_LOGIN_MAX_BYTES + 2) // 3)
#: Beside the login, in the member's login dir. Not a secret.
KEPT_LOGIN_MARKER = ".kept-login"
#: The marker of a new sign-in not given to the control plane yet. With a SHA-256 after it, of one
#: that was given as that file and is not known to be stored.
KEPT_LOGIN_NEW = "new"
DIGEST_PATTERN = r"^[0-9a-f]{64}$"
#: How many of the copies it held before the control plane remembers. A chat gives one again at
#: the end of its next turn, far fewer changes later than this.
REMEMBERED_COPIES = 32
#: How long the sandbox of a sign-in made before a task may live. The longest vendor code, Codex's,
#: is valid for 15 minutes from when the CLI prints it, some seconds after the sandbox starts.
SIGN_IN_SANDBOX_MAX_S = 16 * 60.0

#: What the control plane holds for an owner and an agent; ``off`` while it keeps none.
KeptLoginState = Literal["kept", "none", "forgotten", "off"]
#: What the host does to a chat's login before its CLI starts.
KeptLoginAction = Literal["restore", "mark", "forget", "renew"]


def login_digest(data: bytes) -> str:
    """A login file's SHA-256, as hex."""
    return hashlib.sha256(data).hexdigest()


def decode_login(content: str) -> bytes:
    """A kept login's bytes from its base64; :class:`ValueError` for anything else."""
    try:
        data = base64.b64decode(content, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("a kept sign-in is sent in base64") from exc
    if not data or len(data) > KEPT_LOGIN_MAX_BYTES:
        raise ValueError(f"a kept sign-in is one file of at most {KEPT_LOGIN_MAX_BYTES} bytes")
    return data


def encode_login(data: bytes) -> str:
    """A login file as a claim and an upload carry it."""
    return base64.b64encode(data).decode("ascii")


def is_login_document(data: bytes) -> bool:
    """Whether ``data`` is a whole JSON object.

    The CLI may be rewriting it, and a file cut short would sign every chat of its owner out.
    """
    try:
        document = json.loads(data)
    except (ValueError, RecursionError):
        return False
    return isinstance(document, dict) and bool(document)


def keepable_vendor(runtime: str) -> SubscriptionVendor | None:
    """``runtime``'s vendor, when a deployment may keep its sign-in; ``None`` otherwise."""
    vendor = SUBSCRIPTION_VENDORS.get(runtime)
    return vendor if vendor is not None and vendor.kept_login_file else None


class KeptLogin(BaseModel):
    """What the control plane holds of one owner's sign-in to one agent, as a claim carries it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    runtime: str = Field(..., max_length=32)
    state: KeptLoginState
    content: Annotated[str, MASKED] = Field(
        default="", repr=False, max_length=KEPT_LOGIN_MAX_CHARS, exclude_if=lambda value: not value
    )
    digest: str = Field(
        default="", pattern=r"^([0-9a-f]{64})?$", exclude_if=lambda value: not value
    )
    #: The SHA-256s of the copies held before this one, or before it was forgotten.
    previous: tuple[Annotated[str, Field(pattern=DIGEST_PATTERN)], ...] = Field(
        default=(), max_length=REMEMBERED_COPIES, exclude_if=lambda value: not value
    )
    #: When the owner last signed in or forgot, in whole seconds since 1970.
    signed_in_at: int = Field(default=0, ge=0, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def _consistent(self) -> KeptLogin:
        if keepable_vendor(self.runtime) is None:
            raise ValueError("this agent's sign-in is never kept")
        if self.state != "kept":
            if self.content or self.digest:
                raise ValueError("only a kept sign-in carries its file")
            return self
        if login_digest(decode_login(self.content)) != self.digest:
            raise ValueError("a kept sign-in's digest is its file's")
        return self

    @property
    def data(self) -> bytes:
        """The login file's bytes; empty when nothing is kept."""
        return decode_login(self.content) if self.content else b""

    @property
    def keeping(self) -> bool:
        """Whether the deployment keeps the sign-in: a turn's end gives a new or changed one."""
        return self.state != "off"

    def secrets(self) -> dict[str, str]:
        """The file, as base64, as text and token by token, for the output redactor."""
        if not self.content:
            return {}
        values = {f"kept-login:{self.runtime}": self.content}
        try:
            text = self.data.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        if text.strip():
            values[f"kept-login-file:{self.runtime}"] = text
        for index, token in enumerate(_tokens(text)):
            values[f"kept-login-token:{self.runtime}:{index}"] = token
        return values


#: The shortest string value of a login file masked on its own.
_TOKEN_MIN_CHARS = 24
#: The file comes out of a sandbox, so the values masked on their own are bounded.
_TOKEN_MAX_COUNT = 32


def _tokens(text: str) -> list[str]:
    """The long string values of a JSON login file, once each, walked without recursion."""
    if not text.strip():
        return []
    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        return []
    found: list[str] = []
    seen: set[str] = set()
    pending: list[object] = [document]
    while pending and len(found) < _TOKEN_MAX_COUNT:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(reversed(list(item.values())))
        elif isinstance(item, list):
            pending.extend(reversed(item))
        elif isinstance(item, str) and len(item) >= _TOKEN_MIN_CHARS and item not in seen:
            seen.add(item)
            found.append(item)
    return found


def is_new_sign_in(marker: str | None) -> bool:
    """Whether a chat's marker is of a sign-in the control plane is not known to have stored."""
    return marker is not None and marker.startswith(KEPT_LOGIN_NEW)


def given_as(marker: str | None) -> str | None:
    """The SHA-256 a new sign-in was sent as, when its marker says that it was sent."""
    if marker is None or not is_new_sign_in(marker):
        return None
    return marker.removeprefix(KEPT_LOGIN_NEW) or None


def kept_login_action(
    kept: KeptLogin, current: str | None, marker: str | None, marked_at: int = 0
) -> KeptLoginAction | None:
    """What the host does to a chat's login before its CLI starts; ``None`` is nothing.

    ``current`` is the SHA-256 of the chat's login file, ``marker`` its marker and
    ``marked_at`` the marker's time, in whole seconds. The chat's own login and an
    ungiven refresh of the kept file always stay. So does a new sign-in, unless its
    owner signed in elsewhere or forgot after it, and a login that descends from a
    file the control plane had not stored when it read ``kept``: the chat's is the
    newer. When nothing is kept, a login that descends from a kept file is kept
    again, as a new sign-in.
    """
    if kept.state == "kept":
        if current == kept.digest:
            return None if marker == kept.digest else "mark"
        if current is None:
            return "restore"
    sent_as = given_as(marker)
    if sent_as is not None and (sent_as == kept.digest or sent_as in kept.previous):
        marker = sent_as  # It was stored after all.
    if marker is None:
        return None
    if is_new_sign_in(marker):
        if kept.state == "off":
            return "forget" if sent_as is not None else None  # It may have been stored.
        if kept.state == "none" or marked_at >= kept.signed_in_at:
            return None
        return "restore" if kept.state == "kept" else "forget"
    if kept.state == "kept":
        return "restore" if marker in kept.previous else None
    if kept.state == "forgotten" and current is not None and marker not in kept.previous:
        # Signed in since. A full list has dropped its oldest copies: such a login goes.
        return "forget" if len(kept.previous) == REMEMBERED_COPIES else None
    if kept.state in ("forgotten", "off") or current is None:
        return "forget"
    return "renew"
