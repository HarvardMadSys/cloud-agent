"""Which paths of a workspace the owner's file requests may name."""

from __future__ import annotations

import pytest

from cloud_agent_shared.workspace_browser import WorkspacePathError, normalize_workspace_path


@pytest.mark.parametrize(
    "path",
    ["", "a.txt", "folder/a b.txt", "C\\d.txt", "a\\b/..\\c", "\\", "\\.git", "..\\..\\x", "é/😀"],
)
def test_every_name_that_linux_allows_is_accepted_as_it_is(path):
    assert normalize_workspace_path(path) == path


@pytest.mark.parametrize(
    "path",
    ["/a", "a//b", "a/", ".", "..", "a/../b", "a\\b/../c", ".git", "a/.GIT/config", "C:/a", "a\0b"],
)
def test_a_path_that_leads_elsewhere_or_into_git_is_refused(path):
    with pytest.raises(WorkspacePathError):
        normalize_workspace_path(path)
