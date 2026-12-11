"""Planning an owner's read for the owner it reads.

asyncpg prepares each statement once per pooled connection, and after five
runs Postgres may switch a prepared statement to a generic plan: one plan made
without the parameters' values, and so for an owner of average size. Owners
differ by orders of magnitude. For a read whose cost follows its owner's size,
that plan can read a heavy owner's whole history to answer for a few rows. The
reads measured to do so run :data:`CUSTOM_PLANS_SQL` first: every run is
planned for the values it was given, at the price of planning it.
"""

from __future__ import annotations

#: ``LOCAL``, in a transaction of the read's own, so nothing is left on the
#: pooled connection (``bootstrap/lifespan._release_as_is``).
CUSTOM_PLANS_SQL = "SET LOCAL plan_cache_mode = force_custom_plan"
