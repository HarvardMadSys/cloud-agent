"""What `Depends(get_storage)` hands a handler, checked against what it claims."""

from __future__ import annotations

import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
CONTROL = REPO_ROOT / "apps" / "backend" / "cloud_agent"

#: Every module of the API and of the relays. Enumerated rather than listed: a surface that
#: moves into its own module must be covered without editing this tuple, and a
#: list is how the module nobody remembers stays unchecked.
MODULES = tuple(sorted([*(CONTROL / "api").glob("*.py"), *(CONTROL / "relays").rglob("*.py")]))

PARAMETER = re.compile(
    r"^[ \t]*(?P<name>\w+):[ \t]*(?P<annotation>[^=\n]+?)[ \t]*=[ \t]*Depends\(get_storage\)",
    re.MULTILINE,
)

PORT_CLASS = re.compile(r"^class (\w+)\(Protocol\)", re.MULTILINE)


def port_names() -> set[str]:
    """Every capability port's class name, read from the ports package itself."""
    found: set[str] = set()
    for path in (REPO_ROOT / "apps" / "backend" / "cloud_agent" / "ports").glob("*.py"):
        found |= set(PORT_CLASS.findall(path.read_text(encoding="utf-8")))
    assert found, "no capability ports were found; the ports package moved"
    return found


def test_no_handler_annotates_one_port_for_the_whole_store() -> None:
    ports = port_names()
    found = 0
    wrong: list[tuple[str, str, str]] = []
    for module in MODULES:
        for match in PARAMETER.finditer(module.read_text(encoding="utf-8")):
            found += 1
            annotation = match.group("annotation").strip()
            if annotation and any(port in annotation for port in ports):
                name = str(module.relative_to(CONTROL))
                wrong.append((name, match.group("name"), annotation))

    # A regex that matched nothing would pass every module silently.
    assert found >= 5, f"only {found} store dependencies were found; the pattern has drifted"
    assert not wrong, (
        "these Depends(get_storage) parameters (module, name, annotation) name a port "
        "rather than the assembly that dependency returns, so any attribute lookup on "
        f"them resolves against the assembly at runtime: {wrong}"
    )
