// A log's events folded into transcript rows: a tool result joins its call,
// an answer's pieces grow one row until the complete message replaces it, and
// native reasoning folds into its item. `TranscriptFold` keeps the fold
// between batches, so a running turn folds only what it appended.

import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';
import type { AgentEvent } from '../types';
import { asRecord } from '../trajectory/payload';
import {
  createProtocolProjection,
  notificationHasError,
  rawNotification,
  replyPreviewPiece,
} from '../trajectory/trajectoryProtocol';
import { CompletedAnswers } from '../trajectory/streamedAnswer';
import { BACKGROUND_TASK_ENDED, backgroundTaskId } from './backgroundCommands';
import {
  EMPTY_TOOL_OUTPUT,
  firstText,
  lifecyclePhaseLabel,
  linesOf,
  toDisplayEvent,
} from './events';

/**
 * The span between a tool call and its result, when both carry a time.
 *
 * Message-level by construction: the window opens when the model asked for
 * the call rather than when the sandbox began running it, so it includes
 * whatever thinking preceded execution. Returns an empty object rather than
 * a null field so a row without usable times carries no duration at all.
 */
function durationBetween(
  startedAt: string | null | undefined,
  endedAt: string | null | undefined,
): { durationMs?: number } {
  if (!startedAt || !endedAt) return {};
  const start = Date.parse(startedAt);
  const end = Date.parse(endedAt);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return {};
  return { durationMs: end - start };
}

/** What a result recorded beyond its text, for the call it answers: kept only where recorded. */
function recordedResultFields(
  row: Extract<AgentEvent, { kind: 'tool_result' }>,
): Partial<Extract<AgentEvent, { kind: 'tool_use' }>> {
  return {
    ...(row.truncated ? { outputTruncated: true } : {}),
    ...(row.structuredOutput !== undefined ? { structuredOutput: row.structuredOutput } : {}),
    ...(row.exitCode !== undefined ? { exitCode: row.exitCode } : {}),
  };
}

function nativeItemKey(event: AgentJobEventApi, id: string): string {
  return `${'job_id' in event ? event.job_id : ''}:${event.attempt_id}:${id}`;
}

/** A native item snapshot carries complete channels rather than text deltas. */
function reasoningSnapshot(
  stored: AgentJobEventApi,
  projected: AgentJobEventApi,
): AgentJobEventApi {
  const notification = rawNotification(stored);
  if (!notification || notificationHasError(notification)) return projected;
  const item = asRecord(asRecord(notification.params).item);
  const id = typeof item.id === 'string' ? item.id : '';
  const method = notification.method;
  if (
    item.type !== 'reasoning' ||
    !id ||
    !['item/started', 'item/updated', 'item/completed'].includes(String(method))
  ) {
    return projected;
  }
  const blocks = [
    { channel: 'summary', content: item.summary },
    { channel: 'reasoning', content: item.content },
  ].flatMap(({ channel, content }) => {
    if (!Array.isArray(content)) return [];
    const parts = content.map((value) => (typeof value === 'string' ? value : ''));
    const text = parts.join('\n');
    return text ? [{ channel, text, parts }] : [];
  });
  return {
    ...projected,
    event_type: 'thinking',
    payload: {
      ...projected.payload,
      text: typeof item.text === 'string' ? item.text : '',
      native_item_id: id,
      stream_state: method === 'item/started' ? 'started' : 'snapshot',
      ...(blocks.length ? { reasoning_blocks: blocks } : {}),
    },
  };
}

type ToolUseRow = Extract<AgentEvent, { kind: 'tool_use' }>;
type ThinkingRow = Extract<AgentEvent, { kind: 'thinking' }>;

/** The projected kinds the transcript folds: calls, their results, and reasoning. */
const ACTIVITY_TYPES = ['tool_use', 'tool_result', 'thinking'];

interface ReasoningUpdate {
  text: string;
  channel: string;
  parts?: unknown[];
}

/** What one reasoning record says, per channel: one piece, or a snapshot's blocks. */
function reasoningUpdates(row: ThinkingRow, event: AgentJobEventApi): ReasoningUpdate[] {
  const snapshotBlocks = event.payload?.reasoning_blocks;
  if (!Array.isArray(snapshotBlocks)) {
    return [{ text: row.text, channel: firstText(event.payload, 'stream_channel') || 'summary' }];
  }
  return snapshotBlocks.map((value) => {
    const block = asRecord(value);
    return {
      text: typeof block.text === 'string' ? block.text : '',
      channel: typeof block.channel === 'string' ? block.channel : 'summary',
      parts: Array.isArray(block.parts) ? block.parts : undefined,
    };
  });
}

/** Add an update to an item's channels: a delta extends its part, a snapshot its channel. */
function mergeReasoning(
  channels: Map<string, Map<number, string>>,
  update: ReasoningUpdate,
  delta: boolean,
  params: Record<string, unknown>,
): void {
  if (!delta) {
    channels.set(
      update.channel,
      new Map(
        (update.parts ?? [update.text]).map((text, partIndex) => [
          partIndex,
          typeof text === 'string' ? text : '',
        ]),
      ),
    );
    return;
  }
  const parts = channels.get(update.channel) ?? new Map<number, string>();
  const nativeIndex = update.channel === 'reasoning' ? params.contentIndex : params.summaryIndex;
  const partIndex =
    typeof nativeIndex === 'number' && Number.isInteger(nativeIndex) && nativeIndex >= 0
      ? nativeIndex
      : 0;
  parts.set(partIndex, (parts.get(partIndex) ?? '') + update.text);
  channels.set(update.channel, parts);
}

/**
 * A runtime's own word for the turn it was told to stop, recorded as its
 * error: OpenCode and Kilo's "Aborted", pi's "Request was aborted", a CLI's
 * `AbortError`. Read only in an attempt the owner's Stop ended.
 */
const RUNTIME_ABORT = /\babort(?:ed)?\b|aborterror/i;

/**
 * A row of an attempt the owner's Stop ended (`ownerStopped`), as that stop
 * is said once: the agent's closing `result` is no "Agent finished" milestone,
 * since the work did not finish, and the runtime's report that it was aborted
 * becomes the same "Stopped by you" marker as the platform's own record of the
 * stop, which the fold then shows once (`TranscriptFold.add`). Every other row
 * is kept as it is; null drops the row.
 */
function ownerStopRow(
  row: AgentEvent,
  event: AgentJobEventApi,
  ownerStopped: boolean,
): AgentEvent | null {
  if (!ownerStopped || row.kind !== 'lifecycle' || row.diagnostic) return row;
  if (event.event_type === 'lifecycle' && row.text === 'result') return null;
  const text = row.text.trim();
  if (event.event_type === 'error' && text.length <= 80 && RUNTIME_ABORT.test(text)) {
    const { diagnosticReasons: _reasons, ...marker } = row;
    return { ...marker, text: 'cancelled_by_owner' };
  }
  return row;
}

/**
 * Transcript rows, folded from a log one batch of events at a time.
 *
 * A running turn projects its log again for every event it streams. The fold
 * keeps what folding needs between batches (the rows, where each call and
 * answer stands, the attempts), so an appended event folds into the rows the
 * earlier ones made instead of the whole log being read again.
 *
 * Read whole, a log settles a few facts before any row is made: its attempts
 * and their order, which native items a record identifies, how often each call
 * and result was recorded, and each collaboration call's arguments. An appended
 * event can change one of those for a row already made. `append` then returns
 * null, and the caller folds the whole log into a new fold, which reads it
 * exactly as `displayEvents` does.
 */
export class TranscriptFold {
  /** The rows so far. Folding replaces a row where it stands or appends one. */
  readonly rows: AgentEvent[] = [];
  /** Counts the changes to `rows`, so a caller can tell whether a batch made any. */
  version = 0;
  private readonly job: AgentJobApi | undefined;
  private readonly protocol = createProtocolProjection();
  private readonly ids = new Set<number>();
  private readonly attemptNos = new Map<number, number>();
  private lastAttempt = -Infinity;
  private readonly callCounts = new Map<string, number>();
  private readonly resultCounts = new Map<string, number>();
  private readonly toolsById = new Map<string, number>();
  private readonly lastToolByAttempt = new Map<number, number>();
  private readonly reasoningByItem = new Map<string, number>();
  private readonly reasoningChannelsByItem = new Map<string, Map<string, Map<number, string>>>();
  // The row each answer still being written occupies, by attempt and preview.
  // An answer's first piece has no row yet, and searching back for one read
  // every row before it, once per answer and again for each streamed event.
  private readonly streamingPreviewRows = new Map<string, number>();
  // The answers whose complete message is folded, by attempt and preview.
  private readonly completedAnswers = new CompletedAnswers<true>();
  // How each background task whose end is recorded ended, by attempt and task
  // id, for a call whose result is folded after that end. A task id names a
  // task of its own attempt's process only.
  private readonly endedTasks = new Map<string, string>();

  constructor(job?: AgentJobApi) {
    this.job = job;
  }

  /** The attempts read so far, oldest first. */
  attempts(): number[] {
    return [...this.attemptNos.keys()];
  }

  /**
   * Fold the events appended to the log, in order. Returns each event's
   * protocol projection, or null when the batch changes a row already made.
   */
  append(events: readonly AgentJobEventApi[]): AgentJobEventApi[] | null {
    if (!this.observe(events)) return null;
    const projected = events.map((event) => this.protocol.project(event));
    // Chat has its own answer-preview folding. Project native reasoning and
    // tools without projecting message fragments a second time.
    const activity = new Map<number, AgentJobEventApi>();
    projected.forEach((event, index) => {
      const read = reasoningSnapshot(events[index], event);
      if (ACTIVITY_TYPES.includes(read.event_type)) activity.set(read.id, read);
    });
    if (!this.count(activity.values())) return null;
    for (const storedEvent of events) {
      this.fold(storedEvent, activity.get(storedEvent.id) ?? storedEvent);
    }
    return projected;
  }

  /** Read what the batch says about the whole log; false when that renumbers or rereads a row. */
  private observe(events: readonly AgentJobEventApi[]): boolean {
    const attempts = new Set<number>();
    for (const event of events) {
      // An event read again would be folded twice.
      if (this.ids.has(event.id)) return false;
      if (!this.attemptNos.has(event.attempt_id)) attempts.add(event.attempt_id);
    }
    for (const event of events) this.ids.add(event.id);
    // Attempts are numbered in order: one that sorts before an attempt
    // already numbered would renumber that attempt's rows.
    const added = [...attempts].sort((a, b) => a - b);
    if (added.length > 0 && added[0] < this.lastAttempt) return false;
    for (const id of added) this.attemptNos.set(id, this.attemptNos.size + 1);
    this.lastAttempt = added.at(-1) ?? this.lastAttempt;
    return this.protocol.observe(events);
  }

  /**
   * Count each call and result, and say whether that changes a call already
   * made: a call recorded once can carry its native identity, and one recorded
   * or answered more than once has no result it can be sure of.
   */
  private count(activity: Iterable<AgentJobEventApi>): boolean {
    const before = new Map<string, [number, number]>();
    for (const event of activity) {
      const id = firstText(event.payload, event.event_type === 'tool_use' ? 'id' : 'tool_use_id');
      if (!id) continue;
      const key = `${this.attemptNos.get(event.attempt_id)}:${id}`;
      if (!before.has(key)) before.set(key, this.countsOf(key));
      const counts = event.event_type === 'tool_use' ? this.callCounts : this.resultCounts;
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
    for (const [key, [calls, results]] of before) {
      const [callsNow, resultsNow] = this.countsOf(key);
      if (calls === 0) continue;
      if ((calls === 1) !== (callsNow === 1)) return false;
      if ((calls > 1 || results > 1) !== (callsNow > 1 || resultsNow > 1)) return false;
    }
    return true;
  }

  private countsOf(key: string): [number, number] {
    return [this.callCounts.get(key) ?? 0, this.resultCounts.get(key) ?? 0];
  }

  private fold(storedEvent: AgentJobEventApi, event: AgentJobEventApi): void {
    if (this.foldTaskEnd(event)) return;
    const mapped = toDisplayEvent(event);
    if (!mapped) return;
    const row = ownerStopRow(
      { ...mapped, attemptNo: this.attemptNos.get(event.attempt_id) } as AgentEvent,
      event,
      this.endedByOwnerStop(event.attempt_id),
    );
    if (!row) return;
    if (row.kind === 'tool_use') return this.addCall(row, event);
    if (row.kind === 'tool_result' && this.foldResult(row, storedEvent)) return;
    if (row.kind === 'message' && row.previewId && this.foldAnswer(row, event)) return;
    if (row.kind === 'thinking' && this.foldReasoning(row, event, storedEvent)) return;
    this.add(row);
  }

  private addCall(row: ToolUseRow, event: AgentJobEventApi): void {
    const key = `${row.attemptNo}:${row.id}`;
    if (event.payload?.native_tool_request === true && row.id && this.callCounts.get(key) === 1) {
      row.activityKey = `${event.attempt_id}:${row.id}`;
    }
    if (row.id && ((this.callCounts.get(key) ?? 0) > 1 || (this.resultCounts.get(key) ?? 0) > 1))
      row.resultState = 'unknown';
    row.resultState ??= row.outputIsError
      ? 'failed'
      : row.output !== undefined
        ? 'received'
        : this.awaitsResult(event)
          ? 'waiting'
          : 'not_recorded';
    Object.assign(row, this.ownerStop(event.attempt_id, row.resultState));
    const rowIndex = this.push(row);
    if (row.id) this.toolsById.set(key, rowIndex);
    if (row.attemptNo !== undefined) this.lastToolByAttempt.set(row.attemptNo, rowIndex);
  }

  /** Whether the call belongs to the job's live attempt, so its result may still arrive. */
  private awaitsResult(event: AgentJobEventApi): boolean {
    const job = this.job;
    return (
      job !== undefined && job.state === 'running' && job.current_attempt_id === event.attempt_id
    );
  }

  /**
   * Whether the owner's Stop ended this attempt: the owner asked the job to
   * stop, this is the attempt that ran last, and the job did not finish
   * anyway. A Stop that came too late leaves a finished turn as it was.
   */
  private endedByOwnerStop(attemptId: number): boolean {
    const job = this.job;
    return (
      job?.cancel_requested === true &&
      job.current_attempt_id === attemptId &&
      job.state !== 'succeeded'
    );
  }

  /**
   * `stoppedByOwner` for a call of this attempt that ended as `state`, when
   * the owner's Stop ended it. The job says the owner asked it to stop and
   * which attempt ran last; the call was then cancelled, or had no result when
   * that attempt ended. A call still waiting stays waiting until the attempt
   * settles.
   */
  private ownerStop(
    attemptId: number,
    state: ToolUseRow['resultState'],
  ): Pick<ToolUseRow, 'stoppedByOwner'> {
    const job = this.job;
    const stopped =
      (state === 'cancelled' || state === 'not_recorded') &&
      job?.cancel_requested === true &&
      job.current_attempt_id === attemptId;
    return stopped ? { stoppedByOwner: true } : {};
  }

  private foldResult(
    row: Extract<AgentEvent, { kind: 'tool_result' }>,
    storedEvent: AgentJobEventApi,
  ): boolean {
    const targetIndex = row.toolUseId
      ? this.toolsById.get(`${row.attemptNo}:${row.toolUseId}`)
      : row.attemptNo === undefined
        ? undefined
        : this.lastToolByAttempt.get(row.attemptNo);
    const target = targetIndex === undefined ? undefined : this.rows[targetIndex];
    if (
      targetIndex === undefined ||
      target?.kind !== 'tool_use' ||
      target.output ||
      target.resultState === 'unknown' ||
      (row.parentToolUseId && row.parentToolUseId !== target.parentToolUseId)
    )
      return false;
    // A call without a result was marked stopped as it was read; its result decides now.
    const { stoppedByOwner: _unanswered, ...call } = target;
    const resultState = row.cancelled
      ? 'cancelled'
      : row.skipped
        ? 'skipped'
        : row.isError
          ? 'failed'
          : 'received';
    this.replace(
      targetIndex,
      this.withTaskEnd({
        ...call,
        output: row.text ? linesOf(storedEvent, row.text) : [EMPTY_TOOL_OUTPUT],
        outputIsError: row.isError,
        ...recordedResultFields(row),
        resultState,
        ...this.ownerStop(storedEvent.attempt_id, resultState),
        // Folding is where the pair still exists. Downstream only sees the
        // surviving tool_use row, so a consumer that wanted to time the
        // call — the turn footer does — would find nothing left to pair
        // with and render every call as unfinished. The window is resolved
        // here, while both ends are in hand.
        ...durationBetween(target.at, row.at),
      }),
    );
    return true;
  }

  /**
   * A background task's recorded end has no row of its own: it marks the
   * call that started the task. That call's result is usually folded first;
   * if the end came first, `withTaskEnd` marks the call as its result folds.
   */
  private foldTaskEnd(event: AgentJobEventApi): boolean {
    const payload = event.payload ?? {};
    if (event.event_type !== 'lifecycle' || payload.phase !== BACKGROUND_TASK_ENDED) return false;
    const taskId = firstText(payload, 'task_id');
    const status = firstText(payload, 'status');
    if (!taskId || !status) return true;
    const attemptNo = this.attemptNos.get(event.attempt_id);
    this.endedTasks.set(`${attemptNo}:${taskId}`, status);
    const index = this.rows.findLastIndex(
      (candidate) => candidate.attemptNo === attemptNo && backgroundTaskId(candidate) === taskId,
    );
    const row = this.rows[index];
    if (row?.kind === 'tool_use') this.replace(index, { ...row, backgroundEnd: status });
    return true;
  }

  /** The call, marked with how its background task ended when that end is already recorded. */
  private withTaskEnd(row: ToolUseRow): ToolUseRow {
    const taskId = backgroundTaskId(row);
    const status =
      taskId === undefined ? undefined : this.endedTasks.get(`${row.attemptNo}:${taskId}`);
    return status ? { ...row, backgroundEnd: status } : row;
  }

  /**
   * Pieces of an answer grow one row, and the complete message takes that
   * row's place. True when the row needs no place of its own.
   *
   * Pieces merge by preview id. A piece of an answer whose complete message is
   * already folded adds nothing to it (see `CompletedAnswers`). A blank piece
   * starts no row either, which would show an empty answer.
   */
  private foldAnswer(row: Extract<AgentEvent, { kind: 'message' }>, event: AgentJobEventApi) {
    const previewKey = `${row.attemptNo}:${row.previewId}`;
    if (!row.streaming) this.completedAnswers.complete(previewKey, true);
    else if (this.completedAnswers.answerOf(previewKey)) return true;
    const previewIndex = this.streamingPreviewRows.get(previewKey);
    const preview = previewIndex === undefined ? undefined : this.rows[previewIndex];
    if (previewIndex === undefined || preview?.kind !== 'message') {
      return row.streaming === true && !row.text.trim();
    }
    // The first piece's id stays the row's identity, live and on reload,
    // so completing the answer never moves the reading anchor.
    this.replace(
      previewIndex,
      !row.streaming
        ? { ...row, sourceEventId: preview.sourceEventId }
        : replyPreviewPiece(event)?.reset
          ? { ...preview, text: row.text }
          : { ...preview, text: preview.text + row.text },
    );
    if (!row.streaming) this.streamingPreviewRows.delete(previewKey);
    return true;
  }

  /** Fold native reasoning into its item's row; true when the row needs no place of its own. */
  private foldReasoning(row: ThinkingRow, event: AgentJobEventApi, storedEvent: AgentJobEventApi) {
    const nativeId = firstText(event.payload, 'native_item_id');
    if (nativeId) {
      this.foldNativeReasoning(row, event, storedEvent, nativeItemKey(event, nativeId));
      return true;
    }
    // Empty runtime statuses may repeat; recorded text blocks stay distinct.
    const previous = this.rows[this.rows.length - 1];
    return (
      !row.text.trim() &&
      previous?.kind === 'thinking' &&
      !previous.text.trim() &&
      previous.attemptNo === row.attemptNo
    );
  }

  private foldNativeReasoning(
    row: ThinkingRow,
    event: AgentJobEventApi,
    storedEvent: AgentJobEventApi,
    key: string,
  ): void {
    const index = this.reasoningByItem.get(key);
    const previous = index === undefined ? undefined : this.rows[index];
    const target = previous?.kind === 'thinking' ? previous : row;
    const channels =
      this.reasoningChannelsByItem.get(key) ?? new Map<string, Map<number, string>>();
    this.reasoningChannelsByItem.set(key, channels);
    const params = asRecord(rawNotification(storedEvent)?.params);
    const delta = event.payload?.stream_state === 'delta';
    for (const update of reasoningUpdates(row, event)) {
      if (update.text) mergeReasoning(channels, update, delta, params);
    }
    const blocks = [...channels].map(([channel, parts]) => ({
      channel,
      text: [...parts]
        .sort(([left], [right]) => left - right)
        .map(([, text]) => text)
        .join('\n'),
    }));
    const folded = {
      ...target,
      text: blocks.map((block) => block.text).join('\n\n'),
      ...(blocks.length ? { reasoningBlocks: blocks } : {}),
    };
    if (index === undefined) this.reasoningByItem.set(key, this.push(folded));
    else this.replace(index, folded);
  }

  private add(row: AgentEvent): void {
    // Same for a milestone repeated back to back: the platform's "started" and
    // the CLI's "init" both mean "setting up environment", so they rendered as
    // two identical ticked-off steps.
    const previous = this.rows[this.rows.length - 1];
    // Retries of one request are one status that changes: the latest notice
    // takes the row's place and the first notice's id stays the row's
    // identity, live and on reload, so the reading anchor never moves.
    if (
      row.kind === 'model_retry' &&
      previous?.kind === 'model_retry' &&
      previous.attemptNo === row.attemptNo
    ) {
      this.replace(this.rows.length - 1, {
        ...row,
        notices: (previous.notices ?? 1) + 1,
        sourceEventId: previous.sourceEventId,
      });
      return;
    }
    if (
      row.kind === 'lifecycle' &&
      previous?.kind === 'lifecycle' &&
      lifecyclePhaseLabel(previous.text).text === lifecyclePhaseLabel(row.text).text
    ) {
      return;
    }
    const index = this.push(row);
    if (row.kind === 'message' && row.streaming === true && row.previewId)
      this.streamingPreviewRows.set(`${row.attemptNo}:${row.previewId}`, index);
  }

  private push(row: AgentEvent): number {
    this.version += 1;
    return this.rows.push(row) - 1;
  }

  private replace(index: number, row: AgentEvent): void {
    this.version += 1;
    this.rows[index] = row;
  }
}

/** Preserve attempt boundaries and fold updates into their recorded activity. */
export function displayEvents(events: AgentJobEventApi[], job?: AgentJobApi): AgentEvent[] {
  const fold = new TranscriptFold(job);
  // A new fold reads its first batch whole, so it never asks to start again.
  fold.append(events);
  return fold.rows;
}

/** A delegated agent's recorded identity: the call that started it and its Codex threads. */
interface SubagentOwner {
  callId?: string;
  threads: readonly string[];
}

/**
 * Whether a record's owner fields assign it to this subagent: to the
 * delegating call (`callId`) or, for Codex, to one of the threads that call
 * started.
 */
export function ownedBySubagent(
  payload: Record<string, unknown> | null | undefined,
  owner: SubagentOwner,
): boolean {
  const parent = firstText(payload ?? {}, 'parent_tool_use_id');
  const thread = firstText(payload ?? {}, 'agent_thread_id');
  // One call may start several threads, and each thread's records name that
  // call. Once the threads are known, a record belongs to its own thread.
  if (thread && owner.threads.length) return owner.threads.includes(thread);
  return Boolean(parent) && parent === owner.callId;
}

/**
 * One subagent's own transcript, read as if that subagent were the
 * conversation: the records `ownedBySubagent` assigns to it. Its turn
 * milestones stay runtime bookkeeping rather than rows.
 */
export function subagentDisplayEvents(
  events: AgentJobEventApi[],
  owner: SubagentOwner,
  job?: AgentJobApi,
): AgentEvent[] {
  const own = events.flatMap((event) => {
    const payload = event.payload ?? {};
    if (!ownedBySubagent(payload, owner)) return [];
    const { parent_tool_use_id: _parent, agent_thread_id: _thread, ...rest } = payload;
    return [{ ...event, payload: rest }];
  });
  return displayEvents(own, job).filter((row) => row.kind !== 'lifecycle');
}
