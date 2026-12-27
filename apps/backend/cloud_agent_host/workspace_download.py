"""Build user workspace downloads without the workspace's Git metadata."""

from __future__ import annotations

import gzip
import tarfile
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, BinaryIO, Final

if TYPE_CHECKING:
    from collections.abc import Iterator

# The owner waits, and holds a command slot, until the whole archive is compressed: on a 450 MB
# workspace, 8.4 s at level 1 against 18.6 s at 6, for 9% more bytes.
WORKSPACE_DOWNLOAD_COMPRESSION_LEVEL: Final = 1

_CHANGED_PAX_HEADERS: Final = frozenset({"linkpath", "size"})


def write_workspace_download(source: BinaryIO, destination: BinaryIO) -> None:
    """Filter a completed Docker tar into a gzipped tar without its ``.git`` entries.

    ``source`` is seekable: a file with another name in ``.git`` has its content there.
    """
    start = source.tell()
    in_git: dict[str, tarfile.TarInfo] | None = None
    written: dict[str, str] = {}
    with (
        gzip.GzipFile(
            fileobj=destination,
            mode="wb",
            compresslevel=WORKSPACE_DOWNLOAD_COMPRESSION_LEVEL,
            mtime=0,
        ) as packed,
        tarfile.open(fileobj=source, mode="r:") as original,
        tarfile.open(fileobj=packed, mode="w|") as archive,
    ):
        for entry in _entries(original):
            archive.members.clear()  # type: ignore[attr-defined]
            if _is_git_data(entry.name):
                continue
            content = entry
            if _links_into_git(entry):
                if in_git is None:
                    in_git = _linked_git_entries(source, start)
                content = in_git[entry.linkname]
                _stand_alone(entry, content, written)
            if entry.isfile():
                data = original.extractfile(content)
                assert data is not None
                with data:
                    archive.addfile(entry, data)
            else:
                archive.addfile(entry)


def _entries(archive: tarfile.TarFile) -> Iterator[tarfile.TarInfo]:
    """Every entry in its order.

    ``tarfile`` keeps every entry it reads or writes, and a workspace can hold any number of them.
    Nothing here looks an earlier one up.
    """
    while (entry := archive.next()) is not None:
        archive.members.clear()  # type: ignore[attr-defined]
        yield entry


def _is_git_data(name: str) -> bool:
    return ".git" in PurePosixPath(name).parts


def _links_into_git(entry: tarfile.TarInfo) -> bool:
    """Whether a file's other name, where Docker put its content, is in ``.git``."""
    return entry.islnk() and not _is_git_data(entry.name) and _is_git_data(entry.linkname)


def _linked_git_entries(source: BinaryIO, start: int) -> dict[str, tarfile.TarInfo]:
    """The entries in ``.git`` that names outside it link to. Reads the headers twice."""
    source.seek(start)
    with tarfile.open(fileobj=source, mode="r:") as original:
        wanted = {entry.linkname for entry in _entries(original) if _links_into_git(entry)}
    source.seek(start)
    with tarfile.open(fileobj=source, mode="r:") as original:
        found = {
            entry.name: entry
            for entry in _entries(original)
            if entry.name in wanted and not entry.islnk()
        }
    if len(found) != len(wanted):
        raise tarfile.ReadError("the archive lacks the content of a link")
    return found


def _stand_alone(entry: tarfile.TarInfo, content: tarfile.TarInfo, written: dict[str, str]) -> None:
    """Make a link into ``.git`` the file itself, or a link to the first such name of it."""
    # The long forms that the original header had of what changes here.
    entry.pax_headers = {
        name: value for name, value in entry.pax_headers.items() if name not in _CHANGED_PAX_HEADERS
    }
    first = written.setdefault(entry.linkname, entry.name)
    if first != entry.name:
        entry.linkname = first
        return
    entry.type, entry.linkname, entry.size = content.type, content.linkname, content.size
