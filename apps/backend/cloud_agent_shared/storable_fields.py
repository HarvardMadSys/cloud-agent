"""Model fields Postgres can store: integers no wider than their column, names without NUL.

Postgres refuses anything else, which without a bound is an unhandled error from
whichever query meets the value first.

A required query parameter is ``Annotated[DbBigint, Query(ge=1)]``: FastAPI drops these
limits from ``revision: DbBigint = Query(ge=1)``.
"""

from __future__ import annotations

from typing import Annotated, Final

from pydantic import Field

INTEGER_MAX: Final = 2**31 - 1
BIGINT_MIN: Final = -(2**63)
BIGINT_MAX: Final = 2**63 - 1
NO_NUL_PATTERN: Final = "^[^\\x00]*$"

#: For an ``integer`` column. A field adds its own lower bound.
DbInteger = Annotated[int, Field(le=INTEGER_MAX)]
#: For a ``bigint`` column, and for a number kept inside JSON.
DbBigint = Annotated[int, Field(le=BIGINT_MAX)]
#: The id of a stored row, as a request names it.
RowId = Annotated[int, Field(gt=0, le=BIGINT_MAX, strict=True)]
#: Text that names something, so it is refused rather than repaired
#: (``cloud_agent_shared.storable_text``). Pydantic refuses a surrogate itself.
StorableName = Annotated[str, Field(pattern=NO_NUL_PATTERN)]
