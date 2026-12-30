"""Name the program a reader would call the subject of a recorded shell command.

Nothing here executes or expands anything. Launchers, leading assignments and
navigation are skipped, a pipeline contributes its first program, and a construct
the parser cannot resolve is ``shell`` rather than a guess.
"""

from __future__ import annotations

import hashlib
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

#: What an unresolvable construct is grouped under.
SHELL = "shell"
#: Characters of a program name retained.
MAX_PROGRAM_CHARS = 120
#: Commands whose resolved program is remembered, in one LRU per process: four polled
#: dashboards at a read's bound of 2,000 executions. Past what fits, a poll walking
#: the same order evicts each command before its next use. An entry is a digest and a
#: bounded name, whatever the command's length.
_REMEMBERED_COMMANDS = 8192


#: Launchers in front of the real program, and the options that take a value.
_LAUNCHERS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}),
    "sudo": frozenset(
        {
            "-u",
            "--user",
            "-g",
            "--group",
            "-p",
            "--prompt",
            "-C",
            "--close-from",
            "-D",
            "--chdir",
            "-h",
            "--host",
            "-r",
            "--role",
            "-t",
            "--type",
            "-U",
            "--other-user",
            "-R",
            "--chroot",
        }
    ),
    "doas": frozenset({"-u", "-C"}),
    "command": frozenset(),
    "exec": frozenset({"-a"}),
    "time": frozenset({"-f", "--format", "-o", "--output"}),
    "nohup": frozenset(),
    "nice": frozenset({"-n", "--adjustment"}),
    "stdbuf": frozenset({"-i", "--input", "-o", "--output", "-e", "--error"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "caffeinate": frozenset({"-t", "-w"}),
    "noglob": frozenset(),
    "nocorrect": frozenset(),
    "builtin": frozenset(),
}
#: Builtins that run no program of their own; the next segment is the command's subject.
_SETUP_BUILTINS = frozenset(
    {
        "cd",
        "pushd",
        "popd",
        "export",
        "local",
        "declare",
        "readonly",
        "typeset",
        "unset",
        "set",
        "shopt",
        "umask",
        "alias",
        "unalias",
        "trap",
        "source",
        ".",
    }
)
#: Shell control keywords: a construct rather than one program.
_CONTROL = frozenset(
    {
        "if",
        "then",
        "else",
        "elif",
        "for",
        "while",
        "until",
        "do",
        "done",
        "case",
        "esac",
        "select",
        "function",
        "coproc",
        "fi",
    }
)
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PROGRAM = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._+-]*$")
#: A ``timeout`` duration: bare seconds or a GNU time spec.
_DURATION = re.compile(r"^[0-9]+(?:\.[0-9]+)?[smhd]?$")
#: A name made of an expansion cannot be known without running it.
_EXPANSION = re.compile(r"[$`]")
#: A redirection operator with its descriptor, and the blanks before its target.
#: ``<(`` and ``>(`` are process substitutions, not redirections.
_REDIRECTION = re.compile(r"(?:&>>?|[0-9]*(?:<<<|<<-?|<&|<>|<|>>|>&|>\||>)(?!\())(?:[ \t]|\\\n)*")


@dataclass(frozen=True)
class _Token:
    text: str
    separator: bool = False


def _quoted(command: str, index: int, quote: str, word: list[str]) -> int:
    """Consume a quoted stretch into ``word``; return the index after it."""
    length = len(command)
    index += 1
    while index < length:
        char = command[index]
        if char == quote:
            return index + 1
        if char == "\\" and quote == '"' and index + 1 < length:
            index += 1
            word.append(command[index])
        else:
            word.append(char)
        index += 1
    return index


def _separator(command: str, index: int) -> tuple[str, int] | None:
    """A separator token at ``index`` and the index after it, if there is one."""
    char = command[index]
    if char == "\n":
        return "\n", index + 1
    if char not in "&|;":
        return None
    if command.startswith("&&", index) or command.startswith("||", index):
        return command[index : index + 2], index + 2
    if command.startswith("|&", index):
        return "|&", index + 2
    return char, index + 1


def _redirection(command: str, index: int, *, starts_word: bool) -> int | None:
    """Where the target of a redirection starting at ``index`` begins, if there is one."""
    # Digits are a descriptor only at the start of a word: ``run2>log`` runs ``run2``.
    if command[index] not in ("<>&0123456789" if starts_word else "<>&"):
        return None
    match = _REDIRECTION.match(command, index)
    return match.end() if match is not None else None


def _starts_comment(command: str, index: int) -> bool:
    """Whether the ``#`` at ``index`` starts a word; a first line's ``#!`` names a program."""
    if index == 0:
        return not command.startswith("#!")
    return command[index - 1] in " \t\r\n&|;()"


def _tokenize(command: str) -> list[_Token]:
    """Split a command into words and separators, without its redirections.

    A quoted word keeps its literal text.
    """
    tokens: list[_Token] = []
    word: list[str] = []
    index = 0
    length = len(command)
    redirecting = False

    def flush() -> None:
        nonlocal redirecting
        if word and not redirecting:
            tokens.append(_Token("".join(word)))
        word.clear()
        redirecting = False

    while index < length:
        char = command[index]
        if char in {"'", '"'}:
            index = _quoted(command, index, char, word)
            continue
        if char == "\\" and index + 1 < length:
            # A line continuation joins the words either side of it.
            if command[index + 1] != "\n":
                word.append(command[index + 1])
            index += 2
            continue
        if char == "#" and not word and _starts_comment(command, index):
            end = command.find("\n", index)
            index = length if end < 0 else end
            continue
        if char in {" ", "\t", "\r"}:
            flush()
            index += 1
            continue
        # Before the separators: the ``&`` of ``2>&1`` or ``&>log`` ends no command.
        target = _redirection(command, index, starts_word=not word)
        if target is not None:
            flush()
            redirecting = True
            index = target
            continue
        separator = _separator(command, index)
        if separator is not None:
            flush()
            text, index = separator
            tokens.append(_Token(text, separator=True))
            continue
        if char in {"(", ")", "{", "}"}:
            # Grouping punctuation belongs to the construct around the program.
            flush()
            tokens.append(_Token(char))
            index += 1
            continue
        word.append(char)
        index += 1
    flush()
    return tokens


def _skip_launcher(tokens: Sequence[_Token], start: int) -> int | None:
    """Where the program after a launcher prefix starts, or None if malformed."""
    index = start + 1
    options = _LAUNCHERS[tokens[start].text.lower()]
    while index < len(tokens):
        token = tokens[index]
        if token.separator:
            return None
        text = token.text
        if text == "--":
            return index + 1
        if text.startswith("-") and text != "-":
            index += 2 if text in options else 1
            continue
        launcher = tokens[start].text.lower()
        if (launcher == "env" and _ASSIGNMENT.match(text)) or (
            launcher == "timeout" and _DURATION.match(text)
        ):
            # An environment assignment or a duration is the launcher's, not a program.
            index += 1
            continue
        return index
    return None


def _resolve_program(tokens: Sequence[_Token], index: int) -> str:
    """Walk from ``index`` to the program a reader would name, or the shell group."""
    while index < len(tokens):
        token = tokens[index]
        text = token.text
        if token.separator or text in {")", "}"}:
            index += 1
            continue
        if text in _CONTROL:
            return SHELL
        lowered = text.lower()
        # Navigation and assignment are setup, never the program.
        if _ASSIGNMENT.match(text):
            index += 1
            continue
        if lowered in _SETUP_BUILTINS:
            while index < len(tokens) and not tokens[index].separator:
                index += 1
            continue
        if lowered in _LAUNCHERS:
            next_index = _skip_launcher(tokens, index)
            if next_index is None:
                return SHELL
            # What follows a launcher can itself be another launcher.
            index = next_index
            continue
        if text in {"[", "[[", "test", "eval"}:
            return SHELL
        if _EXPANSION.search(text) or text.startswith("-") or not text:
            return SHELL
        # A path names its executable by its last component.
        name = text.rstrip("/").rsplit("/", 1)[-1].strip()
        if not name or len(name) > MAX_PROGRAM_CHARS or not _PROGRAM.match(name):
            return SHELL
        return name
    return SHELL


class _RememberedPrograms:
    """A bounded LRU from command digests to resolved programs, safe across threads."""

    def __init__(self, capacity: int) -> None:
        self._capacity = capacity
        self._lock = threading.Lock()
        self._programs: OrderedDict[bytes, str] = OrderedDict()

    def get(self, key: bytes) -> str | None:
        with self._lock:
            program = self._programs.get(key)
            if program is not None:
                self._programs.move_to_end(key)
            return program

    def put(self, key: bytes, program: str) -> None:
        with self._lock:
            self._programs[key] = program
            self._programs.move_to_end(key)
            if len(self._programs) > self._capacity:
                self._programs.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._programs.clear()


_PROGRAMS = _RememberedPrograms(_REMEMBERED_COMMANDS)


def parse_program(command: str) -> str:
    """The program a reader would call the subject of ``command``, or ``shell``.

    Remembered, because the dashboard polls the same commands every few seconds and
    tokenizing them again dominated each read.
    """
    # ``surrogatepass`` encodes every string, and distinct strings to distinct bytes.
    key = hashlib.blake2b(command.encode("utf-8", "surrogatepass"), digest_size=16).digest()
    program = _PROGRAMS.get(key)
    if program is None:
        program = _parse_program(command)
        _PROGRAMS.put(key, program)
    return program


def _parse_program(command: str) -> str:
    tokens = _tokenize(command.strip())
    index = 0
    # Optional leading grouping or negation before the subject.
    while (
        index < len(tokens)
        and not tokens[index].separator
        and tokens[index].text in {"!", "(", "{"}
    ):
        index += 1
    return _resolve_program(tokens, index)
