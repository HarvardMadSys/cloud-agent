# Native conversation recall

Each chat's native CLI session lives in its retained sandbox. The CLI owns the
conversation history; Cloud Agent passes each user message through unchanged
and never replays transcripts, rewrites JSONL or adds a continuation reminder.

When an answer seems to forget earlier turns, ask two separate questions: did
the same native session survive, and did the model answer correctly from the
history it was sent? Both kinds of failure occur: bugs in native session
persistence, and models claiming history was missing when the request carried
all of it.

## Sandbox groups and Fork

Every chat belongs to a sandbox group: one retained container with one
`/workspace`. The chat is a member of its group, with its own native session
and its own CLI process, which stays alive between turns. A follow-up goes to
that process. If the process is gone but the native session is intact, a
replacement process resumes the same session first.

Fork runs the CLI's own fork at a settled turn of the source chat before the
API returns the new chat, which then has its own native session, process and
credentials. It makes no model request. **Edit & rewind** is the same operation
started from a user message: it forks at the nearest earlier settled turn and
puts the edited text in the composer.

`workspace` in the request decides which files the new chat works on:

- `own` makes the new chat a sandbox group of its own, with a copy of the
  files. **Fork** and **Edit & rewind** in the web app do this
  ([Files of its own](#files-of-its-own)).
- `shared` adds the new chat to the same group. **New chat in this workspace**
  and side chats do this. It is also what a request without `workspace` gets,
  since that is what pages from before there were copies say.

The web app asks before each and says which of the two it is
([Forking a task](web-task-control.md#forking-a-task)).

A command of a pi plugin can end a turn without leaving anything in pi's
session. In a chat with plugins the host therefore writes each turn's number
into the session, where the model does not see it, and forks at that number. A
chat that began before turns were numbered is forked by its messages, or
refused if one of its plugins has such a command. The same holds for a chat
whose pi 0.73.1 restarted before its first answer, since that version saves
nothing until then. Counting messages can pick the wrong turn if a plugin
takes prompts itself.

In a shared workspace the histories diverge but the files do not. Parent and
child can run turns at the same time, with no lock between them:
each sees the other's changes at once, partial edits included; Git commands
can contend for `.git/index.lock` and move the shared HEAD and index; and
cancelling a turn stops only that member's turn and rolls no files back.
Members cannot read each other's credentials, but code one of them writes into
the workspace runs as whichever member executes it next
([AGENTS.md §7](../../AGENTS.md#credentials-in-the-sandbox)).

### Files of its own

The host forks the session inside the source's container, creates a second
container from the same image, and copies `/workspace`, `/agent-state`,
`/home/agent`, `/uploads` and the new chat's own home into it with `docker cp`.
Meanwhile it holds the source still: no run starts, and terminals and services
stop and go on afterwards. For 9,000 files the source waits about 5 seconds and
the Fork takes about 10; for 30,000 files it is 10 and 17. The copy stays on the
source's host.

The new chat gets the files as they were before the run that followed the
forked turn, if there is one and a
[restore point](operations.md#restore-points) of them is kept. Otherwise it gets
them as they are now. `fork_files` in the answer says which: `then` or `now`.
Installed packages and caches are always those of now, as in a restore.
A repository that is on the source chat's branch moves to the new chat's.

Other chats' homes, logins, `/tmp`, the browser's profile and running programs
are not copied. A Fork is refused with `workspace_busy` while another chat runs
in the source's group, since a copy could catch a file half written, and with
`workspace_copy_unavailable` where the host takes no new sandboxes or is older
than this ([Fork compatibility](operations.md#fork-compatibility-and-turn-ordering)).

Codex, OpenCode and Kilo keep each chat's session in a private folder, so the
host first makes the new chat's folder in the source's container. It removes that
folder there once the files are copied, or when it ends a failed Fork, and the
new container keeps no other chat's folder.

Once the new container exists, the host checks that its disk has room for what
the source holds beyond a new container. The files may take 5 minutes in all, and
the control plane waits longer than that. The owner reads whether the disk had no
room, the copy took too long, or a file could not be put back.

If any step fails, the host removes the new container and the source goes on.
The new group's row is then `lost`, and the pass over the groups of deleted
chats takes it, together with a container that a host which stopped answering
had left.

### When a Fork fails

A Fork that fails on the host gives the source chat back once the host has
ended the Fork: its next message runs, and it can be forked again. The host
refuses to end a Fork while a request of it still runs. One with an older
sandbox manager cannot end any: a Fork that fails there holds its source chat
until the control plane gives up on it, 15 minutes after its last request.

If the host's answer was lost, the Fork is given up, since its owner never saw
the new chat. The host is asked at once to end the Fork, which closes the new
chat if it was made. Until the host confirms that, the source chat waits, and
the control plane asks again about once a minute. A host that never confirms it,
as one with an older sandbox manager, holds the chat for about 15 minutes, or up
to about 25 when the chat has plugins. The time counts from when the Fork was
given up, and asking again does not extend it. The Fork then fails, and the
control plane has the host stop its processes.

If the control plane stopped while the host was forking, or a repeated request
fails before it reaches the Fork, the source chat waits too. The same request
sent again then returns the chat the host made. A Fork that no host ends and no
request finishes is given up after about 15 minutes, or 25 when the chat has
plugins.

A copy can take longer than a proxy in front of the control plane waits for an
answer. A client that accepts `text/event-stream` is answered with a stream that
begins at once and ends with the answer. If the answer is still lost, the web app
sends the same request again until it knows what became of the Fork.

The container's writable layer holds the workspace and the members' native
sessions; nothing is mounted from the host. When an idle group stops and how
it wakes are in [the idle clock](operations.md#the-idle-clock-and-safety-watchdogs),
and which hosts may fork it in
[Fork compatibility](operations.md#fork-compatibility-and-turn-ordering).

## Context status

| Context status | Meaning |
|---|---|
| `NEW` | No native turn has previously settled for this member |
| `LIVE` | The turn uses the compatible resident CLI process |
| `RESTORED` | A replacement process resumes the retained native session |
| `LOST` | Required native state or container integrity cannot be established; execution is refused |

Stopping a container keeps its writable layer. Losing the container or the
Docker data root loses the native state, unless the group was stopped cleanly
with a current
[restorable checkpoint](operations.md#restoring-a-removed-hosts-sandboxes),
which another host can restore once this one is removed, terminates or moves
out before its lease ends.

## Session identity

- After each turn settles, including one that settled normally after an API
  failure, the runner checks the native session ID before saving it. A
  continuation that reports a different ID fails the turn before it can
  replace the saved locator.
- When a launch omits the locator, the sandbox manager uses the member's saved
  one, rejects a conflict between the requested and observed locators, and
  checks again at settlement. The runner rejects a retained chat with no
  resume locator.
- The Claude driver checks root stream events before normalizing them, so a
  child agent's events (`parent_tool_use_id`) cannot replace the root session
  ID. The other adapters validate their own resume handshakes.

## Failed turns

Every CLI keeps the native session after a failed turn, so a follow-up can
continue it, but only when the native turn verifiably ended, activation
cleanup completed, and the transport and native locator are still usable. A
command rejection, dead transport or timeout is not settlement, except where
the table below says so. A turn the owner stopped is settled the same way: when
the CLI ends the interrupted turn with the evidence below, the job ends
cancelled and the next message continues the native session. A stopped turn
without that evidence loses its context.

Claude Code runs `/clear`, `/new` or `/reset` at the start of a message by
dropping its session and starting another, which no later turn could continue.
The control plane refuses such a message to a Claude Code task, sent or saved
as a waiting one, with `session_reset_refused` and points to New task. Should
one reach the host, the CLI gets it behind a space and reads it as text.

| CLI | Native settlement evidence |
| --- | --- |
| Claude Code | `result`, including its `is_error` value |
| Codex | `turn/completed` for the active native turn ID |
| Pi | An idle state in answer to `get_state`, asked after `agent_end`; the last assistant's `stopReason` determines failure |
| OpenCode / Kilo | Bridge `settled` for the active turn at native idle |
| Grok Build / Muse Code / Antigravity | The answer to the turn's `session/prompt`: a result, whose `stopReason` determines failure, or an error, which is a failure. An error that says the session is gone is not evidence |

Grok Build and Muse Code answer the prompt with an error when the vendor refuses
a model request, for example over a usage limit or an expired sign-in. They keep
the session with what the turn did before, so the next message continues it.
Each agent's `session_lost` in `runtimes/acp/adapter.py` names the errors that
say otherwise. When Muse Code answers that the process has not loaded the
session or cannot write it, the process is replaced and the next message resumes
the session in a new one.

Grok Build repeats a failed model request up to 50 times, which takes 23 minutes
while the vendor is down. The host reports each repeat as `api_retry`. Once the
vendor has failed the main agent for five minutes without any progress, the host
cancels the prompt and fails the turn with the vendor's reason. The session is
kept. If the prompt was answered and Grok only took up a subagent's result, the
turn ends with that answer. The requests of a subagent have no such limit, since
the cancel would also end what the main agent does meanwhile. Grok gives up on
them by itself. Muse Code and Antigravity also repeat
requests but do not report it, and they have no such limit: silence can also be a
long command.

When one of these agents refuses to resume a session, the chat loses its context
only if the agent says that it has no such session. Any other refusal, such as
files that cannot be read now, fails the turn, and the next message tries again.
Antigravity says which of the two it is only in answer to `session/load`, so the
host asks for that after a refused `session/resume`.

Pi reports terminal API errors as failures, not as empty successful turns.
After `agent_end`, Pi can wait and run a failed request again, or compact and
go on, so its turn stays open until Pi says it is idle. Pi can also announce a
run and never begin it, so the host asks again when Pi has been silent for longer
than its last announcement explains. A stopped Pi turn that is not over within ten
seconds, such as one that is compacting on 0.73.1, ends with its process, and so
does a turn whose question Pi leaves unanswered. The next message then resumes the
session file, which holds every finished message. Only a chat whose first message
never got an answer has nothing in it, and that chat loses its context. The file
exists from Pi's first start on, so a chat that has only run plugin commands can
be resumed too, and a chat whose file is missing is refused as lost. The turn
fails with the provider's message once the provider has failed for five minutes
without an answer, or when Pi would wait more than two minutes for its next try.

OpenCode and Kilo collect only assistant-owned text, by message role, so user
text never appears in the assistant's output.

Both servers report a request that exceeds the model's context window as an
error, compact the conversation and send the request again. The bridge fails the
turn for that error only if no compaction follows. At the third such error
without a finished answer in between it aborts the turn and says that the
model's window is too small. The summary is reported as a compaction, never as
the agent's answer.

When a turn ends during a compaction, its request stays at the end of the
session. The bridge looks for one before the next prompt, and after a restart.
OpenCode would answer the old prompt, or keep it in a history that is then too
long to compact, so the bridge adds the new prompt to the unanswered one and
has the same compaction made again. If the unanswered prompt was stopped, a
note to the agent says so. For Kilo, which compacts a conversation of any size,
and in OpenCode when nothing comes before the unanswered prompt, it removes the
request.

OpenCode writes the prompt again behind a summary, and the model sees both. The
bridge keeps both, because the owner may have sent the same text twice. A prompt
of about half the window therefore does not fit even after a compaction, and the
same compaction asked for again would not change that. So every repair leaves less
to fit than the one before. If the repeated prompt did not fit, or its summary did
not and joining the prompts takes nothing out of it, something is left out of the
session: the agent's steps for that prompt, or else the middle of the longest
texts, in the prompt and its repetitions alike. The owner's first and last words
and the paths of attached files stay, and the chat says what was left out. For
this the runner passes on where the owner's words begin in the prompt
(`prompt_lead`).

Only as much is cut as needed: what is left may take half of what the model saw at
its last whole answer, which is known to fit, or an eighth of what did not fit. The
newest message is the last to lose anything, and a message that was answered stays
as it is if there is anything else to cut. The last answer says nothing if another
model gave it, or if the messages did not fit although they were shorter than that
half. Then only the eighth counts, and after a change of the model answered messages
are cut as well.

Once a message has failed because of the window, at most one more message fails
that way. It can take another one only if several prompts in a row were never
answered and are together longer than about four windows. A window that does not
hold the CLI's own instructions has no such bound, and neither has a chat longer
than the window of a newly chosen model where OpenCode cannot summarize it in pieces.

A chat can be so long that the request for its summary does not fit either, most often
after a move to a model with a smaller window. Kilo then summarizes it in pieces by
itself. For OpenCode the bridge does it, with the present model: each piece is
summarized together with the summary so far, and a refused piece is halved. The prompt
stays where it is, and a message of the bridge behind the last summary has the server
go on with it. All of it belongs to the turn, and the chat shows one compaction. If
the turn ends before the first piece is summarized, the next message joins the prompt
and the pieces are asked for again, so nothing is cut. A message too long for a piece
is summarized without its middle, and the chat says so. If pieces of 8,000 characters
are still refused, the turn fails and asks for a model with a larger window. An error
that is not about the length ends the pieces and is the turn's error.

That a model refused even the smallest piece is noted on the prompt in the chat
itself, before the turn fails. So the next message has earlier ones cut, in a new
server process too, and the pieces are not asked for again until a summary was made or
the model has changed.

The bridge starts a compaction in Kilo too: after a refusal in words that Kilo does not
know, and before the first prompt to a model whose window the chat exceeds. A compaction
that repeats the prompt by itself often replaces a long prompt by a summary of it. So the
bridge takes the prompt out of the session, has Kilo summarize what comes before, and sends
the prompt again as it was written. After a Stop or a failure it puts the prompt back. If
the agent had begun to work on the prompt, the prompt stays where it is, and a message of
the bridge behind the summary repeats the owner's words. A prompt that does not fit behind
the summary either fails and asks for a model with a larger window.

The limit of a piece is set by our plugin `opencode-summary-pieces.ts`. With a plugin,
OpenCode does not start before it has installed `@opencode-ai/plugin` from npm. Only
tools and plugins in OpenCode's config directory import that package, so the wrapper
that starts OpenCode has it skip the install while the directory holds nothing of the
user's, as Kilo's wrapper does for `@kilocode/plugin`. Once the directory holds
something, OpenCode installs the package, in any version, and our plugin is missing
until the next server process. The plugin tells the bridge when it is loaded, so no
message is spent on finding out. In a chat too long for the model the bridge can then
only cut messages as described above. If that is not enough, every message fails with
the provider's error until the owner goes back to a model that holds the chat.

Kilo reports idle for every failed piece of a summary. After such a failure the
bridge ends a turn only once the server confirms that it no longer runs.

Both servers repeat a failed model request for ever. The bridge fails the turn
with the provider's message once the provider has failed for five minutes
without any progress of the model, or as soon as the next try is more than two
minutes away, and aborts the native turn so that the server stops trying. The
model requests of a Task child session count too. Each repeat is reported as
`api_retry`, with the reason and, where the server gives them, its number and
the wait.

An answer that reached the model's output limit, or whose response broke off,
fails the turn with an error that says so. Only the turn's last answer counts,
because both CLIs go on by themselves after a tool call that was cut off.

Claude Code 2.1.220, the CLI pinned before 2.1.337, has a reproduced defect:
on a later resume, a delayed `system/api_error` can bypass an assistant reply that
succeeded on retry. So when the driver sees `system/api_retry`, it settles the
turn, saves the locator and gracefully retires the process; the next turn
resumes the same session in the same container once the history is flushed.
If the exit cannot be confirmed, the turn still settles and the next launch
reaps the member's slot first.

Host attestation requires the sandbox's `http-agent-live-bridge=5` helper.
The helper gates each turn on its live SSE subscription and aborts the native
turn if that stream is lost. It answers permission requests automatically for
OpenCode and Kilo, including their Task child sessions, and for the Context
view it reads what each turn's first request carries, dropping the read if it
is slow, large or late. Deploy the runner, Sandbox Manager and sandbox image
together; an older helper image must not advertise readiness for the new host.

## Known limits

A successful HTTP response does not prove recall, and neither does a persisted
session. Two findings lie outside this repository:

- Flash (`deepseek-v4-flash`) can claim that history is missing even when the
  outbound messages are complete. Neither reasoning effort nor newer CLIs
  reliably fixed it, and client-side evidence cannot tell whether the engine,
  chat template or model is at fault.
- The tested gateway snapshot drops the effort configuration and earlier
  thinking blocks when it translates a request. Patches outside this
  repository were not verified on a deployment and do not show that Flash
  recall is fixed.

## Verification before accepting a deployment

1. Require a green **CI Gate**. It runs the pinned native CLI request-history
   regressions (exact user and assistant text, roles, order and repeats across
   live follow-ups, close and restore, failed-call retries and internal
   retries) and the Sandbox Manager and runner checks that reject a changed
   locator. The loopback fixture needs no inference credentials.
2. Check the exact host and API SHA, the reverse Sandbox Manager probe and a
   fresh heartbeat ([deployment reliability](deployment-reliability.md)). A
   working model call does not prove the intended host revision serves jobs.
3. Run the opt-in behavior preflight from the target checkout against the
   provider the deployment's owners use, with a test key you hold:

   ```bash
   CLOUD_AGENT_TEST_API_KEY_FILE=/path/to/test-key \
     uv run python -m deploy.preflight.check_model_context \
     https://provider.example.com --repetitions 3
   ```

   `CLOUD_AGENT_TEST_PROXY` can name an HTTP proxy. The key stays in the test
   process. Each repetition sends five synthetic conversations to
   `deepseek-v4-flash`, so the default makes 15 ordinary, billed calls. The
   check fails on a non-200 response, a stream error, truncation, missing
   facts or a recognized missing-history claim, and also requires thinking
   output for the `adaptive/high` settings it requests. It reports
   `recall_passed` and `thinking_observed` separately. Read each failure: the
   detector may reject a reply that quotes a wrong claim to correct it.
4. In the deployed app, check a new chat, a live follow-up and an idle restore
   keep the same retained sandbox and native locator. If an answer reports
   lost context, compare the outbound request history and settlement evidence
   before blaming persistence.

No deployment workflow runs the preflight, and CI has no inference key.
Repeat it when model routes, the model deployment or CLI pins change.

Code and checks:
[`shared_live_attempt.py`](../../apps/backend/cloud_agent_host/turn/shared_live_attempt.py),
[`runtimes/claude/session.py`](../../apps/backend/cloud_agent_host/runtimes/claude/session.py),
[`shared_session_supervisor.py`](../../apps/backend/cloud_agent_host/supervisor/shared_session_supervisor.py),
[`shared_protocol.py`](../../apps/backend/cloud_agent_shared/shared_protocol.py),
[`check_model_context.py`](../../deploy/preflight/check_model_context.py) and
[`test_claude_driver_context.py`](../../tests/external/test_claude_driver_context.py).
