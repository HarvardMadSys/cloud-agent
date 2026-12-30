"""Bounded derived-insight reuse after reading the current eligible request set."""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from threading import Lock
from typing import TYPE_CHECKING

from cloud_agent.insights.work_insights import WorkInsights, build_insights

if TYPE_CHECKING:
    from cloud_agent.schemas.user_profile import CompanionSpecies

_cache: OrderedDict[tuple[str, str | None, bytes], WorkInsights] = OrderedDict()
_lock = Lock()


def current_insights(
    user_id: str, messages: list[str], companion: CompanionSpecies | None = None
) -> WorkInsights:
    """Reuse the derivation for this companion and exactly these ordered messages; no raw message is cached."""
    digest = hashlib.sha256(json.dumps(messages, ensure_ascii=False).encode()).digest()
    key = (user_id, companion, digest)
    with _lock:
        cached = _cache.get(key)
        if cached is not None:
            _cache.move_to_end(key)
            return cached
    result = build_insights(user_id, messages, companion)
    with _lock:
        _cache[key] = result
        _cache.move_to_end(key)
        while len(_cache) > 128:
            _cache.popitem(last=False)
    return result
