// One builder per kind of step. Each makes a new step from its records and
// touches nothing else; the handlers decide where the step goes and which
// later records join it.

import { translate } from '@/lib/i18n/translate';
import { harnessOf } from './harnessInventory';
import { asRecord, asText, isTruncatedPayload } from './payload';
import { preview, toTrajectory, type TrajectoryRow } from './trajectory';
import { isRuntimeNotification, notificationHasError, rawNotification } from './trajectoryProtocol';
import type {
  HarnessInventory,
  StepTiming,
  StoredEvent,
  TrajectoryStep,
  TurnContext,
} from './trajectorySteps';
import type { CallIndex } from './trajectoryStepPasses';
import {
  blockOf,
  resultFailed,
  resultTextOf,
  resultView,
  statusOfTool,
  timingOf,
} from './trajectoryStepRecords';
import { assistantKeyOf, jobIdOf, scopeOf, toolStepKey, turnNoOf } from './trajectoryStepIdentity';
import { stepName, type StepLabel } from './trajectoryStepText';
import { OUTCOME_LABEL, OUTCOME_STATUS, outcomeDetail, type StepOutcome } from './runOutcome';

/** A turn's prompt, from the context or from its input record. */
export function userStep(
  key: string,
  jobId: string,
  turnNo: number,
  text: string,
  at: string | null,
  event?: StoredEvent,
): TrajectoryStep {
  return {
    key,
    kind: 'user',
    jobId,
    turnNo,
    attemptId: event?.attempt_id ?? 0,
    stepNo: 0,
    anchorEventId: event?.id ?? 0,
    sourceEvents: event ? [event] : [],
    lane: 'input',
    actor: 'user',
    ...stepName('user'),
    detail: preview(text),
    inputText: text,
    at,
    isError: false,
    status: 'recorded',
    truncated: false,
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
  };
}

/**
 * A message the owner sent into the running turn, as a user step of its own
 * where the turn took it. `numberSteps` says which step that was during.
 */
export function steerStep(event: StoredEvent, payload: Record<string, unknown>): TrajectoryStep {
  const jobId = jobIdOf(event);
  const key = `steer:${jobId}:${event.attempt_id}:${event.id}`;
  const text = asText(payload.text);
  return {
    ...userStep(key, jobId, turnNoOf(event), text, event.created_at ?? null, event),
    ...stepName('steer'),
    truncated: isTruncatedPayload(payload),
    steer: { duringStep: null },
  };
}

/** A native message, or an answer still being written, from its first record. */
export function assistantStep(
  event: StoredEvent,
  usageId: string,
  context: TurnContext,
): TrajectoryStep {
  const key = assistantKeyOf(event, usageId);
  const block = blockOf(event);
  const payload = asRecord(event.payload);
  const streaming = typeof payload.stream_state === 'string';
  if (block && streaming) block.channel = asText(payload.stream_channel) || 'summary';
  return {
    key,
    kind: 'assistant',
    jobId: jobIdOf(event),
    turnNo: turnNoOf(event),
    attemptId: event.attempt_id,
    stepNo: 0,
    anchorEventId: event.id,
    sourceEvents: [event],
    lane: 'model',
    actor: 'assistant',
    ...stepName(block?.type === 'thinking' ? 'thinking' : 'assistant'),
    detail: block ? preview(block.text) : '',
    at: event.created_at ?? null,
    isError: false,
    status: streaming
      ? context.isAttemptActive(jobIdOf(event), event.attempt_id)
        ? 'waiting'
        : 'recorded'
      : block?.type === 'text'
        ? 'completed'
        : 'recorded',
    truncated: isTruncatedPayload(asRecord(event.payload)),
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    ...(typeof payload.native_item_id === 'string'
      ? { nativeItemId: payload.native_item_id }
      : usageId
        ? { nativeMessageId: usageId }
        : {}),
    ...(streaming ? { streaming: true } : {}),
    blocks: block ? [block] : [],
    toolKeys: [],
  };
}

/** A call, with the results and output its scope and id index under it. */
export function toolStep(
  event: StoredEvent,
  calls: CallIndex,
  context: TurnContext,
): TrajectoryStep {
  const payload = asRecord(event.payload);
  const callId = asText(payload.id);
  const toolName = asText(payload.name || payload.tool);
  const key = toolStepKey(event, callId);
  const hasInput = Object.prototype.hasOwnProperty.call(payload, 'input');
  const resultEvents = calls.resultsByCall.get(`${scopeOf(event)}:${callId}`) ?? [];
  const outputs = calls.outputByCall.get(`${scopeOf(event)}:${callId}`) ?? [];
  // A call id stored twice, or a call answered more than once, leaves the
  // pairing unverified. The records are all kept, but a status and a duration
  // would be claims about a pairing the platform cannot prove, so neither is
  // computed: the step reports what it can, which is that the records exist.
  const repeatedCall =
    callId !== '' && (calls.callCounts.get(`${scopeOf(event)}:${callId}`) ?? 0) > 1;
  const ambiguous = repeatedCall || resultEvents.length > 1;
  const timing = toolTiming(event, payload, ambiguous, resultEvents);
  return {
    key,
    kind: 'tool',
    jobId: jobIdOf(event),
    turnNo: turnNoOf(event),
    attemptId: event.attempt_id,
    stepNo: 0,
    anchorEventId: event.id,
    // The call record leads; its answers stay reachable through the same
    // step, which is what Raw, Result and the truncation marker read.
    sourceEvents: [event, ...outputs, ...resultEvents],
    lane: 'tools',
    actor: 'tool',
    ...toolLabel(payload, toolName),
    detail: preview(hasInput ? payload.input : (payload.detail ?? payload.text)),
    at: event.created_at ?? null,
    isError:
      payload.is_error === true ||
      resultEvents.some((item) => resultFailed(asRecord(item.payload))),
    status: ambiguous ? 'unknown' : statusOfTool(event, resultEvents[0], context),
    truncated:
      isTruncatedPayload(payload) ||
      resultEvents.some((item) => isTruncatedPayload(asRecord(item.payload))),
    timing,
    callId,
    ...toolCallFields(payload, toolName, hasInput),
    ...toolOutcomeFields(event, payload, resultEvents, outputs, repeatedCall),
  };
}

/**
 * A call's interval: none past its start for an ambiguous pairing, and none at
 * all for a call recorded only by its completion.
 */
function toolTiming(
  event: StoredEvent,
  payload: Record<string, unknown>,
  ambiguous: boolean,
  resultEvents: StoredEvent[],
): StepTiming {
  const timing: StepTiming = ambiguous
    ? { source: null, startedAt: event.created_at ?? null, finishedAt: null, durationMs: null }
    : timingOf(event, resultEvents[0]);
  if (payload.native_tool_completion_only === true) {
    timing.source = null;
    timing.startedAt = null;
    timing.finishedAt = null;
    timing.durationMs = null;
  }
  return timing;
}

/** A call's name: Shell for a Codex command, the recorded name, or the unnamed-tool name. */
function toolLabel(
  payload: Record<string, unknown>,
  toolName: string,
): { label: string; labelKey?: StepLabel } {
  return payload.name === 'commandExecution'
    ? stepName('shell')
    : toolName
      ? { label: toolName }
      : stepName('unnamedTool');
}

/** What a call recorded about itself: its name, its MCP server and its arguments. */
function toolCallFields(
  payload: Record<string, unknown>,
  toolName: string,
  hasInput: boolean,
): Partial<TrajectoryStep> {
  return {
    // Only a name the call recorded: a view names an unnamed call itself.
    ...(toolName ? { toolName } : {}),
    ...(typeof payload.mcp_server === 'string' && payload.mcp_server
      ? { mcpServer: payload.mcp_server }
      : {}),
    ...(hasInput ? { payloadValue: payload.input } : {}),
    ...(!hasInput && payload.detail !== undefined
      ? { payloadPreview: preview(payload.detail, 200) }
      : {}),
  };
}

/** What answered a call: its result, its streamed output, and whether the pairing is unproven. */
function toolOutcomeFields(
  event: StoredEvent,
  payload: Record<string, unknown>,
  resultEvents: StoredEvent[],
  outputs: StoredEvent[],
  repeatedCall: boolean,
): Partial<TrajectoryStep> {
  return {
    ...(resultEvents.length
      ? { result: resultView(resultEvents) }
      : payload.native_tool_status && payload.output !== undefined
        ? { result: resultView([event]) }
        : {}),
    ...(outputs.length
      ? { outputPreview: outputs.map((item) => asText(asRecord(item.payload).text)).join('') }
      : {}),
    ...(repeatedCall ? { ambiguity: 'duplicate_call' as const } : {}),
    ...(resultEvents.length > 1 ? { ambiguity: 'duplicate_result' as const } : {}),
  };
}

/** A result whose call is not recorded, kept as a step of its own. */
export function orphanResultStep(
  event: StoredEvent,
  payload: Record<string, unknown>,
  callId: string,
): TrajectoryStep {
  return {
    key: `tool-result:${jobIdOf(event)}:${event.attempt_id}:${event.id}`,
    kind: 'tool',
    jobId: jobIdOf(event),
    turnNo: turnNoOf(event),
    attemptId: event.attempt_id,
    stepNo: 0,
    anchorEventId: event.id,
    sourceEvents: [event],
    lane: 'tools',
    actor: 'tool',
    ...stepName('toolResult'),
    detail: preview(resultTextOf(payload)),
    at: event.created_at ?? null,
    isError: resultFailed(payload),
    status: payload.native_tool_status === 'skipped' ? 'skipped' : 'recorded',
    truncated: isTruncatedPayload(payload),
    timing: timingOf(undefined, event),
    ...(callId ? { callId } : {}),
    result: resultView([event]),
  };
}

/** What a record that is no prompt, message or call says about itself. */
export interface RecordReading {
  row: TrajectoryRow;
  harness: HarnessInventory | null;
  /** The Codex notification a `raw` record stores. */
  notification: Record<string, unknown> | null;
  lifecycleFailure: boolean;
  /** Runtime bookkeeping, which shares one log step per attempt. */
  runtimeNotification: boolean;
  diagnostic: boolean;
}

/** Read a record that is no prompt, message or call, before its step is made or joined. */
export function readRecord(event: StoredEvent, payload: Record<string, unknown>): RecordReading {
  const row = toTrajectory([event])[0];
  const harness = harnessOf(payload);
  const notification = rawNotification(event);
  const lifecycleFailure =
    event.event_type === 'lifecycle' &&
    (row.isError ||
      Boolean(payload.error) ||
      payload.status === 'failed' ||
      payload.status === 'error' ||
      payload.phase === 'failed');
  const runtimeNotification =
    (notification !== null && isRuntimeNotification(notification)) ||
    event.event_type === 'tool_output';
  const diagnostic =
    runtimeNotification ||
    event.event_type === 'usage' ||
    (event.event_type === 'lifecycle' && !lifecycleFailure);
  return { row, harness, notification, lifecycleFailure, runtimeNotification, diagnostic };
}

/** A record that is no prompt, message or call, as the first of its step. */
export function eventStep(
  event: StoredEvent,
  payload: Record<string, unknown>,
  key: string,
  reading: RecordReading,
): TrajectoryStep {
  const { row, harness, notification, lifecycleFailure, runtimeNotification, diagnostic } = reading;
  const protocolError = notification !== null && notificationHasError(notification);
  return {
    key,
    kind: 'event',
    jobId: jobIdOf(event),
    turnNo: turnNoOf(event),
    attemptId: event.attempt_id,
    stepNo: 0,
    anchorEventId: event.id,
    sourceEvents: [event],
    lane: row.lane,
    actor: row.actor,
    ...(runtimeNotification
      ? stepName('runtimeRecords')
      : { label: notification ? asText(notification.method) : row.label }),
    detail: recordDetail(reading),
    at: event.created_at ?? null,
    isError: row.isError || protocolError || lifecycleFailure,
    status:
      event.event_type === 'error' || protocolError || lifecycleFailure ? 'failed' : 'recorded',
    truncated: isTruncatedPayload(payload),
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    ...(harness ? { harness } : {}),
    ...(diagnostic ? { diagnostic: true } : {}),
  };
}

/**
 * The host's count of an attempt's failed calls, as the step that ends the
 * run: named by how the turn's row says the run ended, with the count beside
 * it. Each call already shows that it failed, so only a run that failed is
 * drawn as one, and a stop is a cancellation.
 */
export function outcomeStep(
  event: StoredEvent,
  payload: Record<string, unknown>,
  key: string,
  reading: RecordReading,
  runOutcome: StepOutcome,
): TrajectoryStep {
  const { outcome } = runOutcome;
  return {
    ...eventStep(event, payload, key, reading),
    ...stepName(outcome ? OUTCOME_LABEL[outcome] : 'toolErrors'),
    detail: outcomeDetail((name, vars) => translate('en', name, vars), runOutcome),
    isError: outcome === 'failed',
    status: outcome ? OUTCOME_STATUS[outcome] : 'recorded',
    runOutcome,
  };
}

/** An event step's line: a runtime record count, a notification's summary, or the row's line. */
function recordDetail({ row, notification, runtimeNotification }: RecordReading): string {
  const params = asRecord(notification?.params);
  return runtimeNotification
    ? '1 runtime record'
    : notification
      ? preview(params.summary ?? params.message ?? params.error ?? params)
      : row.detail;
}
