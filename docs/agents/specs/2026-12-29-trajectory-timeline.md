# When everything in a turn happened

- **Date**: 2026-12-29.
- **Status**: Built. Part 1 is the timeline, part 2 the model requests.

## What it is for

Research on agents reads the stored turns: what the model wrote, which tools it called, how long each took, what ran at the same time and what waited for what. Prompts, answers, tool calls, results, durations and processes were stored. When a tool call, a process or an event began was not, and a model request left no record of its own.

What cannot be recovered later is recorded. What the database can compute from it is not stored.

## Rules for every record

1. **One shape for time.** A thing with a length has `started_at` and `duration_ms`. A thing without one, an event, has `occurred_at`. An end is never stored: it is the sum, and a stored one could disagree with it.
2. **One clock for what the agent does.** Every time read from the agent, its tools and its processes is a reading of the server's monotonic clock, turned into UTC through one pair of readings taken as the turn's stream opens (`TurnClock`). Setting the server's clock during a turn does not reorder or stretch it. The few events the platform writes itself, such as the start of the turn or a Stop, have the writer's own time.
3. **Empty means not known.** It is never zero, and never a guess from another column.
4. **A cut list says so**, in a flag or a count beside it.
5. **Recording never fails a turn.**
6. **Numbers and names only.** The conversation's text stays in the events, where it is masked. The telemetry tables get none of it.

## The parts

| Part | Its one job |
|---|---|
| `observe/turn_clock.py` `TurnClock` | Turn a monotonic reading into the turn's UTC |
| `observe/turn_recorder.py` `TurnRecorder` | Stamp each event as it is read, keep the tool windows, and build the report at the end |
| `runtimes/events.py` `NormalizedEvent` | An event and when it happened. Masking may hold text back, and passes the time on with it |
| `domain/execution.py` `ReportedEvent` | An event as the control plane stores it, in place of a tuple read by position |

The turn's stream only moves frames. It no longer knows how a measurement is made.

## Part 1: the timeline

All columns are nullable. They are empty for every turn that ran before.

| Column | Meaning | Error |
|---|---|---|
| `agent_job_events.occurred_at` | When the server read the event from the agent's output. For an event the server or the control plane wrote itself, when it did | The delay of the agent's own output, and of the pipe |
| `agent_tool_call_resources.started_at` | When the call began. `timing_source` qualifies it together with `duration_ms` | `exact`: the clock bridge to the sandbox. `message`: up to when the call's event was read |
| `agent_process_observations.started_at` | When the guest's kernel created the process | The clock bridge |
| `agent_attempts.deployment_sha` | The control plane's release when it handed the attempt to a server. A server that has not updated yet may still take a turn of a chat it already holds | |

`agent_job_events.created_at` stays what it was, the time the row was stored. Events are sent in batches, so it is later and many rows share one.

A text delta that masking held back has the time of the last piece that completed it.

A process whose start works out to more than an hour before the turn, or to the future, has none: the reading comes from the sandbox.

The report still holds at most 500 tool calls. Past that, `tool_calls_truncated` is set, and the `occurred_at` of the `tool_use` and `tool_result` events still places each call.

Times of two servers agree only as well as their clocks do. Within a turn that does not matter. A retry on another server is a new attempt with its own clock.

## Part 2: model requests

One event of the type `model_request` for each request sent to a model provider, a failed or repeated one included. The meter that already runs beside the agent in the sandbox follows each request to its end and writes the record there.

| Part | Its one job |
|---|---|
| `cloud_agent_shared/model_request.py` | What a record holds: its line, and the check of each field when it is read |
| `model_request_log.py` `RequestLog`, `ModelRequest` | Follow one request, and write its record once |
| `model_passthrough.py`, `protocol_translator.py` | Say when the answer's head, its bytes and its end came. Both use the same `ModelRequest` |
| `request_meter.py` `MeterRecords`, `TurnMeter` | Take the records out of the CLI's error output, and make them the turn's events |

The fields are listed in [operations](../../developer/operations.md#the-request-meter).

**An event and not a table.** The records of a table would be sent with the report at the end of a turn, so a turn that was stopped or whose server died would have none. An event is stored as it happens, and it needs no migration, no new upload and no second masking path.

**The end is stored, not the start.** This is the one exception to the first rule. The record is written when the request ends, and `occurred_at` is when the server read it. The duration is measured inside the sandbox. The start is the difference, so no clock is compared across that boundary.

**Joining.** `response_id` is the provider's own id of the answer. Its logs name it. The `usage_id` of Claude Code's events is the same id, unless the turn is translated, when the CLI gets an id of the translator's own. Codex reports no such id. There a request is matched to the output around it by time.

The records come from inside the sandbox, where the agent could forge them. They are for reading only. Nothing in the platform decides, bills or limits by them. Token counts stay with the `usage` events, which are the record of usage.

A gap in `seq` is a record that never arrived. A request still running when the CLI's process ended leaves neither a record nor a gap, since the meter ends with that process. Past 2,000 requests in a turn a `model_requests_cut` event says that the rest are not kept. A record that arrives between two turns belongs to the next one, with its own time.

The relay outside the sandbox still logs nothing about the requests of an owner's own connection. What is recorded is what the sandbox itself knows, and holds no header but the request id, no address, no key and none of the text.

## Left out

- **The full text sent to the model.** The relay stores none of it, by a rule of `AGENTS.md`.
- **The files as they were after each turn.** Restore points hold them on the server, when they are on.
- **An export for researchers.** It needs decisions about consent and anonymising first.
