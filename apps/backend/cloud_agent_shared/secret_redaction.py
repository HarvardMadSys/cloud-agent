"""Stateful exact-value redaction before output is truncated or persisted."""

from __future__ import annotations

import json
import re
from bisect import bisect_left
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.event_payloads import TRUNCATION_NOTICE
from cloud_agent_shared.storable_text import MAX_WALK_DEPTH

if TYPE_CHECKING:
    from collections.abc import Mapping


MIN_SECRET_CHARS = 8


@dataclass(frozen=True)
class Masked:
    """Marks a model field as a credential a claim puts into a sandbox.

    The model names the string, or each value of a mapping, in its
    ``secrets()``; a test fails on one it leaves out. ``when`` names a boolean
    field that must be true for the value to be a credential.
    """

    when: str | None = None


MASKED = Masked()

# How many leading characters find a stream's tail that may still grow into a
# marker or pattern; a shorter tail is looked up whole.
_PROBE_CHARS = 8
_MARKER = 1
_PATTERN = 2


def secret_patterns(value: str) -> tuple[str, ...]:
    """Match complete values and substantive multiline fragments, never PEM delimiters."""
    if not value:
        return ()
    lines = (
        line
        for line in value.splitlines()
        if len(line.strip()) >= MIN_SECRET_CHARS
        and not re.fullmatch(r"-----[A-Z0-9 -]+-----", line.strip())
    )
    return tuple(dict.fromkeys((value, *lines)))


def merged_secrets(*sets: Mapping[str, str]) -> dict[str, str]:
    """``sets`` as one, losing no value: a taken name becomes ``NAME@1``, ``NAME@2``, ..."""
    merged: dict[str, str] = {}
    known: set[str] = set()
    for values in sets:
        for name, value in values.items():
            if not value or value in known:
                continue
            key, index = name, 0
            while key in merged:
                index += 1
                key = f"{name}@{index}"
            merged[key] = value
            known.add(value)
    return merged


#: How an encoder that keeps JSON safe in HTML also escapes these.
_HTML_SAFE = str.maketrans({char: f"\\u{ord(char):04x}" for char in "<>&\u2028\u2029"})


def _escaped(text: str) -> set[str]:
    """``text`` as each kind of JSON encoder writes it in a string."""
    unicode = json.dumps(text, ensure_ascii=False)[1:-1]
    return {unicode, json.dumps(text)[1:-1], unicode.translate(_HTML_SAFE)}


def _json_spellings(pattern: str) -> set[str]:
    """How JSON writes ``pattern`` in a string, where that differs from ``pattern``.

    With and without escaping non-ASCII and HTML characters, and each again as
    JSON held in a JSON string. Every spelling holds a backslash.
    """
    once = _escaped(pattern)
    twice = {spelling for form in once for spelling in _escaped(form)}
    return (once | twice) - {pattern}


#: A run of characters every spelling keeps as they are.
_UNESCAPED_RUN = re.compile(r"[ !#-%'-;=?-\[\]-~]+")
#: The shortest such run looked for in place of a pattern and its spellings.
_RUN_CHARS = 4
#: How often a run is found before its forms are looked for in all the text.
_RUN_FINDS = 8
#: The most needles compared with each other; more would cost more than it
#: saves.
_COMPARED_NEEDLES = 256


def _minimal(needles: set[str]) -> tuple[str, ...]:
    """``needles``, longest first, without those holding another of them if few."""
    unique = sorted(needles, key=lambda needle: (-len(needle), needle))
    if len(unique) > _COMPARED_NEEDLES:
        return tuple(unique)
    return tuple(
        needle
        for index, needle in enumerate(unique)
        if not any(other in needle for other in unique[index + 1 :])
    )


def _starts_longer(items: tuple[str, ...], rest: str) -> bool:
    """Whether one of the sorted ``items`` is longer than ``rest`` and starts with it."""
    # The items starting with ``rest`` sort together from where ``rest`` would.
    index = bisect_left(items, rest)
    if index < len(items) and items[index] == rest:
        index += 1
    return index < len(items) and items[index].startswith(rest)


class _Matcher:
    """What one secret set compiles to: built once, then shared read-only.

    One alternation of the markers, longest first, then the patterns, longest
    first: the leftmost longest marker passes through, else the leftmost longest
    pattern is replaced by its marker.
    """

    def __init__(self, mapping: frozenset[tuple[str, str]]) -> None:
        # A spelling that is another pattern keeps that pattern's marker.
        spelled = dict(mapping)
        # Needles that must appear for any pattern to: text with no backslash
        # holds no spelling, so there the patterns themselves. Otherwise a
        # pattern JSON rewrites is looked for by the longest run every spelling
        # keeps, then around each find by its forms.
        raw = {pattern for pattern, _ in mapping}
        unspelled: set[str] = set()
        each: set[str] = set()
        runs: dict[str, set[str]] = {}
        for pattern, marker in sorted(mapping):
            own = set() if _UNESCAPED_RUN.fullmatch(pattern) else _json_spellings(pattern)
            if not own:
                unspelled.add(pattern)
                continue
            for spelling in sorted(own):
                spelled.setdefault(spelling, marker)
            run = max(_UNESCAPED_RUN.findall(pattern), key=len, default="")
            if len(run) >= _RUN_CHARS:
                runs.setdefault(run, set()).update((pattern, *own))
            else:
                each.update((pattern, *own))
        self._spelled = bool(runs or each)
        self._patterns = _minimal(raw)
        self._exact = _minimal(unspelled | each)
        # A needle inside a run is looked for first, so such a run is not
        # needed.
        compared = len(runs) * len(self._exact) <= _COMPARED_NEEDLES**2
        self._runs = tuple(
            (run, tuple(sorted(runs[run], key=lambda form: (-len(form), form))))
            for run in sorted(runs, key=lambda run: (-len(run), run))
            if not (compared and any(needle in run for needle in self._exact))
        )
        # Ties are ordered so a set always builds the same way.
        patterns = sorted(spelled.items(), key=lambda item: (-len(item[0]), item[0]))
        markers = sorted({marker for _, marker in mapping}, key=lambda m: (-len(m), m))
        values = [pattern for pattern, _ in patterns]
        alternatives = [*markers, *values]
        self._regex = re.compile("|".join(map(re.escape, alternatives)))
        self._replacements = dict(patterns) | {marker: marker for marker in markers}
        self._markers = frozenset(markers)
        self._longest = max(map(len, alternatives))
        self._sorted_markers = tuple(sorted(markers))
        self._sorted_values = tuple(sorted(values))
        short: dict[str, int] = {}
        probes: set[str] = set()
        spelling_probes: set[str] = set()
        for kind, items in ((_MARKER, markers), (_PATTERN, values)):
            for item in items:
                for size in range(1, min(_PROBE_CHARS, len(item))):
                    short[item[:size]] = short.get(item[:size], 0) | kind
                if len(item) > _PROBE_CHARS:
                    target = spelling_probes if kind == _PATTERN and item not in raw else probes
                    target.add(item[:_PROBE_CHARS])
        self._short = short
        self._probes = tuple(sorted(probes))
        self._spelling_probes = tuple(sorted(spelling_probes - probes))

    def mask(self, text: str) -> str:
        """Mask complete text."""
        # Nothing to mask, so the text is unchanged.
        if self._spelled and "\\" in text:
            for needle in self._exact:
                if needle in text:
                    return self._regex.sub(self._replacement, text)
            for run, forms in self._runs:
                at, finds = text.find(run), 0
                while at >= 0:
                    for form in forms:
                        if text.find(form, max(0, at - len(form) + len(run)), at + len(form)) >= 0:
                            return self._regex.sub(self._replacement, text)
                    finds += 1
                    if finds == _RUN_FINDS:
                        for form in forms:
                            if form in text:
                                return self._regex.sub(self._replacement, text)
                        break
                    at = text.find(run, at + 1)
            return text
        for pattern in self._patterns:
            if pattern in text:
                return self._regex.sub(self._replacement, text)
        return text

    def _replacement(self, match: re.Match[str]) -> str:
        return self._replacements[match.group()]

    def mask_complete(self, pending: str) -> tuple[str, int]:
        """Mask what may leave a stream now; return it and where the held tail starts.

        Stops at the first position whose rest could still grow into a longer
        marker, or into a longer pattern when no marker starts there.
        """
        held = self._held(pending)
        if not held:
            return self.mask(pending), len(pending)
        return self._masked_until(pending, held)

    def mask_cut(self, text: str) -> str:
        """Mask text that may have been cut short where it ends.

        A tail of ``MIN_SECRET_CHARS`` or more that begins a longer pattern is
        replaced by that value's marker.
        """
        held = [
            (at, kind)
            for at, kind in self._held(text)
            if kind & _PATTERN and len(text) - at >= MIN_SECRET_CHARS
        ]
        if not held:
            return self.mask(text)
        masked, at = self._masked_until(text, held)
        if at == len(text):
            return masked
        rest = text[at:]
        marker = self._replacements.get(rest)
        if marker is None:
            marker = self._replacements[self._sorted_values[bisect_left(self._sorted_values, rest)]]
        return masked + marker

    def _masked_until(self, pending: str, held: list[tuple[int, int]]) -> tuple[str, int]:
        """Mask ``pending`` up to the first ``held`` position the scan reaches, and return both."""
        pieces: list[str] = []
        pos = index = 0
        while True:
            match = self._regex.search(pending, pos)
            start = len(pending) if match is None else match.start()
            while index < len(held) and held[index][0] < pos:
                index += 1
            if index < len(held):
                at, kind = held[index]
                # At ``start`` a longer marker is waited for first; a longer
                # pattern only when the match there is not a marker.
                if at < start or (
                    match is not None
                    and at == start
                    and (kind & _MARKER or match.group() not in self._markers)
                ):
                    pieces.append(pending[pos:at])
                    return "".join(pieces), at
            if match is None:
                pieces.append(pending[pos:])
                return "".join(pieces), len(pending)
            pieces.append(pending[pos:start])
            pieces.append(self._replacements[match.group()])
            pos = match.end()

    def _held(self, pending: str) -> list[tuple[int, int]]:
        """Each position whose rest of ``pending`` begins a longer marker or pattern, in order."""
        end = len(pending)
        low = max(0, end - self._longest + 1)
        probes = self._probes
        if self._spelling_probes and pending.find("\\", low) >= 0:
            probes += self._spelling_probes
        held: list[tuple[int, int]] = []
        for probe in probes:
            at = pending.find(probe, low)
            while at >= 0:
                kind = self._kind(pending[at:])
                if kind:
                    held.append((at, kind))
                at = pending.find(probe, at + 1)
        for at in range(max(low, end - _PROBE_CHARS + 1), end):
            kind = self._short.get(pending[at:], 0)
            if kind:
                held.append((at, kind))
        held.sort()
        return held

    def _kind(self, rest: str) -> int:
        return (_MARKER if _starts_longer(self._sorted_markers, rest) else 0) | (
            _PATTERN if _starts_longer(self._sorted_values, rest) else 0
        )


@lru_cache(maxsize=32)
def _matcher(mapping: frozenset[tuple[str, str]]) -> _Matcher:
    """Compile a secret set once: a runner builds a redactor per preview stream."""
    return _Matcher(mapping)


#: Protocol fields, whose values are kept whole outside text data.
_PROTECTED_KEYS = frozenset(
    {
        "id",
        "job_id",
        "thread_id",
        "binding_id",
        "sandbox_id",
        "host_id",
        "measurement_id",
        "event_type",
        "state",
        "phase",
        "status",
        "sha256",
        "digest",
        "token",
        "owner",
        "credential",
        "runtime",
        "runtime_id",
        "runtime_version",
        "kind",
        "type",
        "schema_version",
        "version",
        "preview_id",
        "native_session_id",
        "model",
        "models",
        "model_alias",
        "model_name",
        "model_allowlist",
        "stage",
        "container_id",
        "base_sha",
    }
)
#: Endings of a key whose string value is an identifier, kept outside text data.
_IDENTIFIER_SUFFIXES = ("_id", "_sha", "_sha256", "_digest", "_token", "_credential")
_TEXT_DATA_KEYS = frozenset(
    {
        "args",
        "arguments",
        "parameters",
        "result",
        "output",
        "input",
        "text",
        "content",
        "data",
        "raw",
        "stdout",
        "stderr",
        "structured_output",
    }
)


class SecretRedactor:
    """Mask known values, including values crossing output chunk boundaries."""

    def __init__(self, secrets: Mapping[str, str]) -> None:
        patterns: dict[str, str] = {}
        for name, value in secrets.items():
            for pattern in secret_patterns(value):
                if pattern:
                    patterns.setdefault(pattern, f"[secret:{name}]")
        self._patterns = sorted(patterns.items(), key=lambda item: -len(item[0]))
        self._pending = ""
        self._matcher = _matcher(frozenset(patterns.items())) if patterns else None

    def text(self, text: str) -> str:
        """Mask complete text, and the start of a value cut by a truncation notice at its end."""
        if self._matcher is None:
            return text
        if text.endswith(TRUNCATION_NOTICE):
            cut = len(text) - len(TRUNCATION_NOTICE)
            return self._matcher.mask_cut(text[:cut]) + self._matcher.mask(text[cut:])
        return self._matcher.mask(text)

    def head(self, text: str, limit: int) -> str:
        """The first ``limit`` characters of the masked text.

        Cutting first could split a value, which no masking then finds.
        """
        return self.text(text)[: max(limit, 0)]

    def tail(self, text: str, limit: int) -> str:
        """The last ``limit`` characters of ``text`` once it is masked, as :meth:`head` cuts."""
        return self.text(text)[-limit:] if limit > 0 else ""

    def feed(self, chunk: str, *, final: bool = False) -> str:
        """Retain any possible trailing secret prefix until more output arrives."""
        if self._matcher is None:
            return chunk
        pending = self._pending + chunk
        if final:
            self._pending = ""
            return self._matcher.mask(pending)
        safe, held = self._matcher.mask_complete(pending)
        self._pending = pending[held:]
        return safe

    def flush(self) -> str:
        """Finish a logical stream without uploading unchecked pending text."""
        return self.feed("", final=True)

    def continued(self, secrets: Mapping[str, str]) -> SecretRedactor:
        """This stream under ``secrets``: the new redactor holds back what this one holds."""
        redactor = SecretRedactor(secrets)
        redactor._pending = self._pending
        return redactor

    def payload(self, value: Any, *, text_data: bool = False) -> Any:
        """Mask text content while preserving protocol control fields and keys.

        A string is masked unless its key names a protocol field or an
        identifier; beneath a text-data key every string is. A value nested past
        what recursion reads is masked iteratively instead.
        """
        if not self._patterns:
            return value
        try:
            return self._masked(value, text_data)
        except RecursionError:
            return self._masked_iteratively(value, text_data)

    def _masked(self, value: Any, data: bool) -> Any:
        if isinstance(value, list):
            return [
                self.text(item) if isinstance(item, str) else self._masked(item, data)
                for item in value
            ]
        if not isinstance(value, dict):
            return value
        return {
            key: (
                self.text(item)
                if isinstance(item, str)
                and (
                    data or (key not in _PROTECTED_KEYS and not key.endswith(_IDENTIFIER_SUFFIXES))
                )
                else item
                if key in _PROTECTED_KEYS and not data
                else self._masked(item, data or key in _TEXT_DATA_KEYS)
            )
            for key, item in value.items()
        }

    def _masked_iteratively(self, value: Any, text_data: bool) -> Any:
        """:meth:`_masked`'s copy, made with a stack; ValueError past :data:`MAX_WALK_DEPTH`."""
        pending: list[tuple[Any, dict[Any, Any] | list[Any], bool, int]] = []

        def masked(item: Any, text_data: bool, depth: int) -> Any:
            copy: dict[Any, Any] | list[Any]
            if isinstance(item, list):
                copy = []
            elif isinstance(item, dict):
                copy = {}
            else:
                return item
            if depth > MAX_WALK_DEPTH:
                raise ValueError(f"a JSON value nested deeper than {MAX_WALK_DEPTH} levels")
            pending.append((item, copy, text_data, depth))
            return copy

        result = masked(value, text_data, 1)
        while pending:
            source, copy, data, depth = pending.pop()
            if isinstance(copy, list):
                copy.extend(
                    self.text(item) if isinstance(item, str) else masked(item, data, depth + 1)
                    for item in source
                )
                continue
            for key, item in source.items():
                if isinstance(item, str) and (
                    data or (key not in _PROTECTED_KEYS and not key.endswith(_IDENTIFIER_SUFFIXES))
                ):
                    copy[key] = self.text(item)
                elif key in _PROTECTED_KEYS and not data:
                    copy[key] = item
                else:
                    copy[key] = masked(item, data or key in _TEXT_DATA_KEYS, depth + 1)
        return result
