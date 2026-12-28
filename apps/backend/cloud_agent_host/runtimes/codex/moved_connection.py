"""A Codex chat that goes on with another model connection.

Codex 0.174.0 keeps what a provider encrypted for itself and sends it with every request: the
reasoning of each answer, and the summary of a chat that a ChatGPT sign-in or Azure shortened.
Another organization cannot read it, and OpenAI refuses the whole request with
``invalid_encrypted_content``, at every message. Codex does not recover from that.

Each member's Codex home names the connection that its history belongs to. A launch on another
one takes the encrypted parts out of the history files before the CLI starts, so every kind of
move meets the same step, and a chat that stays sends what it always sent. A launch that only
makes a fork is on the connection of the turn forked from, which the chat may have left: it calls
no model and changes nothing. Its process then serves no turn (:meth:`CodexAppServerSession.reserve`).

What a launch cannot see is a move behind one connection: another ChatGPT account, or a gateway
that changed its organization. The provider's refusal shows that. The session then has the home
name no connection (:func:`refused_argv`), and the next launch cleans it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent_host.drivers import DriverError
from cloud_agent_host.member_setup.member_preparation import MemberStep

if TYPE_CHECKING:
    from cloud_agent_host.resident_transport import ResidentLaunch

#: In the Codex home, so that a Fork, a checkpoint and a move to another host carry it. It holds
#: ``ResidentLaunch.inference_source``: the connection, at the revision of its key.
_CONNECTION_FILE = ".cloud-agent-model-connection"
#: Also there: the history files that could not be cleaned for that connection, each with its size
#: at the first try. What was added since is the connection's own, and a new try leaves it alone.
_UNCLEANED_FILE = ".cloud-agent-uncleaned-history"
#: What the home names after a refusal. No connection has this name.
_UNREADABLE = "unreadable"
#: What the cleaning of a long history may take of the CLI's start.
_CLEANING_TIMEOUT_S = 60

#: What the owner reads when the provider refused the history of a chat that seemed not to move.
REFUSED_TEXT = (
    "The model provider cannot read the encrypted reasoning that this chat holds from before, "
    "which happens after a change of account. It is taken out at your next message: send your "
    "message again."
)

#: Takes out of every history file what only its writer's provider can read. A file is replaced
#: whole or not at all, and a file cleaned before is left alone, so a run that was cut can be
#: repeated.
#:
#: The encrypted summary cannot be recovered, but the file still has the messages it stood for.
#: They take its place, less the output of the tools, which is most of a long chat and would not
#: fit the model again. The text begins as Codex's own summaries do: the next shortening then
#: folds it into its summary and does not keep it as a message of the owner's.
CLEAN_HISTORY_SCRIPT = r'''
import collections, json, os, pathlib, sys

SUMMARY = (
    "Another language model started to solve this problem and produced a summary of its thinking "
    "process. You also have access to the state of the tools that were used by that language "
    "model. Use this to build on the work that has already been done and avoid duplicating work. "
    "Here is the summary produced by the other language model, use the information in this "
    "summary to assist with your own analysis:\n"
)
RECORD = (
    "[The summary itself can be read only by the model provider that wrote it. In its place "
    "follow the messages of that part of the conversation and the tools that were called, "
    "without their output.]\n\n"
)
GONE = "[Encrypted for an earlier model provider, and left out here.]"
MOST, MOST_MESSAGE, MOST_CALL = 60000, 6000, 300


def cut(text, most):
    return text if len(text) <= most else text[:most] + " [...]"


class Told:
    """The latest part of what was said, in at most MOST characters."""

    def __init__(self):
        self.lines, self.size, self.dropped = collections.deque(), 0, False

    def add(self, who, text, most):
        if isinstance(text, str) and text.strip():
            self.lines.append(who + ": " + cut(text.strip(), most))
            self.size += len(self.lines[-1])
            while self.size > MOST:
                self.size -= len(self.lines.popleft())
                self.dropped = True

    def text(self):
        first = ["[Older messages were left out.]"] if self.dropped else []
        return SUMMARY + RECORD + "\n\n".join([*first, *self.lines])


def note(told, record):
    kind, payload = record.get("type"), record.get("payload")
    if not isinstance(payload, dict):
        return
    what = payload.get("type")
    if kind == "event_msg" and what == "user_message":
        told.add("User", payload.get("message"), MOST_MESSAGE)
    elif kind == "event_msg" and what == "agent_message":
        told.add("Assistant", payload.get("message"), MOST_MESSAGE)
    elif kind == "response_item" and what in ("function_call", "custom_tool_call"):
        given = payload.get("arguments") or payload.get("input") or ""
        told.add("Tool", str(payload.get("name")) + " " + str(given), MOST_CALL)
    elif kind == "compacted" and payload.get("message"):
        # A summary in plain text stands for all that came before it.
        told.lines.clear()
        told.size, told.dropped = 0, False
        told.add("Summary", str(payload["message"]).removeprefix(SUMMARY), MOST // 2)


def readable(item):
    """The item without what is encrypted; None for one that holds nothing else."""
    if not isinstance(item, dict):
        return item
    kind = item.get("type")
    if kind == "reasoning" and item.get("encrypted_content"):
        return None
    secret = ("encrypted_content", "encrypted_function_args")
    item = {key: value for key, value in item.items() if key not in secret or not value}
    for field in ("content", "output"):
        if isinstance(item.get(field), list):
            item[field] = [
                {"type": "input_text", "text": GONE}
                if isinstance(part, dict) and part.get("type") == "encrypted_content"
                else part
                for part in item[field]
            ]
    return item


def opaque(item):
    return isinstance(item, dict) and item.get("type") in (
        "compaction", "compaction_summary", "context_compaction"
    ) and bool(item.get("encrypted_content"))


def cleaned(record, told):
    """The record to keep, or None, and whether it held an encrypted summary."""
    kind, payload = record.get("type"), record.get("payload")
    if not isinstance(payload, dict):
        return record, False
    said = {
        "type": "message",
        "role": "user",
        "content": [{"type": "input_text", "text": told.text()}],
    }
    if kind == "response_item":
        if opaque(payload):
            return {**record, "payload": said}, True
        payload = readable(payload)
        return (None if payload is None else {**record, "payload": payload}), False
    if kind == "inter_agent_communication" and payload.get("encrypted_content"):
        payload = {k: v for k, v in payload.items() if k != "encrypted_content"}
        return {**record, "payload": {**payload, "content": payload.get("content") or GONE}}, False
    items = payload.get("replacement_history")
    if kind != "compacted" or not isinstance(items, list):
        return record, False
    kept = [said if opaque(item) else readable(item) for item in items]
    payload = {**payload, "replacement_history": [item for item in kept if item is not None]}
    return {**record, "payload": payload}, any(map(opaque, items))


def clean(path, size):
    """Clean the first size bytes. Whether the latest summary of the file was encrypted there."""
    part = path.with_name(path.name + ".cleaning")
    try:
        return write_cleaned(path, size, part)
    finally:
        part.unlink(missing_ok=True)


def write_cleaned(path, size, part):
    told, replaced, changed, start = Told(), False, False, 0
    with open(path, "rb") as source, open(part, "wb") as target:
        for line in source:
            ours, start = start >= size, start + len(line)
            try:
                record = json.loads(line)
            except (RecursionError, ValueError):
                record = None
            if isinstance(record, dict):
                if not ours and b"encrypted_" in line:
                    kept, held_summary = cleaned(record, told)
                    if kept != record:
                        changed = True
                        line = b"" if kept is None else (
                            json.dumps(kept, separators=(",", ":")).encode() + b"\n"
                        )
                else:
                    held_summary = False
                if held_summary or record.get("type") == "compacted":
                    replaced = held_summary
                note(told, record)
            target.write(line)
        target.flush()
        os.fsync(target.fileno())
    if changed:
        stat = path.stat()
        os.chmod(part, stat.st_mode & 0o777)
        os.utime(part, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        os.replace(part, path)
    return changed and replaced


def holds_encrypted(path, size):
    with open(path, "rb") as source:
        for line in source:
            if b"encrypted_" in line:
                return True
            size -= len(line)
            if size <= 0:
                return False
    return False


def save():
    part = UNCLEANED.with_name(UNCLEANED.name + ".new")
    part.write_text(json.dumps(pending))
    os.replace(part, UNCLEANED)


home, UNCLEANED = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
try:
    pending = json.loads(UNCLEANED.read_text())
except FileNotFoundError:
    # The smallest first: one that takes too long must not keep the others.
    found = [
        (path.stat().st_size, str(path.relative_to(home)))
        for folder in ("sessions", "archived_sessions")
        for path in (home / folder).rglob("*.jsonl")
        if path.is_file() and not path.is_symlink()
    ]
    pending = {name: size for size, name in sorted(found)}
    save()
failed = 0
for name, size in list(pending.items()):
    path = home / name
    try:
        if path.is_file() and holds_encrypted(path, size) and clean(path, size):
            # For the session that resumes this thread, which tells the owner.
            path.with_name(path.name + ".summary-replaced").touch()
    except Exception as exc:
        # The thread to be resumed may be in another file.
        failed += 1
        why = getattr(exc, "strerror", None) or exc
        print(f"{path.name}: {type(exc).__name__}: {why}", file=sys.stderr)
    else:
        del pending[name]
        save()
if not pending:
    UNCLEANED.unlink()
sys.exit(1 if failed else 0)
'''

#: Shell that has the home ``$target`` name the connection ``$source``: whole or not at all, and
#: without a write when it already does, so that a full disk cannot stop a chat that stays.
_NAME_CONNECTION = (
    f'connection="$target/{_CONNECTION_FILE}"; '
    'known=$(cat -- "$connection" 2>/dev/null || :); '
    'name_connection() { test "$known" = "$source" || '
    '{ printf %s "$source" > "$connection.new" && mv -f -- "$connection.new" "$connection"; }; }; '
)


def name_connection(launch: ResidentLaunch) -> str:
    """Shell that names the connection of a home that holds no history of another one.

    ``$target`` is the home, and the fourth argument the connection. That is a new chat's home,
    and one written before homes named any: its chat is taken to have stayed, and the provider's
    refusal corrects that. A name that cannot be written costs a cleaning later, not the launch.
    """
    if launch.only_forks:
        return ""
    names = 'test -n "$known" || ' if launch.native_session_id else ""
    return f'source="$4"; {_NAME_CONNECTION}{names}name_connection || :'


def clean_history_step(source: str, home: str) -> MemberStep:
    """Make the history in ``home`` one that the connection ``source`` can read.

    A failure is logged and does not cost the launch. The home then names the files that are left,
    and the next launch tries those again; until then this process serves the chat. A home that
    cannot even name them keeps the name of the other connection.
    """
    script = (
        f'set -eu; source="$1"; target="$2"; {_NAME_CONNECTION}'
        f'uncleaned="$target/{_UNCLEANED_FILE}"; '
        'if test "$known" = "$source"; then test -e "$uncleaned" || exit 0; '
        'else rm -f -- "$uncleaned"; fi; status=0; '
        # Python must not outlive the step's own time and write beside the CLI.
        f'timeout --kill-after=2 {_CLEANING_TIMEOUT_S} python3 -I -c "$3" "$target" "$uncleaned" '
        '|| status=$?; test "$status" = 0 || test -e "$uncleaned" || exit "$status"; '
        'name_connection; exit "$status"'
    )
    return MemberStep(
        ("/bin/sh", "-c", script, "sh", source, home, CLEAN_HISTORY_SCRIPT),
        timeout_s=_CLEANING_TIMEOUT_S + 10,
        failure=lambda stderr: DriverError(
            "the Codex history of another model connection could not be cleaned: "
            + stderr.decode("utf-8", "replace")[-300:]
        ),
        soft="codex history not cleaned",
    )


def is_unreadable_history(error: Any) -> bool:
    """Whether a ``TurnError`` is a provider's refusal of what another one encrypted.

    Codex 0.174.0 passes the provider's answer on as the message, with the code in it.
    """
    message = error.get("message") if isinstance(error, dict) else None
    return isinstance(message, str) and "invalid_encrypted_content" in message


def refused_argv(home: str) -> list[str]:
    """Has the home name no connection, so that the next launch cleans its history."""
    return ["/bin/sh", "-c", f'printf %s {_UNREADABLE} > "$1/{_CONNECTION_FILE}"', "sh", home]
