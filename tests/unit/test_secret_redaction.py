"""SecretRedactor masks exactly what the per-character scan it replaced did (#751).

That scan became one compiled alternation, plus a search for the stream tail
that must be held back. The implementation it replaced is kept below, verbatim
apart from its name, as the oracle. Seeded random secret sets and texts —
overlapping and prefix-sharing values, values holding markers or marker
fragments, multi-line PEM-like keys, random chunkings — must give the same
``text()``, the same output and held-back text from every ``feed()``, and the
same ``flush()``.

``payload()`` walks a JSON value recursively, and one nested past the frames
that walk gets with a stack of its own, since a worker chooses how deep what it
reports nests. The recursive walk it had is kept the same way, and seeded
random payloads holding secrets at many depths and in every position -- keys,
values, list items, protocol fields and identifiers, text data, scalars and
tuples beside them -- must be masked exactly as it masked them, by either walk.

``head()`` and ``tail()`` cut text only once it is masked: a cut made first
kept the start or the end of a value it split, which no masking finds.
"""

from __future__ import annotations

import itertools
import random
import string
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_shared.event_payloads import TRUNCATION_NOTICE
from cloud_agent_shared.secret_redaction import SecretRedactor, secret_patterns

if TYPE_CHECKING:
    from collections.abc import Mapping


class _OriginalRedactor:
    """``SecretRedactor`` before #751, verbatim apart from its name: the oracle."""

    def __init__(self, secrets: Mapping[str, str]) -> None:
        patterns: dict[str, str] = {}
        for name, value in secrets.items():
            for pattern in secret_patterns(value):
                if pattern:
                    patterns.setdefault(pattern, f"[secret:{name}]")
        self._patterns = sorted(patterns.items(), key=lambda item: -len(item[0]))
        self._pending = ""
        self._markers = sorted(set(patterns.values()), key=len, reverse=True)

    def text(self, text: str) -> str:
        """Mask complete text without rescanning replacement markers."""
        if not self._patterns:
            return text
        result: list[str] = []
        pos = 0
        while pos < len(text):
            marker = next((m for m in self._markers if text.startswith(m, pos)), None)
            if marker:
                result.append(marker)
                pos += len(marker)
                continue
            match = next(
                ((p, marker) for p, marker in self._patterns if text.startswith(p, pos)), None
            )
            if match is None:
                result.append(text[pos])
                pos += 1
            else:
                result.append(match[1])
                pos += len(match[0])
        return "".join(result)

    def feed(self, chunk: str, *, final: bool = False) -> str:
        """Retain any possible trailing secret prefix until more output arrives."""
        if not self._patterns:
            return chunk
        self._pending += chunk
        result: list[str] = []
        pos = 0
        while pos < len(self._pending):
            remaining = len(self._pending) - pos
            if not final and any(
                len(m) > remaining and m.startswith(self._pending[pos:]) for m in self._markers
            ):
                break
            marker = next((m for m in self._markers if self._pending.startswith(m, pos)), None)
            if marker:
                result.append(marker)
                pos += len(marker)
                continue
            if not final and any(
                len(p) > remaining and p.startswith(self._pending[pos:]) for p, _ in self._patterns
            ):
                break
            match = next(
                ((p, marker) for p, marker in self._patterns if self._pending.startswith(p, pos)),
                None,
            )
            if match is None:
                result.append(self._pending[pos])
                pos += 1
            else:
                result.append(match[1])
                pos += len(match[0])
        self._pending = self._pending[pos:]
        return "".join(result)

    def flush(self) -> str:
        """Finish a logical stream without uploading unchecked pending text."""
        return self.feed("", final=True)


# Names whose markers share prefixes: "[secret:A]" begins "[secret:A]B]".
NAMES = ("A", "B", "AB", "A]B", "TOKEN", "KEY@previous")
# Pieces that recombine into values, fragments of values and near misses.
ATOMS = ("a", "b", "ab", "ba", "aab", "[", "]", ":", "secret", "[secret:", "A]", "\n", " ", "é")
BASE64 = string.ascii_letters + string.digits + "+/"
# Assembled so that no credential scanner reads this file as holding a key.
KEY_KIND = "TEST " + "KEY"


def _pem(rng: random.Random, alphabet: str, lines: int, width: tuple[int, int]) -> str:
    body = ["".join(rng.choices(alphabet, k=rng.randint(*width))) for _ in range(lines)]
    newline = rng.choice(("\n", "\r\n"))
    return newline.join([f"-----BEGIN {KEY_KIND}-----", *body, f"-----END {KEY_KIND}-----"])


def _value(rng: random.Random) -> str:
    roll = rng.random()
    if roll < 0.15:
        # A value that starts with, or is, another secret's marker.
        return f"[secret:{rng.choice(NAMES)}]" + "".join(rng.choices("ab]", k=rng.randint(0, 3)))
    if roll < 0.3:
        # Lines under eight characters, and the delimiters, are not patterns.
        return _pem(rng, "abAB12", rng.randint(1, 4), (3, 14))
    if roll < 0.4:
        # Longer than the probe, so a held tail is found by its first characters.
        return "".join(rng.choices("abc", k=rng.randint(9, 30)))
    if roll < 0.5:
        # Periodic, so those first characters recur overlapping themselves.
        return rng.choice(("a", "ab", "aab")) * rng.randint(3, 8) + rng.choice(("", "b", "-x"))
    return "".join(rng.choices(ATOMS, k=rng.randint(1, 6)))


def _secrets(rng: random.Random) -> dict[str, str]:
    return {rng.choice(NAMES): _value(rng) for _ in range(rng.randint(0, 5))}


def _text(rng: random.Random, secrets: Mapping[str, str], pieces: int) -> str:
    values = [pattern for value in secrets.values() for pattern in secret_patterns(value)]
    markers = [f"[secret:{name}]" for name in secrets]
    parts: list[str] = []
    for _ in range(rng.randint(0, pieces)):
        roll = rng.random()
        if roll < 0.3 and values:
            value = rng.choice(values)
            start, end = sorted((rng.randint(0, len(value)), rng.randint(0, len(value))))
            parts.append(rng.choice((value, value, value[:end], value[start:], value[start:end])))
        elif roll < 0.45 and markers:
            marker = rng.choice(markers)
            cut = rng.randint(0, len(marker))
            parts.append(rng.choice((marker, marker[:cut], marker[cut:])))
        else:
            parts.append(rng.choice(ATOMS))
    return "".join(parts)


def _assert_same_text(secrets: Mapping[str, str], text: str) -> None:
    expected = _OriginalRedactor(secrets).text(text)
    assert SecretRedactor(secrets).text(text) == expected, (secrets, text)


def _assert_same_stream(
    secrets: Mapping[str, str], chunks: list[tuple[str, bool]], *, flush: bool = True
) -> None:
    redactor, original = SecretRedactor(secrets), _OriginalRedactor(secrets)
    for step, (chunk, final) in enumerate(chunks):
        context = (secrets, chunks[: step + 1])
        assert redactor.feed(chunk, final=final) == original.feed(chunk, final=final), context
        assert redactor._pending == original._pending, context
    if flush:
        assert redactor.flush() == original.flush(), (secrets, chunks)
        assert redactor._pending == original._pending == ""


def _chunks(rng: random.Random, text: str, sizes: tuple[int, ...]) -> list[tuple[str, bool]]:
    chunks: list[tuple[str, bool]] = []
    pos = 0
    while pos < len(text) or rng.random() < 0.1:
        size = rng.choice(sizes)
        chunks.append((text[pos : pos + size], rng.random() < 0.05))
        pos += size
    return chunks


@pytest.mark.parametrize("seed", range(3))
def test_random_texts_and_streams_mask_exactly_as_the_original_scan(seed: int) -> None:
    rng = random.Random(seed)
    for _ in range(100):
        secrets = _secrets(rng)
        for _ in range(5):
            text = _text(rng, secrets, 25)
            _assert_same_text(secrets, text)
            _assert_same_stream(secrets, _chunks(rng, text, (0, 1, 1, 2, 3, 5, 8, 13, 40, 200)))


def test_long_output_with_keys_masks_exactly_as_the_original_scan() -> None:
    # Keys of realistic width, so most of a chunk lies before the held-back
    # tail and the tail itself can be a long prefix of a key or of one line.
    rng = random.Random(751)
    for _ in range(8):
        secrets = {
            "DEPLOY_KEY": _pem(rng, BASE64, rng.randint(2, 6), (64, 64)),
            "TOKEN": "".join(rng.choices(BASE64, k=40)),
            "AB": "".join(rng.choices("ab", k=12)),
        }
        text = _text(rng, secrets, 400)
        _assert_same_text(secrets, text)
        for sizes in ((1, 7, 64, 300), (512, 1024, 4096)):
            _assert_same_stream(secrets, _chunks(rng, text, sizes))


def test_every_short_token_sequence_masks_exactly_as_the_original_scan() -> None:
    # Values that overlap, share a prefix, start with a marker, end with the
    # start of one, and start inside the longer of two markers sharing a start.
    secrets = {
        "A": "abab",
        "B": "ababab-long",
        "A]B": "[secret:A]ab",
        "AB": "b[secret:",
        "T": "B]ab",
    }
    tokens = ("a", "b", "ab", "-long", "[secret:", "A]", "A]B]", "[secret:A]", "B]")
    for size in range(5):
        for parts in itertools.product(tokens, repeat=size):
            text = "".join(parts)
            _assert_same_text(secrets, text)
            if size > 3:
                continue
            for cut in range(len(text) + 1):
                _assert_same_stream(secrets, [(text[:cut], False), (text[cut:], False)])


def test_a_longer_marker_is_waited_for_even_where_a_shorter_one_matches() -> None:
    secrets = {"A": "alpha-secret-1", "A]B": "bravo-secret-2"}
    redactor = SecretRedactor(secrets)
    assert redactor.feed("x [secret:A]B") == "x "
    assert redactor.feed("]") == "[secret:A]B]"
    redactor = SecretRedactor(secrets)
    assert redactor.feed("x [secret:A]B") == "x "
    assert redactor.feed("!") == "[secret:A]B!"
    _assert_same_stream(secrets, [("x [secret:A]B", False), ("]", False)])
    _assert_same_stream(secrets, [("x [secret:A]B", False), ("!", False)])


def test_a_marker_passes_through_where_a_longer_pattern_could_still_start() -> None:
    # A marker is never rescanned, so a value that starts with one is never
    # matched at that position, and nothing is held waiting for it.
    secrets = {"A": "alpha-secret-1", "B": "[secret:A]-and-more"}
    redactor = SecretRedactor(secrets)
    assert redactor.feed("[secret:A]-and") == "[secret:A]-and"
    assert redactor._pending == ""
    assert redactor.text("[secret:A]-and-more") == "[secret:A]-and-more"
    _assert_same_stream(secrets, [("[secret:A]-and", False), ("-more", False)])


def test_a_longer_pattern_is_waited_for_even_where_a_shorter_one_matches() -> None:
    secrets = {"A": "secret-one", "B": "secret-one-extended"}
    redactor = SecretRedactor(secrets)
    assert redactor.feed("x secret-one-ext") == "x "
    assert redactor.feed("ended!") == "[secret:B]!"
    redactor = SecretRedactor(secrets)
    assert redactor.feed("x secret-one-ext") == "x "
    assert redactor.feed("!") == "[secret:A]-ext!"
    _assert_same_stream(secrets, [("x secret-one-ext", False), ("ended!", False)])
    _assert_same_stream(secrets, [("x secret-one-ext", False), ("!", False)])


def test_a_possible_start_inside_a_masked_value_is_not_held() -> None:
    # "secret" inside the first value begins the second, but the scan never
    # reaches it: it is inside the span the first value replaced.
    secrets = {"A": "first-secret", "B": "secret-tail-long"}
    redactor = SecretRedactor(secrets)
    assert redactor.feed("first-secret") == "[secret:A]"
    assert redactor._pending == ""
    _assert_same_stream(secrets, [("first-secret", False)], flush=False)


def test_empty_input_and_an_empty_secret_set() -> None:
    for secrets in ({}, {"EMPTY": ""}, {"A": "alpha-secret-1"}):
        redactor = SecretRedactor(secrets)
        assert redactor.text("") == ""
        assert redactor.feed("") == ""
        assert redactor.feed("", final=True) == ""
        assert redactor.flush() == ""
        _assert_same_stream(secrets, [("", False), ("", True), ("", False)])
    plain = SecretRedactor({})
    assert plain.text("value: alpha-secret-1") == "value: alpha-secret-1"
    assert plain.feed("[secret:") == "[secret:"
    # Nothing can be masked, so the value is not copied.
    value = {"text": "alpha-secret-1", "nested": ["[secret:A]"]}
    assert plain.payload(value) is value


#: A value no other text in these tests holds any twelve characters of.
STRADDLED = "key-" + string.ascii_letters + string.digits


def held_pieces(text: str, value: str = STRADDLED, size: int = 12) -> list[str]:
    """Each ``size``-character piece of ``value`` that ``text`` holds."""
    pieces = (value[at : at + size] for at in range(len(value) - size + 1))
    return [piece for piece in pieces if piece in text]


@pytest.mark.parametrize(
    "value",
    [
        STRADDLED,
        # A key of several lines, masked whole as any value is.
        "-----BEGIN KEY-----\n"
        + string.ascii_letters
        + "\n"
        + string.digits * 3
        + "\n-----END KEY-----",
    ],
)
def test_a_head_or_tail_keeps_no_piece_of_a_value_its_cut_falls_in(value: str) -> None:
    """A slice through a value keeps a piece of it; ``head`` and ``tail`` keep none.

    Each cut falls inside the value as the text holds it. Past the plain text
    around it, what either keeps is a piece of the value's marker, which holds
    its name and none of it.
    """
    redactor = SecretRedactor({"API_KEY": value})
    before, after = "a" * 100, "b" * 100
    text = before + value + after
    masked = redactor.text(text)
    assert masked == before + "[secret:API_KEY]" + after
    for inside in range(1, len(value)):
        cut = len(before) + inside
        head, tail = redactor.head(text, cut), redactor.tail(text, len(text) - cut)
        assert head == masked[:cut]
        assert tail == masked[max(len(masked) - (len(text) - cut), 0) :]
        assert held_pieces(head, value) == held_pieces(tail, value) == []
        if inside >= 12:
            assert held_pieces(text[:cut], value)
        if len(value) - inside >= 12:
            assert held_pieces(text[cut:], value)


@pytest.mark.parametrize("limit", [-1, 0, 40])
def test_a_head_or_tail_of_text_holding_no_value_is_a_slice(limit: int) -> None:
    """Nothing to mask, the cut is the slice it replaced; a limit of zero or less keeps nothing."""
    text = "plain output, with nothing to mask"
    for redactor in (SecretRedactor({}), SecretRedactor({"API_KEY": STRADDLED})):
        assert redactor.head(text, limit) == (text[:limit] if limit > 0 else "")
        assert redactor.tail(text, limit) == (text[-limit:] if limit > 0 else "")


def test_a_head_masks_the_start_of_a_value_an_earlier_cut_left() -> None:
    """Text bounded before it reached the redactor ends with the notice, as ``text()`` reads it."""
    redactor = SecretRedactor({"API_KEY": STRADDLED})
    bounded = "x" * 50 + STRADDLED[:30] + TRUNCATION_NOTICE
    assert redactor.head(bounded, 80) == "x" * 50 + "[secret:API_KEY]" + TRUNCATION_NOTICE[:14]
    assert held_pieces(redactor.tail(bounded, 1000)) == []


class _RecursiveRedactor(SecretRedactor):
    """``SecretRedactor`` whose ``payload`` is the recursive walk, verbatim: the oracle."""

    def payload(self, value: Any, *, text_data: bool = False) -> Any:
        """Mask text content while preserving protocol control fields."""
        if not self._patterns:
            # Nothing can be masked, so the value is returned as it is.
            return value
        if isinstance(value, list):
            return [
                self.text(item)
                if isinstance(item, str)
                else self.payload(item, text_data=text_data)
                for item in value
            ]
        if not isinstance(value, dict):
            return value
        protected = {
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
        return {
            key: (
                self.text(item)
                if isinstance(item, str)
                and (
                    text_data
                    or (
                        key not in protected
                        and not key.endswith(
                            ("_id", "_sha", "_sha256", "_digest", "_token", "_credential")
                        )
                    )
                )
                else item
                if key in protected and not text_data
                else self.payload(
                    item,
                    text_data=text_data
                    or key
                    in {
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
                    },
                )
            )
            for key, item in value.items()
        }


#: Keys of every kind ``payload`` tells apart: protocol fields, identifiers by
#: their endings, text-data keys and ordinary keys.
PAYLOAD_KEYS = (
    "id",
    "token",
    "status",
    "type",
    "model",
    "base_sha",
    "session_id",
    "head_sha",
    "api_token",
    "input",
    "content",
    "args",
    "stdout",
    "result",
    "detail",
    "message",
    "query",
    "x",
)


def _payload(rng: random.Random, secrets: Mapping[str, str], depth: int = 0) -> Any:
    """A JSON value holding secrets, their fragments and markers in every position."""
    roll = rng.random()
    if depth < 8 and roll < 0.3:
        # Some keys hold a secret themselves: keys are never masked.
        keys = [*PAYLOAD_KEYS, _text(rng, secrets, 2), _text(rng, secrets, 2)]
        return {
            rng.choice(keys): _payload(rng, secrets, depth + 1) for _ in range(rng.randint(0, 5))
        }
    if depth < 8 and roll < 0.5:
        return [_payload(rng, secrets, depth + 1) for _ in range(rng.randint(0, 4))]
    if roll < 0.85:
        return _text(rng, secrets, 6)
    return rng.choice((None, True, False, 0, 17, -2.5, ("tuple", _text(rng, secrets, 2))))


@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("walk", ["payload", "own-stack"])
def test_random_payloads_mask_exactly_as_the_recursive_walk(seed: int, walk: str) -> None:
    rng = random.Random(seed)
    for _ in range(60):
        secrets = _secrets(rng)
        redactor, original = SecretRedactor(secrets), _RecursiveRedactor(secrets)
        masked = redactor.payload if walk == "payload" else redactor._masked_iteratively
        for _ in range(25):
            value = _payload(rng, secrets)
            text_data = rng.random() < 0.2
            # The repr tells a tuple from a list and one key order from
            # another, which equality alone does not.
            assert repr(masked(value, text_data=text_data)) == repr(
                original.payload(value, text_data=text_data)
            ), (secrets, value, text_data)


def test_a_protocol_fields_value_is_kept_whole_as_before() -> None:
    secret = "alpha-secret-1"
    value = {"state": {"text": secret}, "items": [{"text": secret}], "run_id": secret}
    for redactor in (SecretRedactor({"A": secret}), _RecursiveRedactor({"A": secret})):
        masked = redactor.payload(value)
        assert masked["state"] is value["state"]
        assert masked["run_id"] is value["run_id"]
        assert masked["items"] == [{"text": "[secret:A]"}]
        assert masked["items"] is not value["items"]


@pytest.mark.parametrize("walk", ["payload", "own-stack"])
def test_a_tools_structured_result_is_masked_under_every_key(walk: str) -> None:
    """Its keys are the tool's own, so none of them names a protocol field."""
    secret = "alpha-secret-1"
    result = {
        "token": secret,
        "access_token": f"Bearer {secret}",
        "owner": {"note": secret},
        "items": [{"id": secret}],
        "exitCode": 0,
    }
    redactor = SecretRedactor({"A": secret})
    masked = redactor.payload if walk == "payload" else redactor._masked_iteratively

    assert masked({"tool_use_id": "call-1", "structured_output": result}, text_data=False) == {
        "tool_use_id": "call-1",
        "structured_output": {
            "token": "[secret:A]",
            "access_token": "Bearer [secret:A]",
            "owner": {"note": "[secret:A]"},
            "items": [{"id": "[secret:A]"}],
            "exitCode": 0,
        },
    }


def test_a_payload_that_contains_itself_is_refused_rather_than_walked_forever() -> None:
    secret = "alpha-secret-1"
    cyclic: list[Any] = [secret]
    cyclic.append({"nested": cyclic})

    with pytest.raises(ValueError, match="nested deeper than"):
        SecretRedactor({"A": secret}).payload(cyclic)


def test_a_payload_nested_far_past_the_recursion_limit_is_masked() -> None:
    secret = "alpha-secret-1"
    depth = 5_000
    value: Any = {"detail": f"saw {secret}", "status": secret}
    for level in range(depth):
        value = [value, secret] if level % 2 else {"nested": value, "job_id": secret}

    masked = SecretRedactor({"A": secret}).payload(value)

    for level in reversed(range(depth)):
        if level % 2:
            assert masked[1] == "[secret:A]"
            masked = masked[0]
        else:
            # An identifier's value is kept, as it is at the top.
            assert masked["job_id"] == secret
            masked = masked["nested"]
    assert masked == {"detail": "saw [secret:A]", "status": secret}
