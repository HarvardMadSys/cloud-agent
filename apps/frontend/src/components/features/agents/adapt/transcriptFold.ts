import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';
import type { AgentEvent, ToolUseEvent } from '../types';
import { asRecord } from '@/lib/record';
import {
  createProtocolProjection,
  notificationHasError,
  rawNotification,
  replyPreviewPiece,
} from '../trajectory/trajectoryProtocol';
import { CompletedAnswers } from '../trajectory/streamedAnswer';
import { BACKGROUND_TASK_ENDED, startedTaskId } from './backgroundCommands';
import {
  EMPTY_TOOL_OUTPUT,
  firstText,
  lifecyclePhaseLabel,
  startedUnderGoal,
  linesOf,
  toDisplayEvent,
} from './events';

/**
 * Message-level: the window opens when the model asked for the call, so it includes the thinking
 * before the sandbox ran it.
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

function recordedResultFields(
  row: Extract<AgentEvent, { kind: 'tool_result' }>,
): Partial<ToolUseEvent> {
  return {
    ...(row.truncated ? { outputTruncated: true } : {}),
    ...(row.structuredOutput !== undefined ? { structuredOutput: row.structuredOutput } : {}),
    ...(row.exitCode !== undefined ? { exitCode: row.exitCode } : {}),
  };
}

function nativeItemKey(event: AgentJobEventApi, id: string): string {
  return `${'job_id' in event ? event.job_id : ''}:${event.attempt_id}:${id}`;
}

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

type ThinkingRow = Extract<AgentEvent, { kind: 'thinking' }>;

const ACTIVITY_TYPES = ['tool_use', 'tool_result', 'thinking'];

interface ReasoningUpdate {
  text: string;
  channel: string;
  parts?: unknown[];
}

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
 * A runtime's own word for a turn it was told to stop: OpenCode and Kilo's "Aborted", pi's
 * "Request was aborted", a CLI's `AbortError`.
 */
const RUNTIME_ABORT = /\babort(?:ed)?\b|aborterror/i;

/**
 * A row of an attempt the owner's Stop ended: the closing `result` is no "Agent finished"
 * milestone, and the runtime's abort report becomes the "Stopped by you" marker. Null drops the
 * row.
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
    return { ...row, text: 'cancelled_by_owner' };
  }
  return row;
}

/**
 * Transcript rows, folded from a log one batch at a time, so a running turn folds only what it
 * appended. An appended event can change a fact an earlier row was made from (attempt order,
 * native identity, call counts); `append` then returns null and the caller folds the whole log
 * into a new fold.
 */
export class TranscriptFold {
  readonly rows: AgentEvent[] = [];
  version = 0;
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
  // The row each unfinished answer occupies, by attempt and preview: searching back for it read
  // every earlier row for each streamed event.
  private readonly streamingPreviewRows = new Map<string, number>();
  private readonly completedAnswers = new CompletedAnswers<true>();
  // How each ended background task ended, by attempt and task id: a task id is unique only within
  // its attempt's process.
  private readonly endedTasks = new Map<string, { status: string; at?: string | null }>();
  private readonly attemptsUnderGoal = new Set<number>();

  constructor(private readonly job?: AgentJobApi) {}

  attempts(): number[] {
    return [...this.attemptNos.keys()];
  }

  /** Fold the events appended to the log; null when the batch changes a row already made. */
  append(events: readonly AgentJobEventApi[]): AgentJobEventApi[] | null {
    if (!this.observe(events)) return null;
    const projected = events.map((event) => this.protocol.project(event));
    // The rows fold answer pieces themselves, so message fragments are not projected a second
    // time.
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

  /** Read what the batch says about the whole log; false when that changes a row already made. */
  private observe(events: readonly AgentJobEventApi[]): boolean {
    const attempts = new Set<number>();
    for (const event of events) {
      if (this.ids.has(event.id)) return false;
      if (!this.attemptNos.has(event.attempt_id)) attempts.add(event.attempt_id);
    }
    for (const event of events) this.ids.add(event.id);
    // An attempt that sorts before one already numbered would renumber its rows.
    const added = [...attempts].sort((a, b) => a - b);
    if (added.length > 0 && added[0] < this.lastAttempt) return false;
    for (const id of added) this.attemptNos.set(id, this.attemptNos.size + 1);
    this.lastAttempt = added.at(-1) ?? this.lastAttempt;
    return this.protocol.observe(events);
  }

  /**
   * Count each call and result; true when that changes a call already made. Only a call recorded
   * once can carry its native identity, and only one answered once is sure of its result.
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
    if (startedUnderGoal(event)) this.attemptsUnderGoal.add(event.attempt_id);
    const mapped = toDisplayEvent(event);
    if (!mapped) return;
    if (mapped.kind === 'message' && this.attemptsUnderGoal.has(event.attempt_id))
      mapped.underGoal = true;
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

  private addCall(row: ToolUseEvent, event: AgentJobEventApi): void {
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

  private awaitsResult(event: AgentJobEventApi): boolean {
    return this.job?.state === 'running' && this.job.current_attempt_id === event.attempt_id;
  }

  /** A Stop that came too late leaves a finished turn as it was. */
  private endedByOwnerStop(attemptId: number): boolean {
    return this.ownerAskedToStop(attemptId) && this.job?.state !== 'succeeded';
  }

  private ownerAskedToStop(attemptId: number): boolean {
    return this.job?.cancel_requested === true && this.job.current_attempt_id === attemptId;
  }

  /**
   * `stoppedByOwner` for a call that was cancelled, or had no result when the stopped attempt
   * ended.
   */
  private ownerStop(
    attemptId: number,
    state: ToolUseEvent['resultState'],
  ): Pick<ToolUseEvent, 'stoppedByOwner'> {
    return (state === 'cancelled' || state === 'not_recorded') && this.ownerAskedToStop(attemptId)
      ? { stoppedByOwner: true }
      : {};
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
        ...durationBetween(target.at, row.at),
      }),
    );
    return true;
  }

  /**
   * Mark the call that started a background task with the task's end. If the end came first,
   * `withTaskEnd` marks the call as its result folds.
   */
  private foldTaskEnd(event: AgentJobEventApi): boolean {
    const payload = event.payload ?? {};
    if (event.event_type !== 'lifecycle' || payload.phase !== BACKGROUND_TASK_ENDED) return false;
    const taskId = firstText(payload, 'task_id');
    const status = firstText(payload, 'status');
    if (!taskId || !status) return true;
    const attemptNo = this.attemptNos.get(event.attempt_id);
    this.endedTasks.set(`${attemptNo}:${taskId}`, { status, at: event.created_at });
    const index = this.rows.findLastIndex(
      (candidate) => candidate.attemptNo === attemptNo && startedTaskId(candidate) === taskId,
    );
    const row = this.rows[index];
    if (row?.kind === 'tool_use') this.replace(index, this.withTaskEnd(row));
    return true;
  }

  private withTaskEnd(row: ToolUseEvent): ToolUseEvent {
    const taskId = startedTaskId(row);
    const end =
      taskId === undefined ? undefined : this.endedTasks.get(`${row.attemptNo}:${taskId}`);
    if (!end) return row;
    const { durationMs: backgroundMs } = durationBetween(row.at, end.at);
    return {
      ...row,
      backgroundEnd: end.status,
      ...(backgroundMs === undefined ? {} : { backgroundMs }),
    };
  }

  /**
   * Pieces of an answer grow one row and the complete message takes its place; true when the row
   * needs no place of its own.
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
    // The first piece's id stays the row's identity, so completing the answer never moves the
    // reading anchor.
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
    // The platform's "started" and the CLI's "init" can say the same thing back to back.
    const previous = this.rows[this.rows.length - 1];
    // Retries of one request are one changing status, which keeps the first notice's id for the
    // reading anchor.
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

export function displayEvents(events: AgentJobEventApi[], job?: AgentJobApi): AgentEvent[] {
  const fold = new TranscriptFold(job);
  fold.append(events);
  return fold.rows;
}

interface SubagentOwner {
  callId?: string;
  threads: readonly string[];
}

export function ownedBySubagent(
  payload: Record<string, unknown> | null | undefined,
  owner: SubagentOwner,
): boolean {
  const parent = firstText(payload ?? {}, 'parent_tool_use_id');
  const thread = firstText(payload ?? {}, 'agent_thread_id');
  // One call may start several threads, and each thread's records name that call.
  if (thread && owner.threads.length) return owner.threads.includes(thread);
  return Boolean(parent) && parent === owner.callId;
}

/** One subagent's own transcript, read as if that subagent were the conversation. */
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
