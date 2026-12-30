"""Each module imports only from its own layer and the layers below it.

``apps/backend/architecture.toml`` names the layers of the control plane and of the host, and lists
the imports that break the rules today. The list only gets shorter: a new import against the layers
fails, and so do an exception that is no longer needed and a limit that is not the list's length.
"""

from __future__ import annotations

import tomllib
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import pytest
from scripts import render_layers
from tests.support.import_boundaries import package_imports

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

BACKEND = render_layers.LAYERS.parent
#: Named here as well as in the script, so that CI runs this file for a change under docs/.
PAGE = render_layers.ROOT / "docs" / "developer" / "code-structure.md"
MAP = str(render_layers.LAYERS.relative_to(render_layers.ROOT))

Pair = tuple[str, str]


def _package(module: str) -> str:
    """The folder or single module directly under the program's package."""
    return module.partition(".")[0]


def _circle(pairs: Iterable[Pair]) -> list[str]:
    """Packages that import each other in a circle, the first one repeated at the end, or none."""
    graph: dict[str, set[str]] = defaultdict(set)
    for importer, imported in pairs:
        graph[_package(imported)].add(_package(importer))
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        return error.args[1]
    return []


def _circle_found(pairs: Iterable[Pair], place: str) -> list[str]:
    """One sentence about a circle between packages of one place, if there is one."""
    pairs = sorted(pairs)
    circle = _circle(pairs)
    if not circle:
        return []
    steps = set(pairwise(circle))
    closing = [
        f"{importer} -> {imported}"
        for importer, imported in pairs
        if (_package(importer), _package(imported)) in steps
    ]
    return [
        f"{' -> '.join(circle)} is a circle inside {place}: remove one of its steps, "
        f"which are {', '.join(closing)}, and run this test again, since there may be more."
    ]


def _within(folder: str, pairs: Iterable[Pair]) -> set[Pair]:
    """The imports between the packages and modules directly in a folder, named from there."""
    start = f"{folder}."
    inside = {
        (importer.removeprefix(start), imported.removeprefix(start))
        for importer, imported in pairs
        if importer.startswith(start) and imported.startswith(start)
    }
    return {pair for pair in inside if _package(pair[0]) != _package(pair[1])}


def _place(layers: list[dict[str, Any]], modules: Iterable[str]) -> tuple[dict[str, int], list]:
    """The depth of each module, 0 at the top, and what is wrong with the names of the layers."""
    depths: dict[str, int] = {}
    wrong = []
    for depth, layer in enumerate(layers):
        for name in layer["modules"]:
            if name in depths:
                wrong.append(f"{MAP} names {name} twice: keep it in one layer.")
            depths[name] = depth
    placed, used = {}, set()
    for module in modules:
        name = module
        while name and name not in depths:
            name = name.rpartition(".")[0]
        if name:
            placed[module] = depths[name]
            used.add(name)
        else:
            wrong.append(f"{module} has no layer: add it to one in {MAP}.")
    wrong += [f"{name} has no module: delete it from {MAP}." for name in depths if name not in used]
    return placed, wrong


def problems(program: dict[str, Any], imports: dict[str, dict[str, bool]]) -> list[str]:
    """What breaks the rules, each as one sentence that says what to do."""
    layers = [layer["name"] for layer in program["layers"]]
    depth, wrong = _place(program["layers"], imports)
    if wrong:
        return wrong

    length, limit = sum(map(len, program["exceptions"].values())), program["max_exceptions"]
    if length > limit:
        wrong.append(
            f"{MAP} lists {length} exceptions for {program['package']} and may list {limit}: "
            "move what the new import needs down, and do not raise the limit."
        )
    elif length < limit:
        wrong.append(
            f"{MAP} lists {length} exceptions for {program['package']}: "
            f"lower max_exceptions from {limit} to {length}."
        )

    pairs = {(importer, imported) for importer, found in imports.items() for imported in found}
    listed: dict[Pair, tuple[str, str]] = {}
    for layer, lines in program["exceptions"].items():
        for line in lines:
            importer, _, imported = line.removesuffix(" (types)").partition(" -> ")
            if (importer, imported) in listed or (importer, imported) not in pairs:
                wrong.append(
                    f'Delete "{line}" from {MAP}: it is listed twice or its import is gone.'
                )
            else:
                listed[importer, imported] = (layer, line)

    upward = {pair for pair in pairs if depth[pair[1]] < depth[pair[0]]}
    for importer, imported in sorted(upward - set(listed)):
        wrong.append(
            f"{importer} ({layers[depth[importer]]}) imports {imported} "
            f"({layers[depth[imported]]}), which is in a higher layer: move what it needs down."
        )

    beside = {
        pair
        for pair in pairs
        if depth[pair[0]] == depth[pair[1]] and _package(pair[0]) != _package(pair[1])
    }
    kept = beside - set(listed)
    wrong += _circle_found(kept, "one layer")
    for folder in program.get("no_circle_in", []):
        inside = _within(folder, pairs)
        if not inside:
            wrong.append(f"no_circle_in in {MAP} names {folder}, which has no packages: delete it.")
        wrong += _circle_found(inside, folder)

    for pair, (layer, line) in listed.items():
        types_only = imports[pair[0]][pair[1]]
        if pair in beside and not _circle({*kept, pair}):
            # Kept from here on, so that of two exceptions for one circle only one is deleted.
            kept.add(pair)
            wrong.append(f'Delete "{line}" from {MAP}: the layers allow this import now.')
        elif pair not in upward | beside:
            wrong.append(f'Delete "{line}" from {MAP}: the layers allow this import now.')
        elif layer != layers[depth[pair[0]]]:
            wrong.append(f'Move "{line}" in {MAP} to the layer {layers[depth[pair[0]]]}.')
        elif types_only and not line.endswith(" (types)"):
            wrong.append(f'Add " (types)" to "{line}" in {MAP}: nothing needs it at run time.')
        elif not types_only and line.endswith(" (types)"):
            wrong.append(
                f"{pair[0]} imports {pair[1]} at run time, and its exception is for types only: "
                "import it under TYPE_CHECKING."
            )
    return wrong


@pytest.mark.parametrize("name", ["control_plane", "host"])
def test_imports_follow_the_layers(name: str) -> None:
    """Imports go down, and the exceptions are exactly the ones that are listed."""
    program = tomllib.loads(render_layers.LAYERS.read_text(encoding="utf-8"))[name]
    counts = {layer: len(lines) for layer, lines in program["exceptions"].items()}
    print(f"{name}: {sum(counts.values())} exceptions, {counts}")
    wrong = problems(program, package_imports(BACKEND / program["package"]))
    assert not wrong, "\n" + "\n".join(wrong)


def test_code_structure_shows_the_layers() -> None:
    """The picture and the table in the developer documentation come from the same file."""
    page = PAGE.read_text(encoding="utf-8")
    assert render_layers.rendered(page) == page, (
        f"{PAGE.name} does not show the layers of {MAP}: run "
        "`uv run python scripts/render_layers.py`, then translate what it changed in the table."
    )


#: Allowed: ``low`` below everything, and ``left`` using ``right`` beside it.
ALLOWED = {
    "top": {"left": False, "low": False},
    "left": {"right.a": False, "low": False},
    "right": {},
    "right.a": {"right": False, "low": False},
    "low": {},
}


@pytest.mark.parametrize(
    ("added", "exceptions", "expected"),
    [
        ({}, {}, None),
        ({"low": {"top": False}}, {}, "low (bottom) imports top (top), which is in a higher layer"),
        ({"low": {"top": False}}, {"bottom": ["low -> top"]}, None),
        ({"low": {"top": True}}, {"bottom": ["low -> top (types)"]}, None),
        ({"low": {"top": True}}, {"bottom": ["low -> top"]}, 'Add " (types)" to "low -> top"'),
        (
            {"low": {"top": False}},
            {"bottom": ["low -> top (types)"]},
            "its exception is for types only: import it under TYPE_CHECKING",
        ),
        ({"low": {"top": False}}, {"middle": ["low -> top"]}, 'Move "low -> top"'),
        ({}, {"bottom": ["low -> top"]}, "its import is gone"),
        ({}, {"top": ["top -> low"]}, 'Delete "top -> low"'),
        ({"low": {"top": False}}, {"bottom": ["low -> top"] * 2}, "it is listed twice"),
        ({"right.a": {"left": False}}, {}, "is a circle inside one layer"),
        ({"right.a": {"left": False}}, {"middle": ["right.a -> left"]}, None),
        ({}, {"middle": ["left -> right.a"]}, "the layers allow this import now"),
        (
            {"right.a": {"left": False}},
            {"middle": ["left -> right.a", "right.a -> left"]},
            'Delete "left -> right.a"',
        ),
        (
            {"low": {"top": False, "left": False, "right": False}},
            {"bottom": ["low -> top", "low -> left", "low -> right"]},
            "lists 3 exceptions for program and may list 2",
        ),
        ({"new": {}}, {}, "new has no layer"),
    ],
)
def test_each_break_is_reported(
    added: dict[str, dict[str, bool]], exceptions: dict[str, list[str]], expected: str | None
) -> None:
    """Negative controls: one break gives one sentence, and an allowed import gives none."""
    program = {
        "layers": [
            {"name": "top", "modules": ["top"]},
            {"name": "middle", "modules": ["left", "right"]},
            {"name": "bottom", "modules": ["low"]},
        ],
        "package": "program",
        "max_exceptions": min(2, sum(map(len, exceptions.values()))),
        "exceptions": exceptions,
    }
    wrong = problems(program, ALLOWED | added)
    if expected is None:
        assert wrong == []
    else:
        assert len(wrong) == 1
        assert expected in wrong[0]


@pytest.mark.parametrize(
    ("added", "expected"),
    [
        ({}, None),
        ({"flows.b.y": {"flows.a.x": True}}, "is a circle inside flows"),
        ({"flows.a.x": {}}, "names flows, which has no packages"),
    ],
)
def test_a_circle_inside_a_named_folder_is_reported(
    added: dict[str, dict[str, bool]], expected: str | None
) -> None:
    """The packages of a folder that the map names import each other in one direction."""
    program = {
        "layers": [{"name": "only", "modules": ["flows"]}],
        "package": "program",
        "max_exceptions": 0,
        "no_circle_in": ["flows"],
        "exceptions": {},
    }
    imports = {
        "flows.a.x": {"flows.b": False, "flows.a.z": False},
        "flows.a.z": {"flows.a.x": False},
    }
    wrong = problems(program, imports | {"flows.b": {}} | added)
    if expected is None:
        assert wrong == []
    else:
        assert len(wrong) == 1
        assert expected in wrong[0]


def test_a_free_place_is_reported() -> None:
    """A limit above the list's length would let a new exception in unnoticed."""
    layers = [{"name": "only", "modules": ["a"]}]
    program = {"layers": layers, "package": "program", "max_exceptions": 1, "exceptions": {}}
    assert problems(program, {"a": {}}) == [
        f"{MAP} lists 0 exceptions for program: lower max_exceptions from 1 to 0."
    ]


def test_a_name_without_a_module_is_reported() -> None:
    """A layer names no module that is gone, and no module twice."""
    layers = [{"name": "top", "modules": ["a", "gone"]}, {"name": "low", "modules": ["a"]}]
    wrong = problems({"layers": layers, "exceptions": {}}, {"a": {}})
    assert [sentence.split(":")[0] for sentence in wrong] == [
        f"{MAP} names a twice",
        "gone has no module",
    ]


def test_the_picture_shows_every_layer_of_the_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A layer that holds only the package's own ``__init__.py`` is in both."""
    layers = tmp_path / "architecture.toml"
    layers.write_text(
        '[program]\ntitle = "Program"\npackage = "program"\n'
        'layers = [{ name = "only", holds = "Nothing", modules = ["__init__"] }]\n'
    )
    monkeypatch.setattr(render_layers, "LAYERS", layers)
    block = render_layers.layers_block()
    assert "  only          __init__\n" in block
    assert "| Program | `only` | Nothing |" in block


def test_every_form_of_import_is_seen(tmp_path: Path) -> None:
    """Relative, inside a function and for types; a package only where something of it is used."""
    root = tmp_path / "program"
    (root / "part").mkdir(parents=True)
    (root / "__init__.py").write_text("")
    (root / "part" / "__init__.py").write_text("VALUE = 1\n")
    (root / "part" / "one.py").write_text(
        "from typing import TYPE_CHECKING\n"
        "from . import two\n"
        "if TYPE_CHECKING:\n"
        "    from program.part import VALUE\n"
        "    from program.part.two import Two\n"
        "    import program.three\n"
        "if typing.TYPE_CHECKING and sys.platform:\n"
        "    import program.five\n"
        "else:\n"
        "    import program.six\n"
        "if TYPE_CHECKING or sys.platform:\n"
        "    import program.seven\n"
        "def later():\n"
        "    from ..four import thing\n"
    )
    for name in ("part/two", "three", "four", "five", "six", "seven"):
        (root / f"{name}.py").write_text("import program\nimport json\n")

    assert package_imports(root) == {
        "__init__": {},
        "part": {},
        "part.one": {
            "five": True,
            "four": False,
            "part": True,
            "part.two": False,
            "seven": False,
            "six": False,
            "three": True,
        },
        **{
            name: {"__init__": False}
            for name in ("part.two", "three", "four", "five", "six", "seven")
        },
    }
