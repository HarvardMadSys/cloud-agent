"""An owner's own vendor sign-in, kept across their chats on one agent.

A deployment keeps an agent's sign-in for each owner wherever it offers the
agent on owners' own subscriptions, with no switch of its own, and only for
an agent whose vendor does not forbid a platform storing it
(``SubscriptionVendor.kept_login_file``). The login stays the CLI's own: the
CLI's own login command makes it, in a chat's sandbox, and the CLI keeps it
on its member's tmpfs. What keeping adds is that the one file holding it
travels between the owner's chats: only a sign-in the owner made while the
deployment kept that agent's sign-ins, and the CLI's refreshes of it.

Beside the login, in the member's login dir, the chat's *marker*
(:data:`KEPT_LOGIN_MARKER`) says where the login comes from:

- a kept file's SHA-256: the one the chat last took from the control plane
  or gave it, which the login descends from;
- :data:`KEPT_LOGIN_NEW`: the owner signed in, in the chat's Terminal, where
  the deployment kept the agent's sign-ins, and the chat has not given that
  sign-in yet;
- nothing: the chat's own login, made where nothing was kept, when the owner
  was told it never leaves the sandbox. It is never read for keeping, and
  never replaced.

A sign-in in the chat's Terminal sets the marker once the CLI's login
command succeeds: :data:`KEPT_LOGIN_NEW` where the deployment keeps the
agent's sign-ins, none where it does not.

- **Out, at once**, when the sign-in terminal's login succeeds: the control
  plane takes a new sign-in, and only a new one, from the chat with no lease,
  keeps it with no base, and then marks the chat with it, only while the chat
  still holds that sign-in. What this does not reach goes at a turn's end.
- **Out**, at the end of a turn. The host reads the file as the member, and
  sends it only whole: a JSON object, never one its CLI is rewriting as it
  is read. A new sign-in is sent with no base, so the latest sign-in wins; the
  chat is marked with its SHA-256 before it is sent, so that a refresh of it
  is never sent with no base too, even when the answer was lost. A login that
  descends from a kept file is sent once it differs from it (the CLI
  refreshed it), with that file as its base, and the control plane stores it
  encrypted, one per owner and agent, unless another chat changed the stored
  one since that base. Then the other chat's stands, and this chat takes it
  at its next start.
- **In**, before the CLI starts. The claim carries what is stored
  (:class:`KeptLogin`), and the host writes the file into the chat's login dir
  when the chat has no login, or one that descends from an older kept file
  (:func:`kept_login_action`).
- **Forgotten.** An owner who forgets the kept sign-in leaves a tombstone, and each chat
  whose login descends from a kept file drops it at its CLI's next start,
  refreshed or not. A new sign-in is still sent with no base, and kept.
- **Off.** While the deployment does not offer the agent's subscription, a claim
  says so: a chat drops a login that descends from a kept file, as if it
  were forgotten, and gives nothing.

A copy the control plane held before, and has since replaced or forgotten,
changes nothing when a chat gives it again (its marker was not written once
the control plane took it). The chat is told to mark it, and the rules above
then restore the kept one, or drop it, at the chat's next start.

Only the file is ever kept, never the rest of the CLI's state. The file is
never written anywhere but the member's tmpfs and the control plane's
encrypted row: a claim and an upload keep it out of every repr and log, and
the turn's redactor masks it in output.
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

#: The largest login file kept: every CLI's is a small JSON document.
KEPT_LOGIN_MAX_BYTES = 64 * 1024
#: That file in base64, as a claim and an upload carry it.
KEPT_LOGIN_MAX_CHARS = 4 * ((KEPT_LOGIN_MAX_BYTES + 2) // 3)
#: Beside the login, in the member's login dir: where the chat's login comes
#: from, as this module says. Not a secret.
KEPT_LOGIN_MARKER = ".kept-login"
#: The marker of a sign-in made in the chat's Terminal where the deployment
#: keeps the agent's sign-ins, not given to the control plane yet.
KEPT_LOGIN_NEW = "new"
#: A login's SHA-256, as the host, the claim and the control plane compare it.
DIGEST_PATTERN = r"^[0-9a-f]{64}$"
#: What a chat's marker may be set to: a kept file's SHA-256, or a new sign-in.
MARKER_PATTERN = rf"^(?:[0-9a-f]{{64}}|{KEPT_LOGIN_NEW})$"

#: What the control plane holds for an owner and an agent: a sign-in, nothing
#: yet, or a sign-in its owner forgot; ``off`` while the deployment does not
#: keep the agent's sign-ins.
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
    """Whether ``data`` is a whole login file: a JSON object, as every CLI keeps its login in.

    The host reads the file while its CLI may be rewriting it in place. A
    file cut short, kept, would be written into every chat of its owner and
    sign each of them out, so it is never sent: the next turn reads it again.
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
    """What the control plane holds of one owner's sign-in to one agent, as a claim carries it.

    Carried by a turn on the subscription of an agent whose sign-in a
    deployment may keep: ``off`` while this one does not keep it. ``content``
    is the login file in base64 and ``digest`` its SHA-256, both only when a
    sign-in is kept. The file is the owner's credential: masked in every
    durable output of the turn and written only into the member's tmpfs.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    runtime: str = Field(..., max_length=32)
    state: KeptLoginState
    content: Annotated[str, MASKED] = Field(
        default="", repr=False, max_length=KEPT_LOGIN_MAX_CHARS, exclude_if=lambda value: not value
    )
    digest: str = Field(
        default="", pattern=r"^([0-9a-f]{64})?$", exclude_if=lambda value: not value
    )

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
        """The file, as base64, as text and token by token, for the output redactor.

        As text, each substantial line is masked too; in a JSON file, which
        every CLI's is, each long string value is as well, so a command that
        prints one token of a file written on one line shows none of it.
        """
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


#: The shortest string value of a login file masked on its own: tokens,
#: refresh tokens and account ids are longer, words and flags shorter.
_TOKEN_MIN_CHARS = 24
#: The most values of one file masked on their own. A CLI's login holds a
#: handful; the file comes out of a sandbox, so no file may make the redactor
#: carry thousands.
_TOKEN_MAX_COUNT = 32


def _tokens(text: str) -> list[str]:
    """The long string values of a JSON login file, in document order, once each.

    Walked without recursion: the file comes out of a sandbox, and one nested
    deeper than the parser allows is simply not a login, never an error.
    """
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


def kept_login_action(
    kept: KeptLogin, current: str | None, marker: str | None
) -> KeptLoginAction | None:
    """What the host does to a chat's login before its CLI starts; ``None`` is nothing.

    ``current`` is the SHA-256 of the login file in the chat's login dir, or
    ``None`` when it has none; ``marker`` is the chat's marker: a kept file's
    SHA-256, :data:`KEPT_LOGIN_NEW`, or ``None``.

    - **Kept.** The kept file is written in (``restore``) when the chat has no
      login, or one that descends from an older kept file: one another chat's
      refresh or sign-in has since replaced. A chat that holds the kept file
      is only marked (``mark``). A login stays as it is when it is a refresh
      of the kept file not given yet, a new sign-in, or the chat's own.
    - **Forgotten**, or keeping **off**. A login that descends from a kept
      file, refreshed or not, is removed with its marker (``forget``). A new
      sign-in stays, and is kept at the end of a turn while keeping is on; so
      does the chat's own, which never is.
    - **Nothing kept** (never, or the stored copy no longer decrypts). A login
      that descends from a kept file is kept again, as a new sign-in
      (``renew``); a marker with no login left goes.
    """
    if kept.state == "kept":
        if current == kept.digest:
            return None if marker == kept.digest else "mark"
        if current is None:
            return "restore"
        if marker in (None, KEPT_LOGIN_NEW, kept.digest):
            return None
        return "restore"
    if marker is None or marker == KEPT_LOGIN_NEW:
        return None
    if kept.state in ("forgotten", "off") or current is None:
        return "forget"
    return "renew"


__all__ = [
    "DIGEST_PATTERN",
    "KEPT_LOGIN_MARKER",
    "KEPT_LOGIN_MAX_BYTES",
    "KEPT_LOGIN_MAX_CHARS",
    "KEPT_LOGIN_NEW",
    "MARKER_PATTERN",
    "KeptLogin",
    "KeptLoginAction",
    "KeptLoginState",
    "decode_login",
    "encode_login",
    "is_login_document",
    "keepable_vendor",
    "kept_login_action",
    "login_digest",
]
