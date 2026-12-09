"""An owner's own vendor sign-in, kept across their chats on one agent.

A deployment may keep an agent's sign-in for each owner (its
``subscription.<agent>.keep_sign_in`` setting, off by default), and only for
an agent whose vendor does not forbid a platform storing it
(``SubscriptionVendor.kept_login_file``). The login stays the CLI's own: the
CLI's own login command makes it, in a chat's sandbox, and the CLI keeps it
on its member's tmpfs. What keeping adds is that the one file holding it
travels between the owner's chats:

- **Out**, at the end of a turn. The host reads the file as the member and
  compares it with the chat's *marker*: the SHA-256 of the kept file the
  chat's login descends from, the one it last took from the control plane or
  gave it, kept beside the login (:data:`KEPT_LOGIN_MARKER`). A file that
  differs (the CLI refreshed it, or the owner signed in) is sent with the
  marker as its base, and the control plane stores it encrypted, one per
  owner and agent, unless another chat changed the stored one since that
  base. Then the other chat's stands, and this chat takes it at its next
  start. A sign-in in the chat's Terminal removes the marker once the CLI's
  login command succeeds: the new login descends from no kept one, and is
  sent with no base, so the latest sign-in wins.
- **In**, before the CLI starts. The claim carries what is stored
  (:class:`KeptLogin`), and the host writes the file into the chat's login dir
  unless the chat's login is the kept one, its own sign-in not sent yet, or a
  refresh of the kept one not sent yet (:func:`kept_login_action`).
- **Forgotten.** An owner who forgets the kept sign-in leaves a tombstone, and
  each chat whose login descends from a kept one drops it at its CLI's next
  start, refreshed or not. A chat signed in on its own since keeps its login,
  and sends it with no base at the end of its next turn: a sign-in made after
  the forget is kept again.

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
#: Beside the login, in the member's login dir: the SHA-256 of the file this
#: chat last took from the control plane or gave it. Not a secret.
KEPT_LOGIN_MARKER = ".kept-login"
#: A login's SHA-256, as the host, the claim and the control plane compare it.
DIGEST_PATTERN = r"^[0-9a-f]{64}$"

#: What the control plane holds for an owner and an agent: a sign-in, nothing
#: yet, or a sign-in its owner forgot.
KeptLoginState = Literal["kept", "none", "forgotten"]
#: What the host does to a chat's login before its CLI starts.
KeptLoginAction = Literal["restore", "mark", "forget", "unmark"]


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


def keepable_vendor(runtime: str) -> SubscriptionVendor | None:
    """``runtime``'s vendor, when a deployment may keep its sign-in; ``None`` otherwise."""
    vendor = SUBSCRIPTION_VENDORS.get(runtime)
    return vendor if vendor is not None and vendor.kept_login_file else None


class KeptLogin(BaseModel):
    """What the control plane holds of one owner's sign-in to one agent, as a claim carries it.

    Present only while the deployment keeps that agent's sign-in. ``content``
    is the login file in base64 and ``digest`` its SHA-256, both only when a
    sign-in is kept. The file is the owner's credential: masked in every
    durable output of the turn and written only into the member's tmpfs.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    runtime: str = Field(..., max_length=32)
    state: KeptLoginState
    content: Annotated[str, MASKED] = Field(
        "", repr=False, max_length=KEPT_LOGIN_MAX_CHARS, exclude_if=lambda value: not value
    )
    digest: str = Field("", pattern=r"^([0-9a-f]{64})?$", exclude_if=lambda value: not value)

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
    ``None`` when it has none; ``marker`` is the chat's marker, or ``None``.

    - **Kept.** The chat's login is left alone when it is the kept one
      (``mark`` records that), when it has no marker (the owner signed in
      here, and the sign-in replaces the kept one at the end of the turn),
      and when it is a refresh of the kept one this chat has not sent yet
      (it changed since a marker that names the kept one). Otherwise the kept
      one is written in (``restore``): the chat has no login, or its login is
      older than the kept one, or a refresh of a version another chat's
      refresh or sign-in has since replaced.
    - **Forgotten.** A login that descends from a kept one, refreshed or not,
      is removed with its marker (``forget``). One without a marker is the
      owner's own sign-in here, made since, and stays.
    - **Nothing kept** (never, or no longer: an administrator stopped keeping
      it, or the stored copy no longer decrypts). Only the marker goes
      (``unmark``), so the chat's login is sent with no base at the end of
      its next turn and kept again.
    """
    if kept.state == "kept":
        if current == kept.digest:
            return None if marker == kept.digest else "mark"
        if current is None:
            return "restore"
        if marker is None or marker == kept.digest:
            return None
        return "restore"
    if marker is None:
        return None
    return "forget" if kept.state == "forgotten" else "unmark"


__all__ = [
    "DIGEST_PATTERN",
    "KEPT_LOGIN_MARKER",
    "KEPT_LOGIN_MAX_BYTES",
    "KEPT_LOGIN_MAX_CHARS",
    "KeptLogin",
    "KeptLoginAction",
    "KeptLoginState",
    "decode_login",
    "encode_login",
    "keepable_vendor",
    "kept_login_action",
    "login_digest",
]
