"""The fixed scripts the guest observer's host side runs inside a Kata guest.

Each is a constant, given only fixed paths, the cursor's integers, and a member's UID with its
window's identifier as arguments, never job input.
"""

from __future__ import annotations

#: The status read every fixed observer script is built on. ``published`` returns the helper's
#: status, journal size and guest clock only once that status names a live process running the
#: trusted binary and the journal on disk is the file it publishes and at least as long. A
#: non-negative ``wanted`` waits for a publication from a later poll.
STATUS_READER = (
    "import json, os, sys, time\n"
    "def published(status_path, events_path, expected_binary, wanted, wait_s):\n"
    "    deadline = time.monotonic() + wait_s\n"
    "    while True:\n"
    "        try:\n"
    "            with open(status_path, encoding='utf-8') as handle:\n"
    "                status = json.load(handle)\n"
    "            pid = int(status.get('pid', 0))\n"
    "            if pid <= 0 or not os.path.exists(f'/proc/{pid}'):\n"
    "                raise RuntimeError('observer process is not alive')\n"
    "            try:\n"
    "                observer_alive = os.path.samefile(f'/proc/{pid}/exe', expected_binary)\n"
    "            except OSError:\n"
    "                observer_alive = False\n"
    "            if not observer_alive:\n"
    "                raise RuntimeError('observer pid does not name the trusted binary')\n"
    "            if wanted < 0 or int(status.get('poll_seq', -1)) > wanted:\n"
    "                break\n"
    "        except (OSError, ValueError, TypeError, json.JSONDecodeError):\n"
    "            status = None\n"
    "        if time.monotonic() >= deadline:\n"
    "            raise RuntimeError('observer status did not advance')\n"
    "        time.sleep(0.01)\n"
    "    size = int(status.get('journal_bytes', -1))\n"
    "    journal_dev = int(status.get('journal_dev', -1))\n"
    "    journal_ino = int(status.get('journal_ino', -1))\n"
    "    journal = os.stat(events_path)\n"
    "    if (size < 0 or int(journal.st_size) < size or journal_dev < 0 or journal_ino <= 0\n"
    "            or int(journal.st_dev) != journal_dev\n"
    "            or int(journal.st_ino) != journal_ino):\n"
    "        raise RuntimeError('observer journal is behind its published fence')\n"
    "    return {'status': status, 'journal_size': size, 'guest_mono_ns': time.monotonic_ns()}\n"
)

SNAPSHOT_SCRIPT = STATUS_READER + (
    "status_path, events_path, expected_binary = sys.argv[1:4]\n"
    "snapshot = published(status_path, events_path, expected_binary, -1, float(sys.argv[4]))\n"
    "print(json.dumps(snapshot, separators=(',', ':')))\n"
)

#: A turn's whole begin in one exec: the opening publication and the guest's boot identifier, then
#: the fence, read once the helper has published two more polls. The opening one is printed before
#: the wait, so the host can tell a failed opening read, which a restart answers, from a failed
#: fence, which it would not.
_BEGIN_STEPS = (
    "status_path, events_path, expected_binary = sys.argv[1:4]\n"
    "opening = published(status_path, events_path, expected_binary, -1, float(sys.argv[4]))\n"
    "try:\n"
    "    with open(sys.argv[6], encoding='utf-8') as handle:\n"
    "        opening['boot_id'] = handle.read(256).strip()\n"
    "except (OSError, ValueError):\n"
    "    opening['boot_id'] = ''\n"
    "print(json.dumps(opening, separators=(',', ':')), flush=True)\n"
    "fence = published(status_path, events_path, expected_binary, "
    "int(opening['status'].get('poll_seq', -1)) + 1, float(sys.argv[5]))\n"
    "print(json.dumps(fence, separators=(',', ':')), flush=True)\n"
)
BEGIN_SCRIPT = STATUS_READER + _BEGIN_STEPS

#: Name every process of member UID ``argv[7]`` as the reaper's ``capture`` does
#: (``deploy/sandbox/member-process-reaper``): PID and start time, one process a line. Read as guest
#: root, so the reader is no process of the member's: neither its own census nor the member's window
#: can count it. A process that cannot be read fails the census rather than being left out.
_MEMBER_CENSUS = (
    "def member_processes(uid):\n"
    "    for name in os.listdir('/proc'):\n"
    "        if not name.isascii() or not name.isdigit() or name == '1':\n"
    "            continue\n"
    "        try:\n"
    "            if os.stat(f'/proc/{name}').st_uid != uid:\n"
    "                continue\n"
    "            with open(f'/proc/{name}/stat', 'rb') as handle:\n"
    "                raw = handle.read()\n"
    "        except (FileNotFoundError, ProcessLookupError):\n"
    "            continue\n"
    "        yield f\"{name} {int(raw.rsplit(b') ', 1)[1].split()[19])}\\n\"\n"
    "census = {'guest_mono_ns': time.monotonic_ns()}\n"
    "try:\n"
    "    census['processes'] = ''.join(member_processes(int(sys.argv[7])))\n"
    "except Exception as exc:\n"
    "    census['error'] = str(exc)[:300]\n"
    "print(json.dumps(census, separators=(',', ':')), flush=True)\n"
    "if 'error' in census:\n"
    "    sys.exit(0)\n"
)

#: Open member window ``argv[9]`` through the window helper ``argv[8]``, the only program the
#: observer takes such a request from. Reached only once the fence is printed.
_OPEN_WINDOW = (
    "opened = False\n"
    "started_ns = time.monotonic_ns()\n"
    "if fence['status']['pid'] == opening['status']['pid']:\n"
    "    import subprocess\n"
    "    try:\n"
    "        opened = subprocess.run([sys.argv[8], 'register', sys.argv[7], sys.argv[9]], "
    "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
    "timeout=float(sys.argv[10])).returncode == 0\n"
    "    except (OSError, subprocess.SubprocessError):\n"
    "        pass\n"
    "print(json.dumps({'window_opened': opened, 'started_ns': started_ns, "
    "'guest_mono_ns': time.monotonic_ns()}, separators=(',', ':')))\n"
)

#: Everything a member's prompt waits for in a Kata guest, in one exec and in this order: the
#: member's processes, the begin script's two reads, and the member window. A failed census ends the
#: script before it asks the observer for anything.
TURN_SCRIPT = STATUS_READER + _MEMBER_CENSUS + _BEGIN_STEPS + _OPEN_WINDOW

#: A member window's unread journal bytes, at most ``limit``, read only from a journal file whose
#: device and inode are still the cursor's, and never from behind its offset.
WINDOW_DELTA_SCRIPT = (
    "import os, sys\n"
    "filename, offset, expected_dev, expected_ino, limit = sys.argv[1], int(sys.argv[2]), "
    "int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])\n"
    "with open(filename, 'rb', buffering=0) as handle:\n"
    "    journal = os.fstat(handle.fileno())\n"
    "    if (int(journal.st_dev) != expected_dev "
    "            or int(journal.st_ino) != expected_ino):\n"
    "        raise RuntimeError('observer journal changed before read')\n"
    "    if int(journal.st_size) < offset:\n"
    "        raise RuntimeError('observer journal is behind the read fence')\n"
    "    handle.seek(offset)\n"
    "    count = max(0, min(int(journal.st_size) - offset, limit))\n"
    "    sys.stdout.buffer.write(handle.read(count))\n"
)

#: A turn's whole close in one exec: the closing publication, the flushed one two polls later, and
#: the cursor's slice, read only from the cursor's own journal file. A journal shorter than the
#: cursor's offset is not read; the host reports that.
DRAIN_SCRIPT = STATUS_READER + (
    "status_path, events_path, expected_binary = sys.argv[1:4]\n"
    "offset, expected_dev, expected_ino, limit = (int(item) for item in sys.argv[4:8])\n"
    "wait_s = float(sys.argv[8])\n"
    "closing = published(status_path, events_path, expected_binary, -1, wait_s)\n"
    "flushed = published(status_path, events_path, expected_binary, "
    "int(closing['status'].get('poll_seq', -1)) + 1, wait_s)\n"
    "count = min(flushed['journal_size'] - offset, limit)\n"
    "payload = b''\n"
    "if count >= 0:\n"
    "    with open(events_path, 'rb', buffering=0) as handle:\n"
    "        journal = os.fstat(handle.fileno())\n"
    "        if (int(journal.st_dev) != expected_dev "
    "                or int(journal.st_ino) != expected_ino):\n"
    "            raise RuntimeError('observer journal changed before read')\n"
    "        if int(journal.st_size) < offset + count:\n"
    "            raise RuntimeError('observer journal is behind the read fence')\n"
    "        handle.seek(offset)\n"
    "        payload = handle.read(count)\n"
    "header = json.dumps({'closing': closing, 'flushed': flushed}, separators=(',', ':'))\n"
    "sys.stdout.buffer.write(header.encode() + b'\\n' + payload)\n"
)

#: Stop a stale helper, only if its PID still runs the trusted binary, and remove what it published
#: once it has exited.
CLEANUP_SCRIPT = (
    "import json, os, signal, sys, time\n"
    "status, events, expected_binary = sys.argv[1:4]\n"
    "pid = 0\n"
    "def is_expected_process():\n"
    "    if pid <= 1:\n"
    "        return False\n"
    "    try:\n"
    "        return os.path.samefile(f'/proc/{pid}/exe', expected_binary)\n"
    "    except OSError:\n"
    "        return False\n"
    "try:\n"
    "    with open(status, encoding='utf-8') as handle:\n"
    "        pid = int(json.load(handle).get('pid', 0))\n"
    "    if is_expected_process():\n"
    "        os.kill(pid, signal.SIGTERM)\n"
    "except (OSError, ValueError, TypeError, json.JSONDecodeError):\n"
    "    pass\n"
    "deadline = time.monotonic() + 1.0\n"
    "while is_expected_process() and time.monotonic() < deadline:\n"
    "    time.sleep(0.01)\n"
    "if is_expected_process():\n"
    "    os.kill(pid, signal.SIGKILL)\n"
    "    deadline = time.monotonic() + 1.0\n"
    "    while is_expected_process() and time.monotonic() < deadline:\n"
    "        time.sleep(0.01)\n"
    "if is_expected_process():\n"
    "    raise RuntimeError('stale guest observer did not exit')\n"
    "for item in (status, events):\n"
    "    try:\n"
    "        os.unlink(item)\n"
    "    except FileNotFoundError:\n"
    "        pass\n"
)
