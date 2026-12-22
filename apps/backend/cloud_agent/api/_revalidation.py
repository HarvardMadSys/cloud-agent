"""Let the browser keep a large answer and ask whether it still holds.

For a read whose body is large and rarely changes. What it saves is the transfer. The read
itself still runs, so a 304 goes only to a caller who would have been sent the body.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from fastapi.responses import Response

if TYPE_CHECKING:
    from fastapi import Request


def revalidated_json(request: Request, content: bytes) -> Response:
    """``content`` as a JSON answer, or a 304 when the browser already holds the same bytes.

    ``no-cache`` has the browser ask before each use. A page opened with Back does not, unless its
    own reads ask for that, as the web app's do; ``Vary`` still keeps it from using an answer that
    another account's cookie was sent. The tag is a digest of the body alone, so a browser that
    kept another account's answer is sent this account's in full, unless both are the same bytes.
    It is weak because the edge compresses the body, which makes nginx weaken a strong one.
    """
    tag = f'"{hashlib.sha256(content).hexdigest()[:32]}"'
    headers = {
        "Cache-Control": "private, no-cache",
        "ETag": f"W/{tag}",
        "Vary": "Cookie, Authorization",
    }
    # The header may list several tags, weak or strong; a digest in its quotes matches only itself.
    if tag in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=headers)
    return Response(content, media_type="application/json", headers=headers)
