"""SecretRedactor masks each secret in the forms JSON escaping gives it.

A secret holding a quote, a backslash, a control character, a non-ASCII
character or a character HTML-safe JSON escapes is masked in each spelling
JSON encoders give it, and in JSON text that is itself held in a JSON string.
The start of a value just before the truncation notice is masked once it is
long enough. Secrets JSON writes as they are mask exactly as before.
"""

from __future__ import annotations

import json
import random
import string
from typing import Any

import pytest
from tests.unit.test_launch_secret_masking import _control, _Plane
from tests.unit.test_secret_redaction import _OriginalRedactor

from cloud_agent_host.runtimes import ClaudeCodeRuntime, NormalizedEvent
from cloud_agent_host.runtimes.codex.session import _codex_raw_row
from cloud_agent_shared.event_payloads import TRUNCATION_NOTICE
from cloud_agent_shared.secret_redaction import MIN_SECRET_CHARS, SecretRedactor, secret_patterns

#: A quote, a backslash, a control character and a non-ASCII character.
MIXED = 'q"uote\\slash\x01ctl-é-' + "0123456789" * 2
#: Each of its characters is one some JSON encoder escapes.
SPARSE = 'é"ü\\ö\x02ß"ñ\\ç\x1f'
SECRETS = {"MIXED": MIXED, "SPARSE": SPARSE}
#: Characters an HTML-safe encoder escapes, among others.
HTML = "key<a>&b\u2028c-" + "0123456789"
HTML_SAFE = {
    "<": "\\u003c",
    ">": "\\u003e",
    "&": "\\u0026",
    "\u2028": "\\u2028",
    "\u2029": "\\u2029",
}


def _encodings(value: str) -> set[str]:
    """``value`` as JSON encoders write it in a string."""
    unicode = json.dumps(value, ensure_ascii=False)[1:-1]
    html_safe = "".join(HTML_SAFE.get(char, char) for char in unicode)
    return {unicode, json.dumps(value)[1:-1], html_safe}


def _spellings(value: str) -> set[str]:
    """``value``, as JSON writes it, and as JSON writes that again."""
    once = _encodings(value)
    return {value} | once | {twice for form in once for twice in _encodings(form)}


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for key, item in value.items() for s in (key, *_strings(item))]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    return []


def _stored(*events: NormalizedEvent) -> list[dict[str, Any]]:
    """The payloads a real worker client uploads for ``events``, under ``SECRETS``."""
    plane = _Plane()
    control = _control(plane, SECRETS)
    try:
        for event in events:
            control.append_event(event)
        control.flush()
    finally:
        control.close()
    return [event["payload"] for event in plane.events]


def _assert_masked(payload: dict[str, Any], *names: str) -> None:
    strings = _strings(payload)
    for name in names:
        assert any(f"[secret:{name}]" in s for s in strings), (name, payload)
    for spelling in set().union(*map(_spellings, SECRETS.values())):
        assert not any(spelling in s for s in strings), (spelling, payload)


@pytest.mark.parametrize("ascii_only", [False, True])
def test_escaped_spellings_are_masked_in_event_text(ascii_only: bool) -> None:
    lines = (
        json.dumps(
            {"type": "novel_kind", "detail": MIXED, "more": SPARSE}, ensure_ascii=ascii_only
        ),
        json.dumps([MIXED, SPARSE], ensure_ascii=ascii_only),
    )
    events = [ClaudeCodeRuntime().parse_event(line) for line in lines]
    assert [event.event_type for event in events if event] == ["raw", "raw"]
    for payload in _stored(*filter(None, events)):
        _assert_masked(payload, "MIXED", "SPARSE")


@pytest.mark.parametrize("ascii_only", [False, True])
def test_spellings_escaped_twice_are_masked_in_event_text(ascii_only: bool) -> None:
    # A command's output that is itself JSON, as a secret's file may be.
    output = json.dumps({"password": MIXED, "pin": SPARSE}, ensure_ascii=ascii_only)
    notification = {"method": "item/novel", "params": {"text": MIXED, "output": output}}
    row = _codex_raw_row(notification, json.dumps(notification, ensure_ascii=ascii_only))
    # The runner rebuilds each streamed event before it appends it.
    (payload,) = _stored(NormalizedEvent(row.event_type, row.payload))
    assert payload["protocol"] == "codex-app-server"
    _assert_masked(payload, "MIXED", "SPARSE")


def test_escaped_spellings_are_masked_in_a_bounded_payload() -> None:
    content = f"{MIXED} {json.dumps({'pin': SPARSE})} " + "x" * (300 * 1024)
    event = NormalizedEvent("tool_use", {"name": "Write", "input": {"content": content}})
    assert event.payload["truncated"] is True
    assert event.payload["input"].endswith(TRUNCATION_NOTICE)
    (payload,) = _stored(event)
    _assert_masked(payload, "MIXED", "SPARSE")


def test_escaped_spellings_are_masked_across_stream_chunks() -> None:
    # A tool's input can stream as JSON text.
    text = json.dumps({"command": f"echo {MIXED} {SPARSE}"})
    redactor = SecretRedactor(SECRETS)
    masked = "".join(redactor.feed(text[i : i + 5]) for i in range(0, len(text), 5))
    assert masked + redactor.flush() == json.dumps(
        {"command": "echo [secret:MIXED] [secret:SPARSE]"}
    )


def test_the_start_of_a_value_before_the_truncation_notice_is_masked() -> None:
    token = "cut-" + "0123456789" * 3
    size = 300 * 1024

    def event(at: int) -> NormalizedEvent:
        content = "x" * at + token + "y" * (size - at)
        return NormalizedEvent("tool_use", {"name": "Write", "input": {"content": content}})

    # ASCII is written as it is, so where the cut falls depends on the size alone.
    kept = len(event(0).payload["input"]) - len(TRUNCATION_NOTICE)
    start = len('{"content": "')
    cut = event(kept - start - 12)
    assert cut.payload["input"].removesuffix(TRUNCATION_NOTICE).endswith(token[:12])

    plane = _Plane()
    control = _control(plane, {"TOKEN": token})
    try:
        control.append_event(cut)
        control.flush()
    finally:
        control.close()
    preview = plane.events[0]["payload"]["input"]
    assert preview.endswith("x[secret:TOKEN]" + TRUNCATION_NOTICE)
    assert token[:MIN_SECRET_CHARS] not in preview


def test_value_starts_before_the_truncation_notice_are_masked() -> None:
    redactor = SecretRedactor(
        SECRETS | {"TOKEN": "tok-" + "0123456789" * 2, "SHORT": "tok-01234567"}
    )
    escaped = json.dumps(MIXED)[1:-1]
    for kept in (escaped[:MIN_SECRET_CHARS], escaped[:-1], "tok-0123456"):
        masked = redactor.text(f"a {MIXED} b {kept}{TRUNCATION_NOTICE}")
        assert masked.startswith("a [secret:MIXED] b [secret:")
        assert masked.endswith(f"]{TRUNCATION_NOTICE}")
        assert kept not in masked
    # A whole value there keeps its own marker; other text there and a
    # marker are left as they are.
    assert redactor.text(f"c tok-01234567{TRUNCATION_NOTICE}") == (
        f"c [secret:SHORT]{TRUNCATION_NOTICE}"
    )
    assert redactor.text(f"plain words{TRUNCATION_NOTICE}") == f"plain words{TRUNCATION_NOTICE}"
    # Fewer than MIN_SECRET_CHARS characters are not taken for a value.
    assert redactor.text(f"see tok-{TRUNCATION_NOTICE}") == f"see tok-{TRUNCATION_NOTICE}"
    assert (
        redactor.text(f"b [secret:TOKE{TRUNCATION_NOTICE}") == f"b [secret:TOKE{TRUNCATION_NOTICE}"
    )


def test_values_json_writes_unchanged_mask_as_before() -> None:
    rng = random.Random(1367)
    alphabet = string.ascii_letters + string.digits + "-_.~+/="
    atoms = ("\\", '"', "\\n", '\\"', "\\\\", "\\u00e9", "é", "\n", "{", "}", ":", " ", "word")
    for _ in range(300):
        secrets = {
            name: "".join(rng.choices(alphabet, k=rng.randint(MIN_SECRET_CHARS, 40)))
            for name in rng.sample(("A", "B", "TOKEN", "KEY@1"), rng.randint(1, 4))
        }
        values = list(secrets.values())
        parts: list[str] = []
        for _ in range(rng.randint(0, 30)):
            value = rng.choice(values)
            cut = rng.randint(0, len(value))
            parts.append(rng.choice((value, value, value[:cut], value[cut:], rng.choice(atoms))))
        text = "".join(parts)
        redactor, original = SecretRedactor(secrets), _OriginalRedactor(secrets)
        for form in (text, json.dumps(text), json.dumps({"t": text}, ensure_ascii=False)):
            assert redactor.text(form) == original.text(form), (secrets, form)


@pytest.mark.parametrize(
    "spelling",
    [
        "key\\u003ca\\u003e\\u0026b\\u2028c-0123456789",
        "key\\\\u003ca\\\\u003e\\\\u0026b\\\\u2028c-0123456789",
        "key\\u003ca\\u003e\\u0026b\\\\u2028c-0123456789",
    ],
)
def test_html_safe_escaped_spellings_are_masked(spelling: str) -> None:
    # As an HTML-safe encoder writes the secret: once, twice, and over an
    # encoding that escapes non-ASCII.
    text = f'{{"out": "{spelling}"}}'
    assert SecretRedactor({"HTML": HTML}).text(text) == '{"out": "[secret:HTML]"}'
    redactor = SecretRedactor({"HTML": HTML})
    streamed = "".join(redactor.feed(text[i : i + 3]) for i in range(0, len(text), 3))
    assert streamed + redactor.flush() == '{"out": "[secret:HTML]"}'


def test_mixed_sets_mask_text_without_escaped_spellings_as_before() -> None:
    rng = random.Random(1368)
    plain = string.ascii_letters + string.digits + "-_.~+/="
    atoms = ("\\", '"', "\\n", "é", "\n", "<", "&", "{", "}", ":", " ", "word")
    compared = 0
    for _ in range(300):
        secrets = {
            name: "".join(
                rng.choices(rng.choice((plain, plain + '"\\é<&\n')), k=rng.randint(8, 30))
            )
            for name in rng.sample(("A", "B", "TOKEN", "KEY@1"), rng.randint(2, 4))
        }
        patterns = {pattern for value in secrets.values() for pattern in secret_patterns(value)}
        escaped = set().union(*map(_spellings, patterns)) - patterns
        values = list(secrets.values())
        parts: list[str] = []
        for _ in range(rng.randint(0, 30)):
            value = rng.choice(values)
            cut = rng.randint(0, len(value))
            parts.append(rng.choice((value, value[:cut], value[cut:], rng.choice(atoms))))
        text = "".join(parts)
        if any(spelling in text for spelling in escaped):
            continue
        compared += 1
        redactor, original = SecretRedactor(secrets), _OriginalRedactor(secrets)
        assert redactor.text(text) == original.text(text), (secrets, text)
    assert compared > 200
