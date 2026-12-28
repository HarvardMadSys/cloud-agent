# A fork with files of its own

- **Date**: 2026-12-28.
- **Status**: Built.
- **Replaces**: the shared workspace of *Fork* and *Edit & rewind*, and the checkbox that restored the shared files on a rewind.

## Decision

*Fork* and *Edit & rewind* give the new task a sandbox of its own, with a copy of the files as they were at that point of the conversation. The original task and its files are not changed.

Working on the same files stays possible as an action of its own, *New chat in this workspace*. Side chats keep sharing too.

Four rules:

1. A fork never shares files without saying so. If the copy cannot be made, the fork fails with the reason.
2. The new task exists only once its copy is complete.
3. The files are those from before the run after the chosen one, if they were saved. Otherwise they are the files as they are now. The page promises those of that point only in the first case: another chat, a terminal or a restore may have changed the files since the last run.
4. A failed fork leaves nothing behind, in the original's sandbox or on the server.

## How the copy is made

Measured under Kata, for a project of 9,000 files:

| Way | Time | |
|---|---:|---|
| `docker commit`, then a container from the image | 9.8 s | Compresses the layer. 39 s for 45,000 files |
| `tar` inside both sandboxes | 9.8 s | Every file crosses the VM boundary twice |
| **`docker cp` between the containers** | 1.8–2.2 s | Runs on the host. 7.3 s for 30,000 files |

`docker cp` keeps permissions, hard links, symbolic links and FIFOs, and the whole seconds of file times. It keeps owners only without `-a`: with it, everything belongs to the container's own user.

The whole fork by the real host code, with real sandboxes:

| Sandbox | Files | The original waits | Whole fork |
|---|---:|---:|---:|
| Kata | 9,000 | 5 s | 9–10 s |
| Kata | 30,000 | 10–11 s | 15–17 s |
| runc, on a server whose CI jobs ran | 9,000 | 4–10 s | 7–13 s |

Under Kata, starting the second VM takes 1.8 s of that, and stopping and resuming the original's programs 1.3 s.

Agents and environment scripts have no root, so what they can change lies in a few folders. The new container is made from the plain sandbox image, and these are copied:

| Folder | What it holds |
|---|---|
| `/workspace` | The files, `.git` and installed packages and tools |
| `/agent-state` | The agents' sessions |
| `/home/agent` | The host's own state and the saved files of the workspace history |
| `/uploads` | Uploaded files. It exists only once there is one |
| `/home/agent-member-<slot>` | The new chat's own home |

Not copied: the other chats' homes, logins, `/tmp`, the browser's profile, running programs, and Rust toolchains added beside the image's. Of the host's marks only the one of a finished environment setup is made again. The archive marks name the container they are about, so a copied one would be refused.

## Steps

The host does all of it in the one request that forks:

1. Fork the agent's session inside the original sandbox, as before. The new session gets a slot of its own there, free again afterwards.
2. Create the new container, stopped.
3. Hold the original still: no run, and terminals and services stopped. This is the step a restore of the files already uses.
4. Save its files as a restore point, if restore points are on, and copy the folders.
5. Let the original go on.
6. Start the new container. Put `/workspace` back to the wanted point, and move it to the new task's Git branch if it is on the original's.
7. Start the new chat's agent there, which proves that its session works.

The control plane writes the new sandbox's row before it asks the host, in the transaction that starts a fork, with the original's host, image and limits. The new chat belongs to it from the start. The answer completes the row with its container. No table changed for this.

A request that names no `workspace` still shares, because that is what the dialog of a page opened before this change says. The web app always names it.

Another chat may be running in the original sandbox. The fork is then refused, because the copy could catch its files half-written.

## The history in a copy

Every copied file has a new inode and new times, so the history would read them all again: 17 s for 45,000 files. The copy is made right after a capture and with everything held still, so the host tells the history program until when the files are an exact copy. A file whose size and whole seconds match, and whose change time is not later than that, counts as unchanged. No program can set a change time.

## When something fails

- The new container is removed, and the original goes on. The row of the new sandbox is marked lost.
- The control plane keeps asking the host to end a fork whose answer was lost, as it did before. If the host does not answer in time, the fork fails with a deleted chat, and the pass that removes the sandboxes of deleted chats removes the container.
- A container is labelled with its first chat's slot. A restarted host reads it there. It used to assume slot 0.
- A server that has no room for new sandboxes, or an older version of the host, refuses the fork before anything is made.

## Limits

- The copy stays on the original's server.
- What was changed outside the sandbox, such as pushed commits, stays shared.
- Bringing two tasks' changes together is left to Git: each has a branch of its own.
