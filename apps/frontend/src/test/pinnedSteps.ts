// Stored records for the tests that pin every field of the trajectory steps
// built from them, and the pin itself.

import {
  buildTrajectoryStepsWhole,
  type StoredEvent,
  type TrajectoryStep,
  type TurnContext,
} from '@/components/features/agents/trajectory/trajectorySteps';
import type { AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';

const START = Date.parse('2026-08-19T10:00:00.000Z');

/** The time a record with this id was stored: one second per id. */
export function at(id: number): string {
  return new Date(START + id * 1000).toISOString();
}

/** A record of job `a`'s first turn and attempt unless `over` says otherwise. */
export function record(
  id: number,
  event_type: string,
  payload: Record<string, unknown>,
  over: Partial<AgentThreadEventApi> = {},
): AgentThreadEventApi {
  return {
    id,
    job_id: 'a',
    turn_no: 1,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: at(id),
    ...over,
  };
}

/** The `raw` record the host stores for a Codex app-server notification. */
export function codexRecord(
  id: number,
  method: string,
  params: Record<string, unknown>,
  over: Partial<AgentThreadEventApi> = {},
): AgentThreadEventApi {
  const notification = { method, params };
  return record(
    id,
    'raw',
    { text: JSON.stringify(notification), protocol: 'codex-app-server', notification },
    over,
  );
}

/** A piece of an answer the host stored while the model was writing it. */
export function answerPiece(
  id: number,
  previewId: string,
  delta: string,
  over: Partial<AgentThreadEventApi> = {},
  reset = false,
): AgentThreadEventApi {
  return record(
    id,
    'raw',
    { protocol: 'reply-preview', preview_id: previewId, delta, ...(reset ? { reset } : {}) },
    over,
  );
}

/** A job's own read, whose records name no job or turn. */
export function unlabelled(event: AgentThreadEventApi): AgentJobEventApi {
  const { job_id: _job, turn_no: _turn, ...stored } = event;
  return stored;
}

/**
 * Every field of each step, with the fields every step has grouped so a step
 * reads in a few lines. A step's records are pinned by id, and a record that
 * is not one of the stored objects is marked. `order` pins the order in which
 * the step's fields were set.
 */
function pin(steps: TrajectoryStep[], stored: StoredEvent[]) {
  return steps.map((step) => {
    const {
      key,
      kind,
      jobId,
      turnNo,
      attemptId,
      stepNo,
      anchorEventId,
      sourceEvents,
      lane,
      actor,
      label,
      labelKey,
      detail,
      at,
      isError,
      status,
      truncated,
      timing,
      ...fields
    } = step;
    return {
      key,
      order: Object.keys(step).join(' '),
      where: { kind, jobId, turnNo, attemptId, stepNo, anchorEventId },
      shown: { lane, actor, label, labelKey, at },
      state: { status, isError, truncated },
      detail,
      timing,
      sourceEvents: sourceEvents.map((event) =>
        stored.includes(event) ? event.id : `copy of ${event.id}`,
      ),
      ...fields,
    };
  });
}

/** The steps `buildTrajectoryStepsWhole` makes of the stored records, pinned field by field. */
export function pinnedSteps(stored: StoredEvent[], context?: TurnContext) {
  return pin(buildTrajectoryStepsWhole(stored, context), stored);
}
