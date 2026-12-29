"""Resolve Python imports for source-level dependency boundary checks."""

from __future__ import annotations

import ast
from importlib.util import resolve_name
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


def _imports(node: ast.AST, *, package: str) -> Iterator[tuple[str, str]]:
    """Yield the target and the imported name of each import below ``node``.

    ``import a.b`` has no name, so its second item is empty.
    """
    for child in ast.walk(node):
        if isinstance(child, ast.Import):
            yield from ((alias.name, "") for alias in child.names)
        elif isinstance(child, ast.ImportFrom):
            target = child.module or ""
            if child.level:
                target = resolve_name("." * child.level + target, package)
            yield from ((target, alias.name) for alias in child.names)


def imported_modules(source: str, *, package: str) -> set[str]:
    """Return import targets, including relative and from-package imports.

    Scan every AST node so imports inside functions and TYPE_CHECKING blocks
    obey the same rules as imports at module scope.
    """
    modules: set[str] = set()
    for target, name in _imports(ast.parse(source), package=package):
        modules.add(target)
        if name and name != "*":
            modules.add(f"{target}.{name}")
    return modules


def file_imports(path: Path, *, root: Path, package_name: str) -> set[str]:
    """Resolve a source file's imports against its containing package."""
    relative_parent = path.relative_to(root).parent.parts
    package = ".".join((package_name, *relative_parent))
    return imported_modules(path.read_text(encoding="utf-8"), package=package)


def matches_package(module: str, package: str) -> bool:
    """Match a package itself or a module beneath it."""
    return module == package or module.startswith(f"{package}.")


def package_imports(root: Path) -> dict[str, dict[str, bool]]:
    """Map each module of the package at ``root`` to the package's modules it imports.

    The value says whether the import is for types only. Names are relative to the package, whose
    own ``__init__.py`` is ``__init__``. ``from package import module`` counts as an import of the
    module, and not of the package too.
    """
    files = {}
    for path in sorted(root.rglob("*.py")):
        parts = path.relative_to(root).with_suffix("").parts
        files[".".join(parts[:-1] if parts[1:] and parts[-1] == "__init__" else parts)] = path

    def imported_by(tree: ast.Module, path: Path) -> set[str]:
        package = ".".join((root.name, *path.relative_to(root).parent.parts))
        found = set()
        for target, name in _imports(tree, package=package):
            if matches_package(target, root.name):
                module = f"{target}.{name}".removeprefix(f"{root.name}.").rstrip(".")
                while module and module not in files:
                    module = module.rpartition(".")[0]
                found.add(module or "__init__")
        return found

    imports = {}
    for module, path in files.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        every = imported_by(tree, path) - {module}
        for node in ast.walk(tree):
            if isinstance(node, ast.If) and ast.unparse(node.test) == "TYPE_CHECKING":
                node.body = []
        runs = imported_by(tree, path)
        imports[module] = {imported: imported not in runs for imported in sorted(every)}
    return imports
