// One handler per type of stored record. Each adds its record to a build: as a
// new step, or as one more record of the step it belongs to.
//
// The handlers share the build's step list and the maps that find a step by
// its key, so a build reads its records one at a time, in their stored order.

import { asText, isTruncatedPayload } from './payload';
import { AnswerSteps } from './streamedAnswer';
import { preview } from './trajectory';
import type { AssistantBlock, StoredEvent, TrajectoryStep, TurnContext } from './trajectorySteps';
import {
  assistantStep,
  eventStep,
  orphanResultStep,
  outcomeStep,
  readRecord,
  steerStep,
  toolStep,
  userStep,
} from './trajectoryStepBuilders';
import {
  assistantKeyOf,
  jobIdOf,
  messageIdOf,
  scopeOf,
  toolStepKey,
  turnNoOf,
  usageIdOf,
} from './trajectoryStepIdentity';
import type { CallIndex } from './trajectoryStepPasses';
import { blockOf } from './trajectoryStepRecords';
import { stepName } from './trajectoryStepText';
import { toolErrorCount } from './runOutcome';

type TurnInput = NonNullable<TurnContext['inputs']>[number];

/** The steps of one read, as its records are added. */
export interface StepBuild {
  context: TurnContext;
  /** Each call's results, output and records, indexed before any step is built. */
  calls: CallIndex;
  steps: TrajectoryStep[];
  byKey: Map<string, TrajectoryStep>;
  answers: AnswerSteps;
  toolStepByKey: Map<string, TrajectoryStep>;
}

export function createStepBuild(context: TurnContext, calls: CallIndex): StepBuild {
  const steps: TrajectoryStep[] = [];
  const byKey = new Map<string, TrajectoryStep>();
  const answers = new AnswerSteps(byKey);
  const toolStepByKey = new Map<string, TrajectoryStep>();
  return { context, calls, steps, byKey, answers, toolStepByKey };
}

/** A turn's user step: the one it has, joined by the record if there is one, or a new one. */
export function pushUser(
  build: StepBuild,
  jobId: string,
  turnNo: number,
  text: string,
  at: string | null,
  event?: StoredEvent,
): TrajectoryStep {
  const key = `user:${jobId || `attempt:${event?.attempt_id}`}`;
  const current = build.byKey.get(key);
  if (current) {
    if (event) current.sourceEvents.push(event);
    return current;
  }
  const step = userStep(key, jobId, turnNo, text, at, event);
  build.byKey.set(key, step);
  build.steps.push(step);
  return step;
}

function pushAssistant(build: StepBuild, event: StoredEvent, usageId: string): TrajectoryStep {
  const step = assistantStep(event, usageId, build.context);
  build.byKey.set(step.key, step);
  build.steps.push(step);
  return step;
}

function pushTool(build: StepBuild, event: StoredEvent): TrajectoryStep {
  const step = toolStep(event, build.calls, build.context);
  build.toolStepByKey.set(step.key, step);
  build.byKey.set(step.key, step);
  build.steps.push(step);
  return step;
}

type RecordHandler = (
  build: StepBuild,
  event: StoredEvent,
  payload: Record<string, unknown>,
  input: TurnInput | undefined,
) => void;

/** A prompt: its turn's user step, which takes the record's text unless the context gave one. */
function addInput(
  build: StepBuild,
  event: StoredEvent,
  payload: Record<string, unknown>,
  input: TurnInput | undefined,
): void {
  // A subagent's prompt is its delegating call's input, not this turn's.
  if (asText(payload.parent_tool_use_id) || asText(payload.agent_thread_id)) return;
  const step = pushUser(
    build,
    jobIdOf(event),
    turnNoOf(event),
    asText(payload.text),
    event.created_at ?? null,
    event,
  );
  if (!input) {
    step.inputText = asText(payload.text);
    step.detail = preview(payload.text);
  }
  step.truncated ||= isTruncatedPayload(payload);
}

/** A message the owner sent into the running turn: its own user step, where the turn took it. */
function addSteer(build: StepBuild, event: StoredEvent, payload: Record<string, unknown>): void {
  const step = steerStep(event, payload);
  build.byKey.set(step.key, step);
  build.steps.push(step);
}

/** A message or thinking record: a piece of an answer, or a block of a native message. */
function addMessage(build: StepBuild, event: StoredEvent, payload: Record<string, unknown>): void {
  // An answer still being written: one step per answer, grown by its pieces,
  // until the complete message with the same preview id takes its place.
  const previewId = event.event_type === 'message' ? asText(payload.preview_id) : '';
  const previewKey = `preview:${scopeOf(event)}:${previewId}`;
  if (previewId && typeof payload.stream_state === 'string') {
    addAnswerPiece(build, event, payload, previewKey);
    return;
  }
  let previewSources: StoredEvent[] = [];
  let previewIndex = -1;
  const previewStep = previewId
    ? build.answers.complete(previewKey, assistantKeyOf(event, messageIdOf(payload)))
    : undefined;
  if (previewStep) {
    // Its pieces stay reachable through the step that has the whole text.
    previewIndex = build.steps.indexOf(previewStep);
    build.steps.splice(previewIndex, 1);
    previewSources = previewStep.sourceEvents;
  }

  const messageId = messageIdOf(payload);
  const key = assistantKeyOf(event, messageId);
  const current = build.byKey.get(key);
  if (current && current.kind === 'assistant') {
    mergeAssistantBlock(build, current, event, payload, previewSources);
    return;
  }
  const step = pushAssistant(build, event, messageId);
  if (previewSources.length) {
    step.sourceEvents.unshift(...previewSources);
    // Where the answer was being written, not after what followed it.
    build.steps.splice(previewIndex, 0, build.steps.pop() as TrajectoryStep);
  }
}

/** A piece of an answer: it grows its answer's step, or starts one under the preview key. */
function addAnswerPiece(
  build: StepBuild,
  event: StoredEvent,
  payload: Record<string, unknown>,
  previewKey: string,
): void {
  const rewrite = payload.stream_state === 'reset';
  if (build.answers.addPiece(previewKey, event, asText(payload.text), rewrite)) return;
  const step = pushAssistant(build, event, '');
  build.byKey.delete(step.key);
  step.key = previewKey;
  build.byKey.set(previewKey, step);
}

/** One more record of a native message's step, with its block and what it says of the step. */
function mergeAssistantBlock(
  build: StepBuild,
  current: TrajectoryStep,
  event: StoredEvent,
  payload: Record<string, unknown>,
  previewSources: StoredEvent[],
): void {
  const block = blockOf(event);
  current.sourceEvents.push(...previewSources, event);
  if (block) {
    if (typeof payload.native_item_id === 'string') {
      putChannelBlock(current, block, payload);
    } else {
      current.blocks = [...(current.blocks ?? []), block];
    }
    current.detail = preview(
      (current.blocks ?? [])
        .filter((item) => item.type === 'text')
        .map((item) => item.text)
        .join(' ') || block.text,
    );
    if (current.streaming) {
      current.status = build.context.isAttemptActive(jobIdOf(event), event.attempt_id)
        ? 'waiting'
        : 'recorded';
    } else if (block.type === 'text') {
      current.status = 'completed';
      Object.assign(current, stepName('assistant'));
    } else if (typeof payload.native_item_id === 'string') {
      current.status = 'recorded';
    }
  }
  current.truncated = current.truncated || isTruncatedPayload(payload);
}

/**
 * A native item's block takes the place of the step's block of the same type
 * and channel, extended by it when it is a delta.
 */
function putChannelBlock(
  current: TrajectoryStep,
  block: AssistantBlock,
  payload: Record<string, unknown>,
): void {
  const channel = asText(payload.stream_channel) || 'summary';
  const previous = current.blocks?.find(
    (item) => item.type === block.type && (item.channel ?? 'summary') === channel,
  );
  if (payload.stream_state === 'delta') block.text = (previous?.text ?? '') + block.text;
  block.channel = channel;
  current.blocks = [
    ...(current.blocks ?? []).filter(
      (item) => !(item.type === block.type && (item.channel ?? 'summary') === channel),
    ),
    block,
  ];
  current.streaming = typeof payload.stream_state === 'string';
}

/** A call: its own step, under the native message that issued it when one is recorded. */
function addToolCall(build: StepBuild, event: StoredEvent, payload: Record<string, unknown>): void {
  const callId = asText(payload.id);
  const key = toolStepKey(event, callId);
  const existing = build.toolStepByKey.get(key);
  if (existing) {
    // The same call id twice in one attempt: keep both records on the step
    // and stop claiming a verified pairing.
    existing.sourceEvents.push(event);
    existing.ambiguity = 'duplicate_call';
    return;
  }
  // DSH groups tool-call blocks by their owning model message. A tool
  // item ID only identifies the call; it cannot create a model message.
  const usageId = usageIdOf(payload);
  const parentKey = usageId ? assistantKeyOf(event, usageId) : '';
  if (parentKey && !build.byKey.has(parentKey)) pushAssistant(build, event, usageId);
  const step = pushTool(build, event);
  if (parentKey && build.byKey.get(parentKey)?.kind === 'assistant') {
    step.parentKey = parentKey;
    const parent = build.byKey.get(parentKey);
    parent?.toolKeys?.push(step.key);
    if (parent && !parent.sourceEvents.some((source) => source.id === event.id)) {
      parent.sourceEvents.push(event);
    }
  }
}

/** A result: read by its call's step, or a step of its own when no call is recorded. */
function addToolResult(
  build: StepBuild,
  event: StoredEvent,
  payload: Record<string, unknown>,
): void {
  const callId = asText(payload.tool_use_id);
  if (callId && build.toolStepByKey.has(toolStepKey(event, callId))) return; // joined to its call
  build.steps.push(orphanResultStep(event, payload, callId));
}

/** A piece of a call's output: read by its call's step, or a runtime record without one. */
function addToolOutput(
  build: StepBuild,
  event: StoredEvent,
  payload: Record<string, unknown>,
): void {
  // The call indexes all its fragments before rendering; an orphan stays
  // available as a runtime record instead of inventing a completed result.
  const id = asText(payload.tool_use_id);
  if (build.calls.callCounts.has(`${scopeOf(event)}:${id}`)) return;
  addRecord(build, event, payload);
}

/** Any other record: a step of its own, or one more record of its attempt's runtime log. */
function addRecord(build: StepBuild, event: StoredEvent, payload: Record<string, unknown>): void {
  const reading = readRecord(event, payload);
  const key = reading.runtimeNotification
    ? `runtime:${scopeOf(event)}`
    : `event:${jobIdOf(event)}:${event.attempt_id}:${event.id}`;
  if (reading.runtimeNotification) {
    const existing = build.byKey.get(key);
    if (existing) {
      existing.sourceEvents.push(event);
      existing.truncated ||= isTruncatedPayload(payload);
      existing.detail = `${existing.sourceEvents.length} runtime records`;
      return;
    }
  }
  const step = eventStep(event, payload, key, reading);
  build.byKey.set(key, step);
  build.steps.push(step);
}

/**
 * An error: the host's count of the attempt's failed calls ends the attempt as
 * its run's outcome (`runOutcome.ts`); any other error is a step of its own.
 */
function addError(build: StepBuild, event: StoredEvent, payload: Record<string, unknown>): void {
  const toolErrors = toolErrorCount(asText(payload.detail || payload.text));
  if (toolErrors === null) {
    addRecord(build, event, payload);
    return;
  }
  const key = `event:${jobIdOf(event)}:${event.attempt_id}:${event.id}`;
  const outcome = build.context.attemptOutcome?.(jobIdOf(event), event.attempt_id) ?? null;
  const step = outcomeStep(event, payload, key, readRecord(event, payload), {
    outcome,
    toolErrors,
  });
  build.byKey.set(key, step);
  build.steps.push(step);
}

/**
 * The handler of each record type. A type not listed, such as `usage`,
 * `lifecycle` or `raw`, is read by `addRecord`; a map, unlike an object, finds
 * no handler for a type that names an `Object.prototype` member.
 */
const HANDLERS = new Map<string, RecordHandler>([
  ['input', addInput],
  ['user_message', addSteer],
  ['message', addMessage],
  ['thinking', addMessage],
  ['tool_use', addToolCall],
  ['tool_result', addToolResult],
  ['tool_output', addToolOutput],
  ['error', addError],
]);

/** Add one record to the build; `input` is the prompt the context gives its turn. */
export function addEvent(
  build: StepBuild,
  event: StoredEvent,
  payload: Record<string, unknown>,
  input: TurnInput | undefined,
): void {
  (HANDLERS.get(event.event_type) ?? addRecord)(build, event, payload, input);
}
