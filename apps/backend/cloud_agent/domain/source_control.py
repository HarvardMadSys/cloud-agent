"""What a repository and a branch may be named, where credentials may go, and a provider's state."""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlparse

# `owner/name`; no leading `-`, which git's argv would read as an option.
REPO_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,38}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"

#: A provider the deployment does not use, one this process could not load, or one that is ready.
LoadStatus = Literal["unconfigured", "unavailable", "ready"]

_REF_FORBIDDEN_CHARS = frozenset(" ~^:?*[\\")


def is_ref_name(ref: str) -> bool:
    """Whether git would accept ``ref`` as the name of a branch or tag.

    The rules of ``git check-ref-format --allow-onelevel``, plus no leading ``-``. They also keep a
    user's ref a ref inside a GitHub API path: no ``..`` segment, no ``?``, no control character.
    """
    if not ref or ref == "@" or ref.startswith(("-", "/")) or ref.endswith(("/", ".")):
        return False
    if ".." in ref or "//" in ref or "@{" in ref:
        return False
    if any(char in _REF_FORBIDDEN_CHARS or ord(char) < 0x20 or ord(char) == 0x7F for char in ref):
        return False
    return not any(part.startswith(".") or part.endswith(".lock") for part in ref.split("/"))


def github_install_url_is_usable(base_url: str) -> bool:
    """Whether ``github_authorization_url`` sends people to this URL; the settings editor's rule too."""
    parsed = urlparse(base_url)
    try:
        invalid_port = parsed.port not in {None, 443}
    except ValueError:
        invalid_port = True
    return not (
        parsed.scheme != "https"
        or parsed.hostname not in {"github.com", "www.github.com"}
        or parsed.username
        or parsed.password
        or parsed.fragment
        or invalid_port
    )


def github_api_url_is_usable(api_base: str) -> bool:
    """Whether the GitHub App may send its credentials to this API base URL.

    HTTPS to a named host, with no user name or password and nothing a
    request's path would be appended to. The settings editor's rule too.
    """
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in api_base) or any(
        char in api_base for char in "@?#\\"
    ):
        return False
    parsed = urlparse(api_base)
    try:
        _ = parsed.port
    except ValueError:
        return False
    return parsed.scheme == "https" and bool(parsed.hostname)


def gitlab_redirect_uri_is_usable(redirect_uri: str) -> bool:
    """Whether GitLab may send an authorization code here; the settings editor's rule too."""
    parsed = urlparse(redirect_uri)
    local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
    return not (
        not parsed.hostname
        or (parsed.scheme != "https" and not local_http)
        or parsed.username
        or parsed.password
        or parsed.fragment
    )
