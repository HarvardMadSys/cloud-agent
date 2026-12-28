# Workspace history: undoing file changes

- **Date**: 2026-12-27.
- **Status**: Implemented, and off until an admin sets how many points a sandbox keeps. The program is `cloud_agent_host/workspace_history`, the host's part `supervisor/workspace_history.py`.
- **Not covered here**: a fork with files of its own ([its design](2026-12-28-fork-with-own-files.md)).

## Decision

Every run gets a **restore point**: the state of `/workspace` before it started. The owner can put the files back to any point still kept, sees beforehand what will change, and can reverse it.

A program in the sandbox scans the folder, saves files whose contents are new into a SQLite database, and restores by replacing only the files that differ. SQLite does the storage, the transactions and the crash recovery. The scan, the comparison and the restore are ours.

Four rules:

1. A restore covers the whole folder, other tasks' changes and the owner's own included. The preview lists them.
2. A restore can always be reversed.
3. A point is made only while no run is active in the folder. In a test, 33 of 39 made during another process's commits had a broken Git repository.
4. History never fails a run. Without a point the run goes ahead, and the page says why there is none.

## Why not something ready-made

Measured on the same 43,315 files (1.3 GB), in seconds, on a local disk / over FUSE, which stands in for Kata's shared filesystem. A separate program checked whether a restore was exact.

| Tool | First capture | Nothing changed | Undo a small run | Exact | What rules it out |
|---|---:|---:|---:|---|---|
| restic 0.20 | 3.5 / 14.6 | 2.1 / 7.4 | 5.1 / 32 | Yes | Slow. Leaves wrong times on files another user owns, and reports success |
| rustic 0.12 | 7.5 / 26 | 1.5 / 6.2 | 1.8 / 18.7 | Yes | Lost rewrites within one clock tick. 950 MB of memory |
| Kopia 0.23 command | 4.2 / 10.0 | 1.05–1.3 / 2.6 | 10.1 / 21 | Yes, once configured | Ignores change times, so it misses changes. A full disk leaves a mixed folder |
| borg 1.4 | 8.8 / – | 3.0 / – | 2.9 / – | With our own deletes | Slow. Its restore does not delete new files |
| Git, two shadow repositories | 17 / 54 | 0.18 / 2.5 | 0.35 / 6.4 | No | Loses empty folders and full modes. Does not store nested repositories |
| Kopia as a Go library, our scan and restore | 6.2 / 12.8 | 0.77 / 2.5 | 1.5 / 3.5 | Yes | Nothing, but it adds a 19.5 MB binary and an unstable interface |
| **SQLite, our scan and restore** | 4.0 / 16.3 | 0.45 / 1.2 | 1.1 / 3.0 | Yes | Nothing |

- *An OverlayFS layer per run*: layers cannot change while mounted. Swapping the mount left running programs with the old files.
- *A btrfs volume*: the best alternative, with snapshots in constant time. It needs a custom guest kernel, `SYS_ADMIN` and a second way to move chats between hosts. A restore still replaces files one by one, so only the scan would go. It is the next thing to try if the scan proves too slow.
- *Block-device rollback*: the folder has to be unmounted, which ends every program in it.
- *A VM or process snapshot*: also rewinds the other tasks in the sandbox and brings back old credentials.

## What is saved

Everything in `/workspace`, `.git` and ignored files included, except:

- `node_modules`, `.venv`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache` and `.cloud-agent-tools`, which can be installed or built again. In the test project this leaves 9,159 of 43,315 files.
- Files the sandbox user may not read, sockets, FIFOs and devices, and a file that kept changing while it was read.

A restore never touches these, nor deletes a folder that holds one. `rm -rf node_modules` is therefore not undone, and neither is a change to a `node_modules` that a repository commits.

Times, the permissions of folders and hard links are not saved. The program does not own the agents' folders, so it could not set those. A folder that a restore has to change may afterwards be writable for the agents' group where it was not, and without its sticky bit. A restored file gets the present time: with its old one, `make` skipped a rebuild it needed.

## The program

Python's standard library only, for the image's Python 3.11. It runs as the sandbox user, as which no agent runs, one command at a time: `capture`, `compare` (the preview), `restore`, `forget`. One JSON argument, one JSON answer.

Its folder is private to that user, outside `/workspace` and on the same filesystem:

```
db          points, folders, contents under 256 KiB, and what the last capture read
large/      one file per larger content, named by its hash
staging/    files on their way into the workspace or the store
```

**Capture**

1. Flush the filesystem. Without it a second write through a shared memory map leaves a file's times alone and is missed.
2. Scan the names and metadata.
3. Read a file only if its inode, size or times changed, or if it was written within 20 ms of its last reading. "Now" is the time of a file just written to the same disk: under Kata the clock that stamps files is not the guest's.
4. Save new contents and the point in one transaction.

**Restore**

1. Save the present state. Large files are linked where the filesystem allows it, not copied, so this needs little room.
2. Put every file that is needed into `staging/`, check its hash, and check that every folder can be written to. Until here a failure leaves the files as they were. `tar`, `unzip` and `cp -r` make folders that only the agent that ran them may change. The program names those it needs with their owners, the host runs it once as each owner to add the group's rights (`open`), and the restore begins again. Everything is still held off meanwhile. These folders keep the new rights, also when the restore is then refused for another reason, such as a full disk.
3. Record which point the workspace is on its way to. Then delete, make folders and rename the files into place.
4. Scan again and compare, up to three times. Copy what was linked in step 1, since a program that has such a file open still writes to it. Then clear the record.

The limit on time ends with step 2: stopping later would leave a mix. A request may be sent again under the same id. It is then answered with what it did, not done twice, and one that was given up with the point before it.

A restore killed after step 3 began is finished by the next command, whatever that is, unless a path is neither as it was nor as the restore makes it. Then a run went ahead meanwhile, and finishing would undo its work. The record is cleared instead, and the answer names the point that puts everything back. The same holds when finishing fails, and for the same request sent again.

The answer names what could not be done: paths that something kept writing (`unequal`), and paths written to while they were being saved, which the reversing point leaves out (`unkept`).

**A full disk.** The store lends its only copy of a file by linking it into the workspace, and takes a copy back afterwards if there is room by then. If there is none, it forgets those contents, since anyone could change the file from then on. Each is lent once: two files of the same contents would become one. 16 MiB are kept in reserve for the database once the disk has 128 MiB free, and a restore gives them up before it opens the database. A restore writes out small files first, since only large ones can be lent, and it always leaves room to record that it ended. If the small files do not fit in what is left, it is refused before anything is replaced.

**A hostile workspace.** Agents control the folder. Every path is opened with `openat2`, beneath the workspace and through no symbolic link, and never blocks on a FIFO. A copy ends at the size the file had, so a growing file cannot hold it. A setuid bit is dropped, because a restored file belongs to the sandbox user.

**Damage.** Contents and listings are checked against their hash whenever they are used. Damaged ones are never restored, and a capture that finds the store unreadable starts a new one.

## Speed

The program on real Kata, on a physical server with a SATA SSD:

| Whole command | 9,000 files | 45,000 files |
|---|---:|---:|
| First capture | 6.3 s | 16.8 s |
| 95% of later captures within | 0.82 s | 1.82 s |
| Restore 81 paths | 0.93 s | 2.46 s |
| Put them back | 0.99 s | 2.58 s |

Four threads scan best on Kata, and eight readers halve the first capture. The files were in the server's memory, so a project read from disk takes longer.

## The host

A run asks for its point just before its prompt, once its uploads and its environment are in place.

- **When.** The end of a run saves the workspace in the background, and the next run gets that point if nothing used the folder since. Whatever may write counts as a use: another run, a terminal, a saved file, an environment's services, or commands that a run left going. Otherwise the run waits for a point of its own. A process that a closed terminal detached is not noticed.
- **Beside another run** there is no point (rule 3). Of two runs that start together one gets a point, and the other waits until it is made.
- **No program is paused** for a capture. A file that is written meanwhile is read again or left out. Captures, previews and restores take turns, and whatever freezes the sandbox's programs waits for the one in progress, which would stop with them.
- **Limits.** 5 s, or 30 s for the first capture. 512 MiB, or a quarter of the container's disk limit. 20 points. The oldest go first, except that a state too large to stay beside the newest goes before them. So the way back from undoing such a run lasts until the next capture, and the earlier points stay. A state that does not fit by itself is not saved. After three misses in a row, history pauses for that folder for ten minutes. A run waits up to 50 s for a preview or a capture in progress, and then goes ahead without a point.
- **A restore** needs every run to have ended. It holds off new uses of the folder, waits up to 50 s for open requests, and pauses terminals and background commands meanwhile. Its time limit ends when it begins to replace files. The program ends itself before the host stops waiting for it, because the end of a `docker exec` leaves the process running. A restore whose connection to Docker breaks is the exception: it goes on, while the writers do too.

What the host remembers is lost when it restarts, which costs one more capture.

## The control plane

Each turn keeps the name of its point, or the reason it has none, from its first prompt on. A turn that is tried again keeps the first one's, since a later point already holds what the first try changed.

- **Preview**: `GET /jobs/{id}/files/restore`. **Restore**: `POST` to the same path. **Undo**: the same two with `reverses`, the restore to undo, which is itself a restore to the point that one left behind.
- A request is recorded before the host is asked, and forgotten only if the host says that it changed nothing. One whose answer never came, or came as a fault that says nothing of how far it got, stays in the list, unfinished. It can be sent again under its id until another run or restore came after it, which doing it then would undo.
- The store remembers the last eight restores, whether they ended or were given up. A run's point, and the answer of a later restore, bring what became of them, so that a request without an answer is finished then and can be undone. Each is told again until a run that brought it has sent its prompt, since the turn's admission comes first.
- **The agents** that share the files are told in their next prompt when it happened and what changed, or that it stopped half way, or that nobody knows. The note goes the way of the sandbox incidents, which are told to each conversation once. The one that says that nobody knows is written with the request and counts while the restore is unfinished, so a control plane that stops in between loses nothing. A note escapes file names, which an agent chose. A fork is told of the restores that its conversation does not know of and its files have been through: those told after the run it was made from, and, for files at a point, asked for before the run that point belongs to.
- **The queue needs nothing of its own.** A restore waits for every run to end, and a message that still waits then is one whose queue is paused already.

## Edit & rewind

A rewind gives the new task a copy of the files of that point and leaves this one's alone ([design](2026-12-28-fork-with-own-files.md)). For one day its dialog had a checkbox instead, which restored the shared files first.

## Limits

- A folder that belongs to root, or to a user as whom the host runs nothing, refuses a restore that has to change it. Nothing is replaced then, and the message names the folder.
- A restored file belongs to the sandbox user. Agents can edit or replace it through the group, but cannot `chmod` it.
- A program that stays open keeps the old version of a file it holds open. A database in the workspace should be stopped first.
- A secret deleted from the workspace stays in the history until its point is dropped or the task is deleted.
