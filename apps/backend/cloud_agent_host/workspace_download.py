"""Build user workspace downloads without the workspace's Git metadata."""

from __future__ import annotations

import gzip
import tarfile
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, BinaryIO, Final

if TYPE_CHECKING:
    from collections.abc import Mapping

# The owner waits, and holds a command slot, until the whole archive is compressed: on a 450 MB
# workspace, 8.4 s at level 1 against 18.6 s at 6, for 9% more bytes.
WORKSPACE_DOWNLOAD_COMPRESSION_LEVEL: Final = 1


def write_workspace_download(source: BinaryIO, destination: BinaryIO) -> None:
    """Filter a completed Docker tar into a gzipped tar without its ``.git`` entries.

    ``source`` is seekable: a file with another name in ``.git`` is read again at the end.
    """
    start = source.tell()
    git_links: dict[str, list[tarfile.TarInfo]] = {}
    with (
        gzip.GzipFile(
            fileobj=destination,
            mode="wb",
            compresslevel=WORKSPACE_DOWNLOAD_COMPRESSION_LEVEL,
            mtime=0,
        ) as packed,
        tarfile.open(fileobj=source, mode="r|") as original,
        tarfile.open(fileobj=packed, mode="w|") as archive,
    ):
        while (entry := original.next()) is not None:
            # ``tarfile`` keeps every entry it reads or writes, and a workspace can hold any
            # number of them. Nothing here looks an earlier one up.
            original.members.clear()  # type: ignore[attr-defined]
            archive.members.clear()  # type: ignore[attr-defined]
            if _is_git_data(entry.name):
                continue
            # Docker names a file's content once, here at the name that is left out.
            if entry.islnk() and _is_git_data(entry.linkname):
                git_links.setdefault(entry.linkname, []).append(entry)
                continue
            if entry.isfile():
                content = original.extractfile(entry)
                assert content is not None
                with content:
                    archive.addfile(entry, content)
            else:
                archive.addfile(entry)
        if git_links:
            source.seek(start)
            _add_linked_content(source, archive, git_links)


def _is_git_data(name: str) -> bool:
    return ".git" in PurePosixPath(name).parts


def _add_linked_content(
    source: BinaryIO, archive: tarfile.TarFile, links: dict[str, list[tarfile.TarInfo]]
) -> None:
    """Add the files that ``links`` lists by the omitted name that carries their content.

    The first name of each file gets the content, and its other names link to that one.
    """
    with tarfile.open(fileobj=source, mode="r|") as original:
        while links and (entry := original.next()) is not None:
            original.members.clear()  # type: ignore[attr-defined]
            if entry.name not in links or not entry.isfile():
                continue
            first, *others = links.pop(entry.name)
            first.type, first.linkname, first.size = tarfile.REGTYPE, "", entry.size
            # The long forms that the original header had of what has changed.
            first.pax_headers = _without(first.pax_headers, "linkpath", "size")
            content = original.extractfile(entry)
            assert content is not None
            with content:
                archive.addfile(first, content)
            for other in others:
                other.linkname = first.name
                other.pax_headers = _without(other.pax_headers, "linkpath")
                archive.addfile(other)
            archive.members.clear()  # type: ignore[attr-defined]


def _without(headers: Mapping[str, str], *names: str) -> dict[str, str]:
    return {name: value for name, value in headers.items() if name not in names}
