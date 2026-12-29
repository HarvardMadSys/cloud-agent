"""Why GitHub keeps an organization's repositories from a credential that is otherwise good.

An organization can ask for its single sign-on, or serve only the addresses on its IP allow list,
and an App's installation can be suspended. Each lasts until somebody changes it on GitHub, so none
is an outage. None says that the user has no access either: the user has to be told what to do.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from cloud_agent.settings import application_name

if TYPE_CHECKING:
    import httpx

WithheldReason = Literal["single_sign_on", "ip_allow_list", "app_suspended"]

_LOGIN = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})"
#: The only address a user is sent to for a sign-on. What GitHub adds to it is left out: it is
#: good for one hour, and a refusal is read later than that.
_SIGN_ON = re.compile(rf"https://github\.com/orgs/({_LOGIN})/sso(?:\?\S*)?")
_ALLOW_LIST_OF = re.compile(rf"the `({_LOGIN})` organization has an IP allow list")


@dataclass(frozen=True)
class Withheld:
    """Why GitHub withholds something, and the organization it names, if it names one."""

    reason: WithheldReason
    organization: str | None = None


def said_by_github(response: httpx.Response) -> str | None:
    """The message of an error in GitHub's own form; ``None`` for an answer in any other."""
    try:
        body = response.json()
    except ValueError:
        return None
    message = body.get("message") if isinstance(body, dict) else None
    return message if isinstance(message, str) and message else None


def withheld_by(response: httpx.Response) -> Withheld | None:
    """What GitHub withholds in a refusal, or ``None`` for any other answer."""
    if response.status_code not in (403, 404):
        return None
    demand, _, detail = response.headers.get("x-github-sso", "").partition(";")
    message = said_by_github(response) or ""
    lowered = message.lower()
    if demand.strip().lower() == "required" or "saml enforcement" in lowered:
        address = _SIGN_ON.fullmatch(detail.strip().removeprefix("url="))
        return Withheld("single_sign_on", address and address[1])
    if "ip allow list" in lowered:
        named = _ALLOW_LIST_OF.search(message)
        return Withheld("ip_allow_list", named and named[1])
    if "installation" in lowered and "suspended" in lowered:
        return Withheld("app_suspended")
    return None


def lacks_permission(response: httpx.Response) -> bool:
    """Whether GitHub refuses the App for a permission that its installation has not approved."""
    message = (said_by_github(response) or "").lower()
    if response.status_code == 403:
        return "resource not accessible by integration" in message
    return response.status_code == 422 and "permissions requested are not granted" in message


def organizations_left_out(response: httpx.Response) -> frozenset[int] | None:
    """The ids of the organizations a list lacks until their single sign-on, ``None`` for a whole one.

    Empty for a list that GitHub calls partial without saying whose.
    """
    demand, _, detail = response.headers.get("x-github-sso", "").partition(";")
    if demand.strip().lower() != "partial-results":
        return None
    return frozenset(int(number) for number in re.findall(r"\b[0-9]{1,18}\b", detail))


def sign_on_address(organization: str) -> str | None:
    """Where a member starts a session of ``organization``'s single sign-on on github.com."""
    if not re.fullmatch(_LOGIN, organization):
        return None
    return f"https://github.com/orgs/{organization}/sso"


def withheld_message(repo: str, withheld: Withheld, *, on_github_com: bool = True) -> str:
    """What the owner of a chat on ``repo`` is told, and what they or their organization can do."""
    organization = withheld.organization or repo.partition("/")[0]
    if withheld.reason == "app_suspended":
        return (
            f"The GitHub App is suspended for {organization!r}, so {repo!r} cannot be used. "
            f"Whoever manages {organization!r} on GitHub can end the suspension in its settings, "
            "under GitHub Apps."
        )
    if withheld.reason == "ip_allow_list":
        return (
            f"{organization!r} opens {repo!r} only to the addresses on its IP allow list, and "
            f"{application_name()} does not reach GitHub from one of them. An owner of "
            f"{organization!r} has to allow its address on GitHub."
        )
    address = sign_on_address(organization) if on_github_com else None
    where = f"at {address}" if address else "on GitHub"
    return (
        f"{organization!r} opens {repo!r} only after its single sign-on. Sign in {where} and then "
        "connect GitHub again in Settings, under Integrations."
    )
