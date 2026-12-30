# Importing the memory an agent keeps in its sandbox

- **Date**: 2026-12-12.
- **Status**: Implemented for Claude Code, on for each repository until its
  owner turns it off. It first shipped off until the owner turned it on;
  `0152_native_import_default` made it on by default.
- **Builds on**: durable memory ([web app](../../developer/web-new-task.md#memory)),
  which agents write with the platform's `memory_save`, `memory_update` and
  `memory_delete` tools.

## Decision

Claude Code keeps notes of its own as it works, its *auto memory*: one
Markdown file per lesson, with a `MEMORY.md` index, in
`<config dir>/projects/<project>/memory/`. Nothing turns it off in a sandbox,
so a chat's Claude Code writes there alongside, or instead of, calling the
platform's memory tools. Those notes stayed in the chat's sandbox: no other
chat saw them, and the owner could not see or remove them.

So, at the end of each settled turn of a Claude Code chat with a repository
whose owner has not turned importing off, the host reads those notes and the
control plane imports each one as a durable memory of that repository. An imported
memory has the origin `native` and waits, `pending`, until the owner approves
it under **Settings > Memory** (`POST /v1/agent/memories/{id}/approve`) or
discards it. No task receives a pending memory. Once approved it is an ordinary
active memory, still marked as imported, and the usual limits, archiving and
restoring apply. At most 30 imported memories wait per repository, outside the
30 active ones.

**On until the owner turns it off.** Each repository has its own switch,
**Import Claude Code notes** under **Settings > Memory**
(`agent_memory_settings.native_import`, set with
`PUT /v1/agent/memories/settings/native-import`). It is on for every
repository whose owner has not chosen (`NULL`, or no row), so the notes reach
later chats without the owner first finding the switch. Anything that runs in
a chat's sandbox can write a note (see [Risks accepted](#risks-accepted)), so
each one waits for the owner's approval, and the owner turns importing off for
a repository whose notes they do not want offered at all. The
claim tells the host whether to read the notes at all
(`native_memory_import`), and the import checks the switch again. Turning it
off stops the import and keeps the memories already imported.

**Only Claude Code.** It is the one pinned CLI that keeps a memory of its own
by default. Codex's memories are off unless its configuration turns them on,
and the sandbox does not; pi, OpenCode and Kilo keep none. Another runtime is
added by naming its directory and the format of its notes.

**Only the repository's scope.** Claude Code keeps auto memory per repository,
and so does the import: never the owner's user scope, and nothing from a chat
without a repository. Turning memory off for the repository imports nothing.

**One way.** The import never writes into a sandbox. Removing an imported
memory in Settings stops later chats from receiving it; the chat that wrote it
still has the note in its own sandbox, where its Claude Code reads it.

**Not chosen: carrying the directory itself across chats.** Restoring a
repository's auto memory into each new sandbox, as kept sign-ins are, would
keep Claude Code's own recall working everywhere, but only for Claude Code, in
a format the owner cannot review. Durable memory already reaches every agent
with an MCP relay, and the owner can read and edit it.

## What is read

The directory is the auto memory of the project at `/workspace` under the
group's shared Claude projects root, which every member's
`CLAUDE_CONFIG_DIR/projects` links to: `/agent-state/claude/projects/-workspace/memory`
(Claude Code names a project's directory by replacing every character but a
letter or digit in its path with `-`).

- **When.** At the turn's settlement, when the turn's claim said the
  repository imports its notes, after the kept sign-in, while the turn still
  holds the member's lease and no turn runs on it. A turn that ends
  without settling (cancelled, timed out or lost) reads nothing, and a job
  stopped while it settled imports nothing; their notes are read again at the
  next settled turn. Settlement waits for the read, bounded at 5 seconds (10
  for the sandbox manager's answer), and for the import, bounded at 10.
- **How.** The sandbox manager runs one `python3 -I` step as the member, from
  `/`. It opens each directory on the path without following a link, and each
  note without following a link and without blocking, and reads it only if it
  is a regular file. A missing directory, or one the member cannot read, is no
  notes.
- **What.** Files directly in the directory named like `name.md` (letters,
  digits, `.`, `_` and `-`), except the index `MEMORY.md`. At most 64, the most
  recently modified, of at most 16 KiB each and 256 KiB together, sent oldest
  first. A note that is not UTF-8 is skipped.
- **Whose secrets.** Every member of the group writes to this one directory,
  so a note may hold a sibling member's credentials. The sandbox manager, which
  knows every live member's launch, leaves out a note holding any of their
  launch secrets (`leased_member_notes`), whichever member's turn settles.
- **Where it goes.** The runner posts the notes to
  `POST /v1/agent/worker/jobs/{job_id}/native-memories`, through the redactor
  that masks the claim's secrets in everything else it sends. A note holding
  one of those secrets is not sent at all: masked, it could pass the bound each
  note is held to, and its refusal would hold back the others. The control
  plane hears only the attempt that holds the job's live lease (409 otherwise,
  as on every worker call), and answers why nothing was imported (no
  repository, memory off, importing off, job stopped) with 200. Notes sent
  for a job whose own agent is not the runtime they name are refused (422):
  a chat imports only its own agent's notes.

## How a note becomes a memory

A Claude Code note is Markdown with optional YAML front matter (`name`,
`description`, `type`), whose body states the rule or fact first and then
`**Why:**` and `**How to apply:**` lines. The memory is the first of these
that is a valid memory (`normalize_memory`: one lasting rule of at most 240
characters, without credentials or wording limited to the current task):

1. the body's first paragraph with words in it, after any headings, with list
   markers and emphasis removed and its lines joined;
2. that paragraph's first sentence;
3. the front matter's `description`.

A note in which a credential pattern appears anywhere is skipped whole: one
the memory tools refuse, a credential this deployment mints (a worker, host,
residency or session credential, by the prefixes their minters use:
`MINTED_CREDENTIAL_PREFIXES` and `cals1.`), or a value assigned to a name
ending in `TOKEN`, `KEY`, `SECRET` or `PASSWORD`: any value for a name in
capitals that is one word with something before the suffix (`MCP_TOKEN=...`,
not the bare `KEY:` of `PRIMARY KEY: id`), and for a name with an underscore after `=` only
a value that looks like a secret (16 or more token characters with a digit),
so code such as `key=len` or `primary_key=True` is still imported. This holds
for a member whose own launch the sandbox manager no longer knows, such as one
whose process stopped.

The import runs in one transaction under the owner's memory lock, after the
attempt's lease is checked again with the attempt and the job share-locked.
For each memory, in order:

| The memory | What happens |
|---|---|
| imported into this repository before, under any name, whatever has happened to it since | nothing |
| the same as an active or pending memory of the repository (case and final punctuation aside) | that memory gains the job as a source |
| a new version of a note this repository imported under the same name, whose memory still waits for approval and is one that no other note of the turn stands for | a new pending memory replaces it; the old one, never approved, is deleted |
| a new version of a note whose earlier import the owner approved | a new pending memory; approving it archives the earlier version with `superseded_by` naming it |
| anything else | a new pending `native` memory, while fewer than 30 wait; otherwise it is refused |

`agent_native_memory_imports` records each imported text by the SHA-256 of
its comparison key, per owner and repository, with the note's name and the
memory it became (`NULL` once that memory is deleted). That record is what
makes the owner's choices stick: a memory the owner edited, removed, cleared
or let archive is not imported again while the sandbox still holds the note,
and the same text written by another chat is not imported a second time. A
refused memory is not recorded, so a later turn tries it again. Each
repository keeps the 512 records its sandboxes sent most recently: each turn
marks the records of the texts it sends as sent. A record goes only once its
text has stopped coming while 512 others came, so what the owner did to a
memory stands while any chat still holds its note.

An import never archives an active memory. Approving one in a full scope
archives the least recently used approved imported memory, else the least
recently used memory an agent saved; a scope full of the owner's own memories
refuses it. When an agent or the owner adds a memory to a full scope, the
least recently used imported memory is archived before any memory an agent
saved.

`0161_pending_native_memories` made every memory imported before it pending:
none had been approved.

A note's changed text that the owner already edited away from is imported as
a new memory: the owner's edit is never overwritten. A note deleted in the
sandbox is not deleted here; the owner or an agent's `memory_delete` removes
the memory.

## Risks accepted

- **What runs in the sandbox writes the notes.** The agent, repository code,
  dependencies and anything else running as the member can write a note, and
  it is offered to the owner. It reaches the owner's later tasks in that
  repository only once the owner approves it, so an owner who approves without
  reading lets it through. The import never writes the owner's user scope.
  Memories reach agents as JSON source data without system authority, and the
  owner sees each one, marked as imported, and can remove it.
- **Pending notes are stored before review.** They are bounded and normalized
  as the memory tools' writes are, and text with a credential pattern is never
  imported, but a pending note can hold anything else the agent chose to write
  down about the repository or the owner, until the owner discards it.
- **The latest note under a name wins.** Two chats that keep different text
  under the same name replace each other's pending import in turn, once each
  text; an approved version stays until the owner approves another.
