"""The program that a command is grouped under."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

from cloud_agent.context import command_program
from cloud_agent.context.command_executions import MAX_COMMAND_EXECUTIONS
from cloud_agent.context.command_program import parse_program

if TYPE_CHECKING:
    import pytest


def test_the_parsed_program_skips_setup_and_names_the_subject():
    expected = [
        ("pytest -q", "pytest"),
        ("/usr/bin/git status", "git"),
        ("cd /tmp && ls -la", "ls"),
        ("FOO=bar BAZ=1 make test", "make"),
        ("cd /work", "shell"),
        # A trailing assignment names nothing, so the line is not grouped as `cd`.
        ("cd /tmp && FOO=1", "shell"),
        ("env -u HOME FOO=1 timeout 30 npm run build", "npm"),
        ("sudo -u root systemctl restart nginx", "systemctl"),
        ("if true; then echo hi; fi", "shell"),
        ("  ", "shell"),
        ("bash -c 'npm test'", "bash"),
        ("# run the tests; quietly\npytest -q", "pytest"),
        ("cd /work # it's the repository\nmake test", "make"),
        ("# nothing here", "shell"),
        ("FOO=a#b make", "make"),
        ("FOO=''#b make", "make"),
        ("#!/bin/bash\nls", "bash"),
        # A redirection is neither a separator nor a program, wherever it stands.
        ("cd /repo 2>&1 && npm test", "npm"),
        ("cd /repo &>/dev/null && npm test", "npm"),
        ("cd /repo >&2; npm test", "npm"),
        ("2>/dev/null ls", "ls"),
        ("> 'my log' 2>&1 make", "make"),
        ("< in.txt >>out.txt sort", "sort"),
        ("> '' ls", "ls"),
        ("time 2>/dev/null ls", "ls"),
        ("cd /repo & npm test", "npm"),
        ("run2>log", "run2"),
        ("echo '>' x", "echo"),
        ("'2>x' ls", "shell"),
        ("cat <<'EOF'\nbody\nEOF", "cat"),
        ("<<EOF cat\nbody\nEOF", "cat"),
        ("diff <(ls) b", "diff"),
    ]
    assert [(command, parse_program(command)) for command, _ in expected] == expected


#: Shell fragments that reach every branch of the tokenizer and resolver, and
#: strings a cache key must keep apart: lone surrogates, and a surrogate pair
#: spelled as two code points, which ``"\U0001f642 status"`` below spells as one.
_COMMAND_PIECES = (
    "git status",
    "npm test -- --run",
    "/usr/bin/make -j4",
    "./run.sh -x - --",
    "env -u HOME FOO=1 A_B=x=y",
    "sudo -u root -i",
    "timeout 1.5m nice -n 5",
    "time -f %e exec -a name",
    "command nohup builtin",
    "cd /tmp &&",
    "export A=1; source . ; pushd x",
    "if true; then fi",
    "for f in x; do done",
    "[[ -f x ]] || test -d y || eval z",
    "$HOME `pwd` x$y",
    '\'a b\' "c \\" d"',
    "'unterminated",
    '"open',
    "\\ x \\\n y",
    "<<'EOF'\nbody\nEOF",
    "2>&1 | head |& tee out.txt &",
    "( git log ) { make; } !",
    "\t\r\n;",
    "café 日本 🙂",
    "\ud83d\ude42 \ud800 x\udfff",
    "",
    "a" * 130,
)


def _count_resolutions(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Empty the remembered programs and record each command the parser resolves."""
    resolved: list[str] = []
    resolve = command_program._parse_program

    def counting_resolve(command: str) -> str:
        resolved.append(command)
        return resolve(command)

    monkeypatch.setattr(command_program, "_parse_program", counting_resolve)
    command_program._PROGRAMS.clear()
    return resolved


def test_a_remembered_program_is_the_one_the_parser_resolves(monkeypatch):
    """Remembering changes no answer, and no two distinct commands share an entry."""
    rng = random.Random(1251)
    commands = [
        "".join(rng.choice(_COMMAND_PIECES) + rng.choice(("", " ", "  ")) for _ in range(size))
        for size in (rng.randrange(0, 9) for _ in range(3000))
    ]
    commands += [command.upper() for command in commands[:300]]
    # Look-alikes that a lossy key would merge: what ``ignore``, ``replace`` and
    # ``backslashreplace`` make of a lone surrogate, and a pair as UTF-16 sees it.
    commands += ["git", "git?", "git\\ud800", "git\ud800"]
    commands += ["\ud83d\ude42 status", "\U0001f642 status"]
    expected = [command_program._parse_program(command) for command in commands]
    distinct = list(dict.fromkeys(commands))
    resolved = _count_resolutions(monkeypatch)
    assert [parse_program(command) for command in commands] == expected
    assert resolved == distinct
    order = list(range(len(commands)))
    rng.shuffle(order)
    assert [parse_program(commands[i]) for i in order] == [expected[i] for i in order]
    assert resolved == distinct


def test_the_remembered_programs_forget_the_least_recently_used_first():
    """A lookup refreshes an entry, so a full cache drops the one used longest ago."""
    programs = command_program._RememberedPrograms(2)
    programs.put(b"a", ("git", "executable"))
    programs.put(b"b", ("make", "executable"))
    assert programs.get(b"a") == ("git", "executable")
    programs.put(b"c", ("shell", "shell"))
    assert programs.get(b"b") is None
    assert programs.get(b"a") == ("git", "executable")
    assert programs.get(b"c") == ("shell", "shell")


def test_the_commands_of_four_open_pages_are_remembered_together():
    """Pages that are read again and again parse nothing twice."""
    assert command_program._REMEMBERED_COMMANDS >= 4 * MAX_COMMAND_EXECUTIONS
