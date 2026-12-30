"""Remove the archives of new workspaces that an earlier release packed and did not upload.

COMPAT(remove-after=2027-01-31): no host updates from a release that packed them.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import shutil
import stat
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

#: The directory under ``AGENT_SANDBOX_ARCHIVE_STATE_DIR``, with one child for each deployment.
INITIAL_UPLOAD_DIRNAME: Final = "initial-uploads"


def remove_old_initial_uploads(state_dir: Path, *, namespace: str) -> None:
    """Remove this deployment's own directory of packed archives; a failure is only logged.

    No symbolic link is followed. The parent goes too once no other deployment has a child in it:
    a file left there keeps a server from being released.
    """
    own = hashlib.sha256(namespace.encode("utf-8")).hexdigest()
    try:
        parent = os.open(
            state_dir / INITIAL_UPLOAD_DIRNAME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        )
    except FileNotFoundError:
        return
    except OSError as exc:
        _log_failure(exc)
        return
    try:
        found = os.stat(own, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISDIR(found.st_mode):
            raise NotADirectoryError("the directory of packed initial archives is something else")
        shutil.rmtree(own, dir_fd=parent)
        logger.info(
            "packed initial sandbox archives of an earlier release removed",
            extra={"event": "sandbox_initial_archives_removed"},
        )
    except FileNotFoundError:
        pass
    except OSError as exc:
        _log_failure(exc)
        return
    finally:
        os.close(parent)
    with contextlib.suppress(OSError):
        (state_dir / INITIAL_UPLOAD_DIRNAME).rmdir()


def _log_failure(exc: OSError) -> None:
    logger.warning(
        "packed initial sandbox archives of an earlier release could not be removed",
        extra={
            "event": "sandbox_initial_archives_not_removed",
            "error_type": type(exc).__name__,
        },
    )
