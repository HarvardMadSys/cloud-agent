"""The web app knows the session cookie's names.

The server rendering a page reads whether its request carried a session cookie
(``apps/frontend/src/lib/auth/sessionCookie.ts``), and with none shows the
home page without waiting for the browser's read of the session (#1678). It
names the cookie itself, so a name changed here alone would make every
signed-in browser look as if it held no session. This reads the frontend file
as text and compares its names with the control plane's.
"""

from __future__ import annotations

import re
from pathlib import Path

from cloud_agent.accounts.config import LOCAL_SESSION_COOKIE, LOCAL_SESSION_COOKIE_INSECURE

REPO_ROOT = Path(__file__).resolve().parents[2]
SESSION_COOKIE_TS = REPO_ROOT / "apps/frontend/src/lib/auth/sessionCookie.ts"


def test_the_web_app_names_both_session_cookies() -> None:
    source = SESSION_COOKIE_TS.read_text()
    block = re.search(r"SESSION_COOKIE_NAMES = \[(.*?)\] as const", source, re.DOTALL)
    assert block is not None
    names = set(re.findall(r"'([^']+)'", block.group(1)))
    assert names == {LOCAL_SESSION_COOKIE, LOCAL_SESSION_COOKIE_INSECURE}
