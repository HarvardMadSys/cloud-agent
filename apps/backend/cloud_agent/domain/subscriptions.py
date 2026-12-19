"""Bring your own subscription, as a deployment offers it: one switch per agent.

Pure rules, no I/O. An agent whose CLI can sign in to its vendor
(``cloud_agent_shared.subscriptions``) may run on its owner's own subscription
there, once an administrator turns that on for the agent. Off by default: each
vendor's terms decide whether a hosted service may, and the administrator is
the one who has read them (see "Bring your own subscription" in
``docs/developer/operations.md``).

Where the vendor does not forbid it, each owner's sign-in is kept across
their chats (``cloud_agent_shared.kept_logins``), with no switch of its own.

No one lists the models: the owner's own CLI, signed in, lists those their
plan offers when its process starts, and the owner is offered that list
(``cloud_agent_shared.subscription_models``); until it has, the vendor's
defaults (``SubscriptionVendor.default_models``). Nothing verifies a model
against either: a model the vendor does not offer that owner fails on the
vendor's answer, in the turn.

A turn on a subscription runs at Auto, the level the CLI chooses, unless its
agent sets a level apart from the model id and its vendor documents levels
for that model (``SubscriptionVendor.model_efforts``): then also at any of
those its CLI can set.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent.setting_definition import Setting
from cloud_agent_shared.runtime_catalog import runtime_reasoning_efforts
from cloud_agent_shared.subscriptions import (
    SUBSCRIPTION_VENDORS,
    SubscriptionVendor,
    subscription_source_id,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

CATEGORY = "Bring your own subscription"


def _key(runtime: str) -> str:
    return runtime.replace("-", "_")


def enabled_key(runtime: str) -> str:
    """The setting that offers ``runtime`` on its owners' own subscriptions."""
    return f"subscription.{_key(runtime)}.enabled"


#: What each vendor's terms say about a hosted service, for its switch's
#: description. The operations guide quotes them.
_TERMS: dict[str, str] = {
    "claude-code": (
        "Anthropic allows an end user to sign in to the unmodified Claude Code with their own "
        "Claude plan where a platform hosts it, and forbids a platform collecting or relaying "
        "the login; hosting Claude Code requires its Commercial Terms."
    ),
    "codex": (
        "OpenAI asks remotely hosted apps to apply for Sign in with ChatGPT before offering it; "
        "ask whether your approval covers keeping owners' sign-ins as well. Each owner must "
        "also allow device code sign-in in their ChatGPT security settings."
    ),
    "grok": (
        "xAI publishes no rule for or against a platform hosting Grok Build on its users' own "
        "Grok sign-ins; check xAI's terms for your deployment. Chats on Grok Build cannot be "
        "forked."
    ),
    "muse": (
        "Meta's terms keep Muse Code's sign-in for Muse Code itself and forbid redistributing "
        "it; a platform hosting it for its users, and keeping their sign-ins, may need Meta's "
        "written permission. No image "
        "carries it: install it from Agent versions first, which downloads Meta's release to "
        "every server. Chats on Muse Code cannot be forked."
    ),
    "antigravity": (
        "Google's terms allow running the unmodified Antigravity through its supported "
        "interfaces, headless mode included, and forbid using its sign-in directly in other "
        "software or sharing it among users; Google has suspended the Antigravity access of "
        "accounts whose sign-in other tools used. No image carries it: install it from Agent "
        "versions first, which downloads Google's release to every server. Chats on "
        "Antigravity cannot be forked."
    ),
}


def _settings(vendor: SubscriptionVendor) -> tuple[Setting, ...]:
    # Where the vendor does not forbid a platform storing its sign-in, the
    # one file holding it is kept for the owner's other chats, with no switch
    # of its own; elsewhere the login is never stored.
    lasts = (
        "it lasts while the sandbox runs. The one file holding the login is also stored, "
        "encrypted with the server's credential key, as soon as the owner signs in, and "
        "the owner's other chats start signed in with it; owners see and forget it under "
        "Settings → Models"
        if vendor.kept_login_file
        else "it lasts while the sandbox runs and the owner signs in again after it stops; "
        "this service never reads, stores or forwards it"
    )
    return (
        Setting(
            enabled_key(vendor.runtime),
            f"{vendor.agent} on owners' own {vendor.account} plans",
            CATEGORY,
            False,
            kind="boolean",
            apply_mode="next_operation",
            description=(
                f"Lets an owner run {vendor.agent} on their own {vendor.account} subscription "
                f"instead of a model connection. The owner signs in to {vendor.agent} itself, "
                "in a terminal inside each chat's sandbox. The login is kept in that sandbox's "
                f"memory, never on its disk, so {lasts}. Owners choose among the models "
                f"{vendor.agent} itself lists for their plan once they have signed in. "
                f"{_TERMS.get(vendor.runtime, '')} Read the operations guide's "
                '"Bring your own subscription" section before turning this on. Turning it '
                "off stops new turns on it; a running turn finishes."
            ),
        ),
    )


SUBSCRIPTION_SETTINGS: tuple[Setting, ...] = tuple(
    setting for vendor in SUBSCRIPTION_VENDORS.values() for setting in _settings(vendor)
)


@dataclass(frozen=True)
class SubscriptionOffer:
    """One agent a deployment offers on its owners' own subscriptions."""

    runtime: str
    source_id: str
    agent: str
    account: str

    def models(self, listed: Mapping[str, tuple[str, ...]]) -> tuple[str, ...]:
        """The models an owner is offered: what their CLI ``listed``, else the vendor's defaults."""
        return listed.get(self.runtime) or SUBSCRIPTION_VENDORS[self.runtime].default_models


def configured_subscription(values: Mapping[str, object], runtime: str) -> SubscriptionOffer | None:
    """``runtime``'s offer, or ``None`` while it is off or has no vendor."""
    vendor = SUBSCRIPTION_VENDORS.get(runtime)
    if vendor is None or values.get(enabled_key(runtime)) is not True:
        return None
    return SubscriptionOffer(
        runtime=runtime,
        source_id=subscription_source_id(runtime),
        agent=vendor.agent,
        account=vendor.account,
    )


def subscription_efforts(runtime: str, model: str) -> tuple[str, ...]:
    """The levels a turn on ``runtime``'s subscription may run ``model`` at, weakest first.

    Those its vendor documents for the model that the agent's CLI can set, in
    the agent's own order. None, so Auto only, for a model the vendor names no
    level for, and for an agent that sets none.
    """
    vendor = SUBSCRIPTION_VENDORS.get(runtime)
    if vendor is None:
        return ()
    documented = set(vendor.efforts(model))
    return tuple(
        level for level in runtime_reasoning_efforts().get(runtime, ()) if level in documented
    )


__all__ = [
    "CATEGORY",
    "SUBSCRIPTION_SETTINGS",
    "SubscriptionOffer",
    "configured_subscription",
    "enabled_key",
    "subscription_efforts",
]
