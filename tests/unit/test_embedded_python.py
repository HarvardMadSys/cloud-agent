"""The Python inside our scripts, compose files, workflows and Dockerfiles names what exists.

Type checking and the other tests do not read it, and a test of a script answers ``docker exec``
with a fake. So a name that moves breaks a deployment, not a test.
"""

from __future__ import annotations

import ast
import builtins
import importlib
import importlib.util
import inspect
import json
import re
import subprocess
import sys
import textwrap
import typing
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

import pytest

from cloud_agent_host.container import sandbox
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    SHARED_SANDBOX_RUNTIME_PINS,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ("*.sh", "*.yml", "*.yaml", "*Dockerfile*", "*Makefile", "*.service", "*.mk")
OURS = re.compile(r"(?:cloud_agent(?:_host|_shared)?|deploy)(?:\.|$)")
_IMPORTS_OURS = re.compile(
    r"\b(?:from|import)\s+(?:cloud_agent(?:_host|_shared)?|deploy)(?:\.\w+)*(?=\s+import\b|\s*(?:[,;'\"]|$))",
    re.M,
)

#: Python by its name, or in a variable named after it.
_PYTHON = (
    r"(?<![\w./$-])(?:[\w./-]*python[\d.]*|\$\{?\w*(?i:python)\w*[^\s\"'}]*\}?)(?![\w./:=-])[\"']?"
)
_NEXT = r"(?:[\s,\"'\\]|- )+"
#: Every way to hand Python a program: ``-c``, as words or as a list, a heredoc, and a pipe.
_STARTS = re.compile(
    rf"{_PYTHON}(?:{_NEXT}-[\w-]+(?:[ =]\w+)?)*?{_NEXT}-[A-Za-z]*c\b"
    rf"|{_PYTHON}[^\n|;&]*<<"
    rf"|\|[ \t]*{_PYTHON}(?:[ \t]+-)?[ \t]*(?=$|[|;&)])",
    re.M,
)
#: The ways our files use today, which are the ones this test reads.
_OPTIONS = r"[\w./-]*python[\d.]*(?:[ \t]+-[A-Zu-z]+)*[ \t]+"
_WORDS = re.compile(_OPTIONS + r"-c\s*(?:\\\n\s*)?'([^']*)'")
_LIST = re.compile(r"[\w./-]*python[\d.]*\", \"-c\", (\"(?:[^\"\\]|\\.)*\")")
_HEREDOC = re.compile(_OPTIONS + r"-(?= )[^\n]*<<'(\w+)'\n(.*?)\n[ \t]*\1[ \t]*$", re.S | re.M)
#: ``-m`` and its module, on one command line or as items of a list.
_MODULE = re.compile(
    r"(?<![\w-])-[A-Za-z]*m[\"',\s-]+((?:cloud_agent(?:_host|_shared)?|deploy)\.[\w.]+)"
)
#: What a server loads: ``module:name``.
_SERVED = re.compile(r"\b(cloud_agent(?:_host|_shared)?(?:\.\w+)+):(\w+)")


def _tracked(*patterns: str) -> list[tuple[str, str]]:
    listed = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split("\0")
    return [
        (name, (ROOT / name).read_text(encoding="utf-8"))
        for name in listed
        if any(fnmatch(name, pattern) for pattern in patterns)
        and not name.startswith(("tests/", "docs/"))
        and (ROOT / name).is_file()
    ]


def _blocks(text: str) -> list[tuple[int, str]]:
    """Each Python program in a script, with the line it starts on.

    A program that is handed over in another way, or an import of ours outside the programs found,
    is an error here: the test would otherwise pass over it.
    """
    # Comments keep their length, so positions stay those of the file.
    text = re.sub(r"^[ \t]*#.*", lambda m: " " * len(m[0]), text, flags=re.M)
    found = {m.start(): m[1] for m in _WORDS.finditer(text)}
    found |= {m.start(): json.loads(m[1]) for m in _LIST.finditer(text)}
    found |= {m.start(): textwrap.dedent(m[2]) for m in _HEREDOC.finditer(text)}
    lines = {at: text.count("\n", 0, at) + 1 for at in found}
    inside = [
        range(m.start(), m.end()) for r in (_WORDS, _LIST, _HEREDOC) for m in r.finditer(text)
    ]
    unread = [
        text.count("\n", 0, m.start()) + 1
        for start in (_STARTS, _IMPORTS_OURS)
        for m in start.finditer(text)
        if not any(m.start() in span for span in inside)
    ]
    assert not unread, f"this test cannot read the Python on lines {unread}: teach it the form"
    return [(lines[at], code) for at, code in sorted(found.items())]


def _strings(text: str) -> list[tuple[int, str]]:
    """Each string of a Python file that is a program with an import of ours, and its line."""
    tree = ast.parse(text)
    prose = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    return [
        (node.lineno, textwrap.dedent(node.value))
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in prose
        and _IMPORTS_OURS.search(node.value)
    ]


class _Unknown(Exception):
    """Nothing is known of an expression, as of one that uses only other people's names."""


class _Names(ast.NodeVisitor):
    """Follows our names through one program and records each use that cannot work.

    A name stands for the object it was imported as, or for an instance of the class that a call of
    ours says it returns.
    """

    def __init__(self) -> None:
        self.names: dict[str, tuple[str, Any]] = {}
        self.wrong: list[str] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if OURS.match(alias.name) and (module := self._module(alias.name)) is not None:
                top = module if alias.asname else importlib.import_module(alias.name.split(".")[0])
                self.names[alias.asname or alias.name.split(".")[0]] = ("object", top)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if not OURS.match(node.module or "") or (module := self._module(node.module or "")) is None:
            return
        for alias in node.names:
            if hasattr(module, alias.name):
                self.names[alias.asname or alias.name] = ("object", getattr(module, alias.name))
            elif (part := self._module(f"{node.module}.{alias.name}")) is not None:
                self.names[alias.asname or alias.name] = ("object", part)

    def visit_Assign(self, node: ast.Assign) -> None:
        self.generic_visit(node)
        try:
            value = self._value(node.value)
        except _Unknown:
            return
        for target in node.targets:
            if isinstance(target, ast.Name):
                self.names[target.id] = value

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self.generic_visit(node)
        try:
            kind, owner = self._value(node.value)
        except _Unknown:
            return
        if owner is None or not hasattr(owner, node.attr):
            self.wrong.append(f"{ast.unparse(node)}: {kind} {owner!r} has no {node.attr!r}")

    def visit_Call(self, node: ast.Call) -> None:
        self.generic_visit(node)
        try:
            _kind, called = self._value(node.func)
        except _Unknown:
            return
        if any(isinstance(arg, ast.Starred) for arg in node.args) or not all(
            keyword.arg for keyword in node.keywords
        ):
            return
        method = isinstance(node.func, ast.Attribute) and self._of_instance(node.func)
        given = [None] * (len(node.args) + bool(method))
        try:
            inspect.signature(called).bind(*given, **{str(k.arg): None for k in node.keywords})
        except TypeError as exc:
            self.wrong.append(f"{ast.unparse(node)}: {exc}")

    def _of_instance(self, node: ast.Attribute) -> bool:
        kind, owner = self._value(node.value)
        static = inspect.getattr_static(owner, node.attr, None)
        return kind == "instance" and not isinstance(static, staticmethod | classmethod)

    def _module(self, name: str) -> Any:
        try:
            return importlib.import_module(name)
        except ModuleNotFoundError as exc:
            self.wrong.append(str(exc))
            return None

    def _value(self, node: ast.expr) -> tuple[str, Any]:
        """What ``node`` stands for: an object of ours, or an instance of a class."""
        if isinstance(node, ast.Name) and node.id in self.names:
            return self.names[node.id]
        if isinstance(node, ast.Attribute):
            kind, owner = self._value(node.value)
            if owner is not None and hasattr(owner, node.attr):
                if kind == "instance" and not callable(getattr(owner, node.attr)):
                    raise _Unknown
                return "object", getattr(owner, node.attr)
        if isinstance(node, ast.Call):
            _kind, called = self._value(node.func)
            if inspect.isclass(called):
                return "instance", called
            returned = typing.get_type_hints(called).get("return")
            if inspect.isclass(returned) and not hasattr(builtins, returned.__name__):
                return "instance", returned
        raise _Unknown


def _faults(code: str) -> list[str]:
    names = _Names()
    names.visit(ast.parse(code))
    return names.wrong


def _command_fault(module: str) -> str | None:
    """Why ``python -m module`` starts nothing, or ``None``."""
    try:
        spec = importlib.util.find_spec(module)
        if spec is not None and spec.submodule_search_locations is not None:
            spec = importlib.util.find_spec(f"{module}.__main__")
            return None if spec else f"{module} is a package without __main__"
    except ModuleNotFoundError:
        spec = None
    if spec is None or spec.origin is None:
        return f"there is no module {module}"
    if "__main__" not in Path(spec.origin).read_text(encoding="utf-8"):
        return f"{module} does nothing as a command"
    return None


def test_the_python_in_our_scripts_uses_names_that_exist() -> None:
    faults, ours = [], 0
    for name, text in _tracked(*SCRIPTS):
        for line, code in _blocks(text):
            ours += "cloud_agent" in code
            faults += [f"{name}:{line} {fault}" for fault in _faults(code)]
    assert faults == []
    assert ours >= 3, "the scan finds the programs of the deploy scripts"


def test_the_python_in_the_strings_of_our_programs_uses_names_that_exist() -> None:
    """A string that is not Python is an error too: it may be a program in a form unknown here."""
    programs = [
        (name, line, code) for name, text in _tracked("*.py") for line, code in _strings(text)
    ]
    assert [
        f"{name}:{line} {fault}" for name, line, code in programs for fault in _faults(code)
    ] == []
    assert "deploy/release/smoke.py" in {name for name, _line, _code in programs}


def test_every_module_our_scripts_and_programs_start_is_a_command() -> None:
    started = {
        (name, module)
        for name, text in _tracked(*SCRIPTS, "*.py")
        for module in _MODULE.findall(text)
    }
    assert [
        (name, fault) for name, module in sorted(started) if (fault := _command_fault(module))
    ] == []
    assert {
        "cloud_agent_host.runner",
        "cloud_agent_host.sandbox_manager",
        "cloud_agent_host.candidate_check",
        "cloud_agent_host.host_capacity",
    } <= {module for _name, module in started}


def test_every_application_a_server_loads_exists() -> None:
    served = {
        (name, *names) for name, text in _tracked(*SCRIPTS) for names in _SERVED.findall(text)
    }
    assert served
    assert [
        item for item in sorted(served) if not hasattr(importlib.import_module(item[1]), item[2])
    ] == []


_MADE = "from cloud_agent_host.container.sandbox import build_backend_from_env as make\n"


def test_the_scan_sees_a_name_that_is_gone() -> None:
    cases = [
        ("from cloud_agent_host.no_such import x", "No module named"),
        ("from cloud_agent_host.container import no_such", "No module named"),
        ("import cloud_agent_host.no_such", "No module named"),
        (_MADE + "backend = make()\nbackend.no_such()", "has no 'no_such'"),
        (_MADE + "make().no_such()", "has no 'no_such'"),
        (_MADE + "make(no_such=1)", "unexpected keyword"),
        (_MADE + "backend = make()\nbackend.check_network(1, 2, 3)", "too many"),
        (_MADE + "backend = make()\nbackend.validate_guest_kernel()", "missing a required"),
    ]
    seen = {code: _faults(code) for code, _ in cases}
    assert not [c for c, fault in cases if len(seen[c]) != 1 or fault not in seen[c][0]], seen


def test_the_scan_reads_each_way_a_script_writes_python() -> None:
    text = (
        "python3 -I -c 'a = 1'\n"
        "x \"$(docker exec r python -c \\\n  'b = 1')\"\n"
        "uv run python - <<'PY'\n  if c:\n      d\n  PY\n"
        'test: ["CMD", "/venv/bin/python3", "-c", "e = \\"1\\""]\n'
        "# python -c is a comment\n"
    )
    assert _blocks(text) == [(1, "a = 1"), (2, "b = 1"), (4, "if c:\n    d"), (8, 'e = "1"')]


@pytest.mark.parametrize(
    "text",
    [
        'python -c "$PROGRAM"',
        'python -c "a = 1"',
        "\"$PYTHON\" -c 'a = 1'",
        "${AGENT_PYTHON:-python3} -c 'a = 1'",
        "python -Ic 'a = 1'",
        "python -W ignore -c 'a = 1'",
        "python <<EOF\na = 1\nEOF",
        "python - <<EOF\na = 1\nEOF",
        "echo 'a = 1' | python3",
        "cat program | python3 -\n",
        "command:\n  - python\n  - -c\n  - a = 1\n",
        "command: [python, -c, a = 1]",
        "entrypoint: python\ncommand: ['-c', 'import cloud_agent_host.runner']",
    ],
)
def test_the_scan_refuses_a_form_it_cannot_read(text: str) -> None:
    with pytest.raises(AssertionError, match="cannot read"):
        _blocks(text)


#: The attestation in ``sandbox_host.sh`` until ``preflight`` became a function.
_EARLIER_ATTESTATION = """
from cloud_agent_host.container.sandbox import build_backend_from_env
from cloud_agent_host.service.host_capabilities import _shared_live_host_capabilities as capabilities
backend = build_backend_from_env()
backend.preflight()
print(",".join(capabilities(backend, backend.version_stamp())))"""


def _attestation() -> str:
    text = (ROOT / "deploy/host/sandbox_host.sh").read_text(encoding="utf-8")
    [code] = [code for _line, code in _blocks(text) if "_shared_live_host_capabilities" in code]
    return code


@pytest.fixture
def checked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The checks that ran, on a Kata backend whose Docker, group and network are stand-ins."""
    ran: list[str] = []
    backend = ContainerBackend(image="img", runtime=KATA_RUNTIME)

    def group(_manager: ChatSandboxManager) -> str:
        ran.append("group")
        return "guest-kernel"

    monkeypatch.setattr(sandbox, "build_backend_from_env", lambda: backend)
    monkeypatch.setattr(backend, "check_ready", lambda: ran.append("backend"))
    monkeypatch.setattr(ChatSandboxManager, "probe_guest_observer", group)
    monkeypatch.setattr(backend, "check_network", lambda _versions: ran.append("network"))
    stamp = {
        "sandbox_image_digest": "sha256:abc",
        "runtime_versions": dict(SHARED_SANDBOX_RUNTIME_PINS),
        "helper_versions": dict(SHARED_SANDBOX_HELPER_PINS),
    }
    monkeypatch.setattr(backend, "version_stamp", lambda: stamp)
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", "http://manager")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "test-token")
    return ran


def test_the_host_script_checks_the_host_and_reads_what_it_attests(
    checked: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    exec(compile(_attestation(), "sandbox_host.sh", "exec"), {})
    assert checked == ["backend", "group", "network"]
    assert SHARED_SANDBOX_CAPABILITY in capsys.readouterr().out.strip().split(",")


def test_the_host_script_checks_a_runner_of_an_earlier_release(
    checked: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """After an update that failed before it replaced the containers."""
    monkeypatch.setitem(sys.modules, "cloud_agent_host.container.sandbox_preflight", None)
    monkeypatch.setattr(ContainerBackend, "preflight", lambda _self: checked.append("method"))
    exec(compile(_attestation(), "sandbox_host.sh", "exec"), {})
    assert checked == ["method"]
    assert SHARED_SANDBOX_CAPABILITY in capsys.readouterr().out.strip().split(",")


def test_the_host_script_reports_another_missing_module(
    checked: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the function's own module tells an earlier release; the rest is a broken image."""
    monkeypatch.delitem(sys.modules, "cloud_agent_host.container.sandbox_preflight", raising=False)
    monkeypatch.setitem(sys.modules, "cloud_agent_host.container.chat_sandbox", None)
    with pytest.raises(ModuleNotFoundError, match="chat_sandbox"):
        exec(compile(_attestation(), "sandbox_host.sh", "exec"), {})
    assert checked == []


def test_the_host_script_of_an_earlier_release_checks_this_runner(
    checked: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The turn's process that the script starts next runs the whole check, with the group."""
    exec(compile(_EARLIER_ATTESTATION, "sandbox_host.sh", "exec"), {})
    assert checked == ["backend", "network"]
    assert SHARED_SANDBOX_CAPABILITY in capsys.readouterr().out.strip().split(",")


def test_only_a_host_script_calls_the_backends_part_of_the_check() -> None:
    """The method leaves out the group, so our own code runs the function."""
    uses = {
        (name, ast.unparse(node))
        for name, text in _tracked("*.py")
        for node in ast.walk(ast.parse(text))
        if isinstance(node, ast.Attribute) and node.attr == "preflight"
    }
    # The control plane's check of a server before it is set up, another method of this name.
    assert uses == {
        (
            "apps/backend/cloud_agent/application/compute/compute_resources.py",
            "self.bootstrap.preflight",
        ),
        ("apps/backend/cloud_agent/providers/compute/host_bootstrap.py", "self.preflight"),
    }
    programs = [
        name
        for scan, patterns in ((_blocks, SCRIPTS), (_strings, ("*.py",)))
        for name, text in _tracked(*patterns)
        for _line, code in scan(text)
        if "backend.preflight" in code
    ]
    assert programs == ["deploy/host/sandbox_host.sh"]
