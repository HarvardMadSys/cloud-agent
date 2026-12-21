// The passes of a read whole: one over the records before any step is built,
// and four over the steps once every record is added. `buildTrajectoryStepsWhole`
// runs them in this order, and each pass after the records relies on the ones
// before it: usage joins its message after the steps are sorted, and the
// settled steps are numbered last.

import { asRecord, asText } from './payload';
import type { StoredEvent, TrajectoryStep, TurnContext } from './trajectorySteps';
import { stepName } from './trajectoryStepText';
import {
  assistantKeyOf,
  callIdOf,
  resultCallIdOf,
  scopeOf,
  toolStepKey,
  usageIdOf,
} from './trajectoryStepIdentity';
import { usageOf } from './trajectoryStepRecords';

/** Each call's results, output pieces and number of call records, by scope and call id. */
export interface CallIndex {
  resultsByCall: Map<string, StoredEvent[]>;
  callCounts: Map<string, number>;
  outputByCall: Map<string, StoredEvent[]>;
}

/**
 * Add one record to its group in place. A long command stores one output
 * record per chunk, so copying the group for each one is quadratic in its output.
 */
function appendTo(groups: Map<string, StoredEvent[]>, key: string, event: StoredEvent): void {
  const group = groups.get(key);
  if (group) group.push(event);
  else groups.set(key, [event]);
}

/** Index each call's results, output pieces and call records before any step is built. */
export function indexCalls(events: StoredEvent[]): CallIndex {
  // Pass one: the identities a step can be matched on. Results are indexed
  // before calls are emitted so a call always finds the answer that arrived.
  const resultsByCall = new Map<string, StoredEvent[]>();
  const callCounts = new Map<string, number>();
  const outputByCall = new Map<string, StoredEvent[]>();
  for (let index = 0; index < events.length; index += 1) {
    const event = events[index];
    if (event.event_type === 'tool_output') {
      const id = asText(asRecord(event.payload).tool_use_id);
      appendTo(outputByCall, `${scopeOf(event)}:${id}`, event);
    }
    const callId = resultCallIdOf(event);
    if (callId) appendTo(resultsByCall, `${scopeOf(event)}:${callId}`, event);
    const call = callIdOf(event);
    if (call) {
      const key = `${scopeOf(event)}:${call}`;
      callCounts.set(key, (callCounts.get(key) ?? 0) + 1);
    }
  }
  return { resultsByCall, callCounts, outputByCall };
}

/** Make each step a delegated agent recorded a child of the call that delegated it. */
export function linkDelegations(
  steps: TrajectoryStep[],
  toolStepByKey: Map<string, TrajectoryStep>,
): void {
  // Link only explicit runtime delegation owners after all calls are indexed,
  // so backfilled parents and concurrent siblings keep their real identities.
  for (const step of steps) {
    // Runtime records are grouped per attempt across every agent, so one
    // subagent record cannot make the whole group its child.
    if (step.diagnostic) continue;
    const source = step.sourceEvents.find((event) => {
      const parent = asRecord(event.payload).parent_tool_use_id;
      return typeof parent === 'string' && parent.length > 0;
    });
    if (!source) continue;
    const callId = asText(asRecord(source.payload).parent_tool_use_id);
    const parent = toolStepByKey.get(toolStepKey(source, callId));
    if (!parent || parent === step || parent.ambiguity || step.ambiguity) continue;
    step.delegationParentKey = parent.key;
    (parent.delegatedKeys ??= []).push(step.key);
    if (step.kind === 'assistant') Object.assign(step, stepName('subagent'));
  }
}

/** Move each usage record onto the native message that recorded it, removing its own step. */
export function attachUsage(steps: TrajectoryStep[], byKey: Map<string, TrajectoryStep>): void {
  // Usage is metadata, never an injected Context message. Attach it only
  // when the runtime recorded a matching model-message owner; unowned/turn
  // totals stay runtime bookkeeping and cannot create a new Assistant.
  for (let index = steps.length - 1; index >= 0; index -= 1) {
    const event = steps[index].sourceEvents[0];
    if (event?.event_type !== 'usage') continue;
    const payload = asRecord(event.payload);
    const usageId = usageIdOf(payload);
    if (!usageId || payload.usage_scope === 'attempt') continue;
    const owner = byKey.get(assistantKeyOf(event, usageId));
    if (owner?.kind !== 'assistant' || owner.nativeMessageId !== usageId) continue;
    owner.sourceEvents.push(event);
    steps.splice(index, 1);
  }
}

/**
 * Give each step its stored records back in place of their projections, and
 * settle each assistant step: streaming only while its attempt runs, a
 * diagnostic when it holds no text and no call, and the usage it recorded.
 */
export function settleSteps(
  steps: TrajectoryStep[],
  originals: Map<number, StoredEvent>,
  context: TurnContext,
): void {
  // Usage that a native message recorded, de-duplicated by message identity:
  // the same response repeats its counters on every block it emitted.
  for (const step of steps) {
    step.sourceEvents = step.sourceEvents.map((event) => originals.get(event.id) ?? event);
    if (step.diagnostic) continue;
    if (step.kind !== 'assistant') continue;
    if (step.streaming && !context.isAttemptActive(step.jobId, step.attemptId)) {
      step.streaming = false;
    }
    if (
      !step.streaming &&
      !step.blocks?.some((block) => block.text.trim()) &&
      !step.toolKeys?.length
    ) {
      step.diagnostic = true;
      Object.assign(step, stepName('emptyAssistant'));
    }
    step.usage = usageOf(step.sourceEvents);
  }
}

/**
 * Number the steps a reader sees, within each turn, and give each message sent
 * into a turn the number of the agent's step it arrived during: the last step
 * before it that is not a user's.
 */
export function numberSteps(steps: TrajectoryStep[]): void {
  // Display numbers are a property of the whole turn, so they do not shift
  // when the reader searches; selection never uses them.
  const perTurn = new Map<string, number>();
  const lastAgentStep = new Map<string, number>();
  for (const step of steps) {
    if (step.diagnostic) continue;
    const turn = `${step.turnNo}:${step.jobId}`;
    const next = (perTurn.get(turn) ?? 0) + 1;
    perTurn.set(turn, next);
    step.stepNo = next;
    if (step.steer) step.steer.duringStep = lastAgentStep.get(turn) ?? null;
    else if (step.kind !== 'user') lastAgentStep.set(turn, next);
  }
}
