# One trajectory

- **Date**: 2026-12-29.
- **Status**: In progress. The owner chose a full redesign over a read model on top of the present storage.
- **Builds on**: the timeline and the model request records ([the request meter](../../developer/operations.md#the-request-meter)).

## Summary

Everything Cloud Agent records about a turn has one shape, a tree of **spans**, made from one append-only log of **records**.

| Word | Meaning |
|---|---|
| **Record** | One line of a turn's log: a span opened, grew, was noted on, or ended. It is written once, as it happens, and never changed |
| **Span** | One thing that happened: an answer, a tool call, a model request, a process. It is what its records add up to |
| **Trajectory** | A turn's spans in order. A conversation's trajectory is its turns' trajectories |

Code writes records and reads spans. Nothing else is stored about what a turn did.

This replaces the event log, the tables of tool calls, processes and attempt resources, and the two statistics caches.

## Why

- **What is known of a turn is in five places**, and nothing reads them together.
- **The same rule is written many times.** Which result answers which tool call is decided in about eight places, with different answers when an id is used twice. Chat and the Trajectory view disagree today on whether some calls failed.
- **Each runtime's own message forms reach the browser.** The web app maps Codex's items itself.
- **An answer is stored twice**, as the pieces streamed while the model wrote it and as the finished message. The pieces are most of the log.
- **The accurate times have no reader.** Every figure uses the time a batch was stored.

## Records

There are four, and every runtime's turn can be written with them.

| Record | Says |
|---|---|
| `open` | A span began: its kind, name, cause and input |
| `grow` | A piece of its text arrived. With `reset`, the piece replaces the text so far |
| `note` | Something was learned about it: tokens, an exit code, an exact time window, CPU |
| `end` | It ended: its state and output. Without an output, the text it grew is its output |

A thing without a length, such as a Stop, is one record: an `open` that carries its end. A process and a request found only afterwards are written the same way.

All but `grow` can also have **`data`**: what the runtime said beside the text, as it said it. It stays in the log with the text. Facts are the few values that readers filter and add up in SQL. A page that shows one step can also show what stands in its `data`, such as the trigger of a compaction.

Each record has `at`, when it happened, on the attempt's one clock. A record without a known time says so by leaving it empty.

## Spans

```python
@dataclass(frozen=True, slots=True)
class Span:
    no: int                       # its number in the attempt
    kind: Kind
    name: str | None              # the tool, the model, the program, the event
    parent: int                   # the span that caused it; 0 is the attempt
    agent: int | None             # the tool call whose subagent did it; None for the main agent
    state: State                  # open, done, failed, stopped
    started_at: datetime | None
    duration_ms: int | None
    clock: Clock                  # exact, read, stored
    facts: Mapping[str, Any]      # small typed values, by kind
    opened: int                   # where in the log it opened, and ended
    ended: int | None
```

| Kind | One of these is | Text |
|---|---|---|
| `stage` | One step of the attempt's start, such as making the container | |
| `answer` | One response of the model, with its usage and the provider's id of it | |
| `thinking` | One block of reasoning | Output |
| `text` | One block of the agent's reply | Output |
| `tool` | One tool call | Input and output |
| `message` | A message the owner sent into the running turn | Input |
| `request` | One request to a model provider | |
| `process` | One process in the sandbox | |
| `event` | Anything else: a sign-in, a compaction, a retry, a Stop | Output |

**`parent` means cause, not containment.** A tool starts while its answer is still being written, and a subagent works on after the call that started it has returned. Times say what overlapped. The parent is known when the span opens and never changes. It is an older span with a lower number, so a cycle is impossible. The control plane's own spans have no cause in the turn.

**Some relations are not a parent.** A process can have run during several calls: its facts list them. A request and its answer are joined by the provider's id, which is known only when the request ends. A join that cannot be made is left empty and never guessed from times.

**The attempt is the root.** Span number 0 is the attempt itself: totals, resources and what was cut are notes on it. They are stored in one row beside the attempt. Tokens stand on answers. Where a runtime counts a whole turn, that count is on the attempt and says up to which span it covers the answers, so a sum never counts one twice.

**Four states are stored.** A span still open in an attempt that is no longer running did not end: `left` if the attempt finished, such as a background command, and `lost` if it was cut off. Both follow from the attempt, so neither is stored, and nothing has to visit the open spans of a crashed turn.

**Facts are a closed list, each with its type.** They are checked once, as a record is read, and what is not on the list is left out. Everything after that, the web app included, can rely on their types, though the values may come from the sandbox. One fact is an object: what the sandbox measured of all the processes of the attempt together, which has a form of its own.

**Which tool call a result belongs to is decided once,** by the recorder on the host, which sees the runtime's own messages in order. If two open calls have one id, neither gets the result.

### Time

A record is an event, so it has `at`. A span has a length, so it has `started_at` and `duration_ms`. A note can replace the window of a span that ended with one that is known better: one measured in the sandbox, or one that the host read where the times are only those of storing. That sets `clock`, and a measured one keeps the first duration in the facts, since the web app shows both. The window of a call that returned while its work went on is another matter. The sandbox measures it up to the return, so it is a fact beside the span's own times. Lengths are whole milliseconds, between the milliseconds the two times lie in, so that a browser and the server agree. Spans are in the order of `opened`, their place in the log. Times order nothing, because the clocks of two machines can disagree.

`exact` is measured in the sandbox, `read` is when the host read it from the agent's output, and `stored` is when the database stored it, which is all that older turns have.

## What it looks like in code

### Recording, on the host

An adapter reads the runtime's own lines and says what they mean. It knows nothing about clocks, pacing, numbers, masking or storage.

```python
match event["type"]:
    case "message_start":
        rec.open("answer", answer, **input_tokens(event))
    case "content_block_delta":
        rec.grow(block, event["delta"]["text"])
    case "message_stop":
        rec.end(answer, "done" if whole else "failed")
```

```python
class TurnRecorder:                 # in the sandbox manager, one per turn
    def open(self, kind, key, *, parent=None, name=None, input=None, **facts) -> None: ...
    def grow(self, key, text, *, reset=False) -> None: ...
    def note(self, key, *, window=None, **facts) -> None: ...
    def end(self, key, state="done", *, output=None, **facts) -> None: ...
    def point(self, name, **facts) -> None: ...
    def close(self, state) -> None: ...

class RecordWriter:                 # in the runner, one per attempt
    def write(self, record) -> None: ...    # mask, bound, number, queue
```

`key` is the runtime's own id. The recorder holds the open spans, so it is the one place that pairs a result with its call.

### Storing, in the control plane

```python
await trajectories.append(claim, records)   # the log and the spans it changes, in one transaction
```

### Reading

```sql
-- How long each tool ran, over a month. No cache, no JSON.
SELECT name, count(*), sum(duration_ms) FROM agent_spans
WHERE kind = 'tool' AND started_at >= now() - interval '30 days' GROUP BY name;
```

One port, `Trajectories`, reads the log and its spans for the pages that show steps:

```python
await trajectories.turn(job_id)                       # its attempts, and what each adds up to
await trajectories.attempt(job_id=…, attempt_id=…)    # one attempt with its spans, without texts
await trajectories.page(job_id=…, before=…)           # the conversation: spans with their texts
await trajectories.news(job_id=…, after=…)            # the records after a place, for a stream
await trajectories.records(job_id=…, attempt_id=…)    # the log as it is stored
```

### In the browser

**History is spans, and what is live is records.** A page of a conversation has its spans with their texts, as the log told of them at one moment. The live stream sends the records after that moment. The same rules add up both, in one small module that Chat and the Trajectory view read. The examples in `tests/fixtures/trajectory` hold it to the rules that the control plane writes by.

| Request | Answer |
|---|---|
| `GET /v1/agent/jobs/{job}/thread/trajectory` | A page: attempts, each with its times, the `seq` its log had reached, and its spans |
| `GET /v1/agent/jobs/{job}/trajectory/stream?after=<attempt>.<seq>` | Server-sent events of one turn |
| `GET /v1/agent/jobs/{job}/attempts/{attempt}/records` | The records of an attempt, or of some of its spans |

- **A page has the newest attempts first, and the spans of an attempt oldest first.** So a conversation opens at its end, and what a reader holds of an attempt is always its beginning, to which records can be added. A page ends after 1,000 spans, or with the one that takes its texts past 4 MB. An attempt that does not fit goes on in the next page with the other spans that its log had opened by its `seq`. A span can say more by then than the log did at that place. The records after it say the same again, which ends in the same span.
- **A span comes with `input`, `output` and `data`.** The first two are its texts; of an open span, `output` is the text it has grown. `data` is everything else its records said by name, a later value in place of an earlier one.
- **An attempt that was over when it was read never changes for a reader.** A conversation that is opened again asks for the attempts after the last of those, with `after`.
- **The stream has three events.** `record` is one record, and its place is the event's id, so a connection that breaks goes on after the last one. `attempt` says how an attempt stands, before the first record of a new one and whenever its state changes. `turn` says how the turn stands, once every record so far was sent. The stream closes after the `turn` that has ended.
- **An attempt says whether its log is `whole`.** One of an earlier release has no log until it is converted, and one that a control plane of each release wrote to has a hole. A page has such an attempt without spans, its stream sends no records of it, and its tool time is unknown. A reader drops what it held of the log, since a new one can number its records differently. It shows the turn's stored messages, and reads on from that attempt the next time. This goes with the events in step 6.
- **A state is told as it is stored.** A span that is still open although its attempt is over was left running, or lost with the attempt. The attempt's own `status` says which, so the reader derives it, and a page and a stream need not agree on when to say so.
- **Some of the log is only read when it is asked for:** processes, requests to a model's provider, and the text that an event grows, such as the output of a runtime. There can be more of these than of all else, and no conversation shows them before a step is opened.

### The context of a request

The Context tab shows what each model request carried. No runtime says that, so it is read from the trajectory, by one rule: a request carries the texts that were there before it in its own attempt, since the last compaction if there was one, and before them what the last attempt of each earlier turn left.

- **A request is an answer.** Its span has the size that the provider counted. An answer that was cut before its size was told is not counted.
- **A span knows how long its texts are**, in characters and in estimated tokens. They are written when the span ends. So the first part of the rule is a running sum over the spans of an attempt, in one place (`storage/_sql/context_steps.py`), and no text is read for it.
- **The totals of an attempt say what it leaves to later requests.** So the second part (`domain/conversation_context.py`) needs one row for each attempt, and a request late in a long conversation costs no more than an early one.
- **What the platform adds to a prompt is an event** named `platform_…`, with its size and without its text.
- **Everything shown has an address.** A request, a carried text and an event are spans, so each opens as the step that it is.

Two ports read it: `ConversationContexts` one conversation, `ContextInsights` all of an owner's in a period.

## The log is the source, and spans are derived

An earlier draft updated the spans in place and kept no log. It was simpler by one table, and it was wrong for this data:

- **Evidence.** What the sandbox sends can be forged. If a false result ends a span and the true one arrives later, one of them is lost. A log keeps both.
- **Mistakes in our own rules.** The statistics' rules have already changed several times. Spans can be derived again from the log. Without a log a mistake is permanent.
- **Live reading.** A cursor over rows that change needs a counter on every write. Two attempts can commit in another order than they count, and a reader would miss one. In a log, a position is the cursor.
- **The record itself.** The Trajectory view shows the records behind a step. They stay.

The log and the spans are written in one transaction, so they cannot disagree. One function, `apply(span, record)`, says what a record does to a span. The control plane uses it to write, the conversion of old turns uses it, and shared examples hold the browser's copy to it.

**One writer sends a host's records, in order.** A record of a span comes before its opening only if the opening was lost.

**A record that does not fit never fails anything.** An `end` for a span that was never opened makes a span that says so. A second `end` stays in the log, and the first one counts.

## Storage

Three tables take the place of six.

| Table | One row is | Written |
|---|---|---|
| `agent_records` | One record: `(attempt_id, seq)`, the span's number, which record it is, `at`, when it was stored, and the rest of it as one JSON value | Once, never changed |
| `agent_spans` | One span: `(attempt_id, no)`, the fields of `Span`, how long its texts are, no text | When it opens, when it ends, when it is noted on |
| `agent_attempt_totals` | What one attempt adds up to: tokens, tool calls, times and what a later request carries of it | In the transaction that ends the attempt, and in any that adds records later |

- **`seq` counts the records of one attempt**, without gaps, under the lock of the attempt's row, which every writer takes first. Only one attempt of a turn can write at a time, so `(attempt, seq)` is a complete cursor.
- **An upload has a number, and the attempt's row holds the last one stored.** A repeated upload is one comparison. A repeated upload is sent unchanged.
- **An upload that only grows texts touches no span**, and it is most of them. The statement that adds the records of any other upload also reads the spans they name. The records are applied in Python, and a second statement writes the spans that changed. The rules therefore exist once on the server, and not a second time in SQL.
- **The control plane numbers its own spans downwards from -1**, so it never waits for the host's numbers. A number below 0 from a host is refused. Spans are shown in the order of `opened`, which both share.
- **The totals only save time.** The same SQL adds up an attempt that has no row, such as one that runs, so a missing row never changes a figure. They need no version, no saved state and no worker of their own.
- **Both tables refer to the attempt and not to the turn.** A reference to the turn would lock it before its conversation, against the order every writer keeps.
- **Notes are indexed by their span.** What the sandbox measured of a call comes minutes after it, so a note can stand anywhere in the log. Without the index, a page of an attempt with 56,000 spans took 24 seconds; with it, 0.2.
- **The pieces stay in the log after the span ends.** They say when each word was written. If their size matters later, those of a span whose `end` has the whole text can go, which is 22% of a large turn. For some of Codex's commands only the pieces have the whole output.

`agent_thread_messages` stays. A turn's first message is stored before any attempt exists, and a fork has messages without attempts. Its reference to an event becomes one to a span.

### Measured

PostgreSQL 16 on a shared machine, with 5.8 million events against 2.6 million spans and 8.3 million records of synthetic turns. A large turn is 200 tools, 100 answers of 50 pieces and 1,000 processes. The transcript copy and the wake-ups were left out of every design.

| | Today | Spans changed in place | Log and spans |
|---|---|---|---|
| Upload of a piece, p50, durable | 1.3 to 1.5 ms | 0.9 to 1.0 ms | 0.9 ms |
| Write-ahead log of a large turn | 7.2 MB | 5.5 MB | 5.4 MB |
| Stored for a large turn | 5.2 MB | 2.9 MB | 4.1 MB |
| Live read | 0.50 ms | 0.12 ms | 0.11 ms |
| Open a conversation of 500 small turns, first page | 138 ms | 24 ms | 31 ms |
| Statistics of 500 large turns, no cache | 38 s | 0.5 s | 0.4 s |
| The same from a cold disk | not measured | 6.3 s | 3.6 s |
| 2,000 attempts of one owner | not measured | 0.8 s | 3 ms from the totals |

- The upload is faster because it is one round trip in place of five. The version described above needs two when a span opens or ends.
- Today's statistics take 18 to 25 ms when their cache is fresh, which is faster than a sum of 500 large turns. The totals keep that case fast.
- The stored size and the statistics of the last column are measured with the facts in the span rows, as designed here. Its other numbers are from a variant without them, which was also 5% smaller and faster from a cold disk (1.5 s). That variant is not used, because every note would have to repeat all earlier ones.
- A cursor from one global sequence missed 19% of the changes when three attempts wrote at once. The counter on the attempt's row missed none.

## From events to records

`EventReader` (`cloud_agent_shared/trajectory/events/reader.py`) makes the records that a host would have written, from the events it stored. It serves until hosts write records, and for the turns from before that.

- **One reader serves every runtime.** Two short stages before it put the lines that hosts stored as they came, Codex's notifications and the bridge's lines of OpenCode and Kilo, into the words of the other events.
- **It keeps no state of its own.** What is open, and which answer a block is part of, it reads from the spans. So a turn read upload by upload has the same log as one read whole, and a restart loses nothing.
- **It runs in the transaction that stores the events, in a savepoint.** An event it cannot read is kept as it came, in a span named `unread`.
- **Every event leaves a record, stored at the same time.** So the store sees when a log lacks an event, for example one that the control plane being replaced stored. A log with a hole looks whole, so the attempt then keeps none, and is read again once it is over. The same goes when the records cannot be written, and for a turn with more than a thousand spans open at once. The check goes by times, and two things escape it during the update that brings it: an event of the old control plane that waited for the new one to write to the same turn, and a report that the old one stored without a process observer. Step 6 finds both, because it compares every log with its events.
- **A resource report adds to the log what the sandbox measured** (`trajectory_resources.py`): the exact window and the use of each call as notes, each process as a span, and the rest as a note on the attempt. A reported call that no event names is kept in that note. A host from before events had times sent only how long a call ran and how far into the turn a process started, so those are counted from the call's and the turn's stored times.
- **A worker converts what has ended.** It looks through all attempts, newest first, for one that has events and no log, or a log older than its last event. It reads each in one transaction, by the same reader, so the log is the one that would have been written as the turn ran.
- **An attempt has the version of the reader that made its log** (`agent_attempts.log_version`). When the reader comes to say more of the same events, its version goes up, and the worker makes the older logs again. The old log is read until the new one takes its place in the same transaction. This goes with the events in step 6.

What the events do not say, the records leave out:

- An answer of Codex, OpenCode or Kilo counts its tokens only after its calls are over. Its end is taken as the start of its last call. Codex runs calls one after another, so there the time that the earlier ones ran is taken off too. The length of an answer thus leaves out the time its tools ran.
- Grok Build, Muse Code and Antigravity do not say where one answer ends. Their texts and calls belong to the attempt.
- OpenCode and Kilo tell a text whole only at the end of the turn. Its length is then up to the end of its answer.
- After the owner's Stop, OpenCode and Kilo tell only the texts of the turn. The first of them ends what was being written.
- A request to a provider is told as it ends, often amid an answer that is not its own. It has its answer's `response_id` where the runtime tells that id, as Claude Code does for turns that are not translated. Otherwise the two are not joined.
- Two subagents that Codex starts at the same moment cannot be told apart until their calls return. What one says before that, and after it, belongs to an event named `agent` in place of its call.
- A background command that an older host saw no end of stays open.

## Boundaries that stay

- Records from the sandbox can be forged. Nothing is decided, billed or limited by them.
- What the control plane does act on today, inside event uploads, leaves the log. The environment's receipt, the sign-in, the list of models and the title become requests of their own.
- Two effects stay in the storing transaction, because they are the conversation: the main agent's text becomes a row of the transcript, and a message sent into the turn leaves the queue.
- Text is masked in the runner before it is uploaded. One text is cut to size after masking, never before.
- The relay stores no owner's request text.
- Spans hold no text, so the admin pages can read them. Text is only in the log.
- Recording never fails a turn. Measurements are sent last, and a failure to store them is logged.

## What goes

| Today | After |
|---|---|
| `agent_job_events` and its stored usage projection | `agent_records` |
| `agent_tool_call_resources`, `agent_process_observations`, `agent_attempt_resources` | Notes and spans, and `agent_attempt_totals` |
| `agent_attempt_thread_stats`, `agent_attempt_context_profiles`, their versions, saved states and worker | `agent_attempt_totals`, and sums over spans |
| `HarnessEvent`, `NormalizedEvent`, `Row`, `ReportedEvent` | The four records |
| Reply previews, delta batching and output pacing, each with its own timing | `TurnRecorder.grow` |
| Pairing of calls and results in eight places, reading of usage in four | The recorder |
| Codex's items mapped in the browser | The Codex adapter |
| The web app's transcript fold, step builders and pairing | One store of spans |

By estimate from reading the code, about 3,000 lines fewer in the control plane and 3,200 in the web app, without tests.

What is shown today stays: every figure, step, drill-down, the records behind a step and the download of the log.

## Order of work

Each step is one or a few pull requests, and leaves the product working. Until step 5 the old tables are complete, so each step can be taken back.

1. **The model**: records, spans, their rules and the shared examples.
2. **The log and the spans as tables**, and the store that appends and reads. The totals come with the statistics that read them, and the number of an upload with the hosts that send it.
3. **From events to records**, as described above. New turns have both. The resource reports become notes and spans of processes, and a worker converts finished turns, one attempt at a time.
4. **Readers move**, one at a time: resources and the admin pages, statistics and usage, then the page and the stream with the web app, then context, commands and files, which link to the page's steps. Each pull request compares old and new answers over the recorded turns and lists every figure that changes, with the reason.
5. **Hosts write records**, one runtime at a time. What the control plane acts on gets its own requests. Runners that still send events are drained first.
6. **The old tables and the converter go.** Before that, `python -m cloud_agent.deployment.check_trajectories` makes the log of every attempt again from its events and reports, and compares each span with the stored one: its times, state, facts and texts. It also looks for each value of an event or a report in the log, without the rules that the log is made by, and names the fields whose values are in no record. The migration first copies the release reasons that are still only in an attempt's `attempt_aborted` event (`release_reason_sql`).

## Decisions

- **The accurate times are used everywhere** once readers move, so some durations change slightly. The upgrade notes say so.
- **Old turns are converted.** Their events are deleted only in step 6, which asks the owner first.
- **Still open:** a longer limit than 4,000 characters for tool results that some runtimes' adapters cut, and an export for researchers, which needs decisions on consent and anonymising. Public formats such as ATIF 2.0 also have steps, tool calls and model metrics, so an export would be a mapping from spans.
