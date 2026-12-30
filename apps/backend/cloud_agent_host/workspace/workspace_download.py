"""Build user workspace downloads without Git metadata and the platform's tool folder."""

from __future__ import annotations

import gzip
import tarfile
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, BinaryIO, Final

from cloud_agent_host.container.environment_process import TOOLS_ROOT

if TYPE_CHECKING:
    from collections.abc import Iterator

# The owner waits, and holds a command slot, until the whole archive is compressed: on a 450 MB
# workspace, 8.4 s at level 1 against 18.6 s at 6, for 9% more bytes.
WORKSPACE_DOWNLOAD_COMPRESSION_LEVEL: Final = 1

_CHANGED_PAX_HEADERS: Final = frozenset({"linkpath", "size"})

#: The tool folder as Docker names it in the archive, which has no leading slash.
_TOOLS: Final = PurePosixPath(TOOLS_ROOT).relative_to("/")


def write_workspace_download(source: BinaryIO, destination: BinaryIO) -> None:
    """Filter a completed Docker tar into a gzipped tar without what is not the user's.

    That is every ``.git`` and the platform's own tool folder. ``source`` is seekable: a file with
    another name in one of them, such as a package linked from a cache, has its content there.
    """
    start = source.tell()
    left_out: dict[str, tarfile.TarInfo] | None = None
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
            if _is_left_out(entry.name):
                continue
            content = entry
            if _links_to_left_out(entry):
                if left_out is None:
                    left_out = _linked_left_out_entries(source, start)
                content = left_out[entry.linkname]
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


def _is_left_out(name: str) -> bool:
    path = PurePosixPath(name)
    return ".git" in path.parts or path.is_relative_to(_TOOLS)


def _links_to_left_out(entry: tarfile.TarInfo) -> bool:
    """Whether a file's other name, where Docker put its content, is left out."""
    return entry.islnk() and not _is_left_out(entry.name) and _is_left_out(entry.linkname)


def _linked_left_out_entries(source: BinaryIO, start: int) -> dict[str, tarfile.TarInfo]:
    """The entries left out that names in the download link to. Reads the headers twice."""
    source.seek(start)
    with tarfile.open(fileobj=source, mode="r:") as original:
        wanted = {entry.linkname for entry in _entries(original) if _links_to_left_out(entry)}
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
    """Make a link to an entry left out the file itself, or a link to the first such name of it."""
    # The long forms that the original header had of what changes here.
    entry.pax_headers = {
        name: value for name, value in entry.pax_headers.items() if name not in _CHANGED_PAX_HEADERS
    }
    first = written.setdefault(entry.linkname, entry.name)
    if first != entry.name:
        entry.linkname = first
        return
    entry.type, entry.linkname, entry.size = content.type, content.linkname, content.size
