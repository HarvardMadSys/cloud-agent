"""An HTTP client that one thread may close while another still uses it."""

from __future__ import annotations

import threading
from typing import Any

import httpx


class SharedClient(httpx.Client):
    """Closes its connections once no request is under way.

    A thread that is asked to stop is waited for only so long, and its client is closed after
    that. Its request keeps its connection until it ends, and closes the client then; no
    further one is sent. An answer read as a stream counts only until its headers arrive.
    """

    def __init__(self, **kwargs: Any) -> None:
        """Take what ``httpx.Client`` takes."""
        super().__init__(**kwargs)
        self._requests_lock = threading.Lock()
        self._requests = 0
        self._closing = False

    def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        """Send ``request``, or raise ``RuntimeError`` as ``httpx`` does once closed."""
        with self._requests_lock:
            if self._closing:
                raise RuntimeError("Cannot send a request, as the client has been closed.")
            self._requests += 1
        try:
            return super().send(request, **kwargs)
        finally:
            with self._requests_lock:
                self._requests -= 1
                last = self._closing and not self._requests
            if last:
                super().close()

    def close(self) -> None:
        """Close the connections now, or as the last request under way ends."""
        with self._requests_lock:
            self._closing = True
            if self._requests:
                return
        super().close()
