"""A repository method that implements its port carries no docstring of its own.

The port is where a method's contract is written. A repository that subclasses
its port marks each implementing method ``@override``, and a docstring there
would be a second copy of the contract, free to drift from the first (issue
#786). Notes about the SQL itself belong in comments inside the body.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
REPOSITORIES_DIR = REPO_ROOT / "apps" / "backend" / "cloud_agent" / "storage" / "repositories"


def _is_override(decorator: ast.expr) -> bool:
    name = (
        decorator.attr if isinstance(decorator, ast.Attribute) else getattr(decorator, "id", None)
    )
    return name == "override"


def _documented_overrides(path: Path, root: Path = REPO_ROOT) -> list[str]:
    tree = ast.parse(path.read_text(), filename=str(path))
    found = []
    for cls in (node for node in tree.body if isinstance(node, ast.ClassDef)):
        for method in cls.body:
            if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if any(_is_override(d) for d in method.decorator_list) and ast.get_docstring(method):
                found.append(f"{path.relative_to(root)}: {cls.name}.{method.name}")
    return found


def test_methods_that_implement_a_port_leave_the_contract_to_the_port() -> None:
    documented = [
        entry
        for path in sorted(REPOSITORIES_DIR.rglob("*.py"))
        for entry in _documented_overrides(path)
    ]
    assert documented == [], "move these docstrings into the port: " + ", ".join(documented)


def test_the_check_sees_an_override_with_a_docstring(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        "class Repo(Port):\n"
        "    @override\n"
        "    async def get(self):\n"
        '        """A second copy."""\n'
        "    @override\n"
        "    def put(self):\n"
        "        return 1\n"
    )
    assert [entry.rsplit(" ", 1)[-1] for entry in _documented_overrides(sample, tmp_path)] == [
        "Repo.get"
    ]
