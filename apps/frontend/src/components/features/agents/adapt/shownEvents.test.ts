import { describe, expect, it } from 'vitest';

import type { AgentJobApi, AgentThreadEventApi } from '@/lib/api/agents';
import { jobRow } from '@/test/agentJobs';
import { storedOnClock } from '@/test/storedEvents';
import shared from '../../../../../../../tests/fixtures/shown_thread_events.json';
import { recordsByAttempt, stepClock } from '../trajectory/trajectoryClock';
import { buildTrajectorySteps } from '../trajectory/trajectorySteps';
import { TranscriptFold } from './transcriptFold';

// The conversation's log is read without the answer pieces that a complete message replaced. The
// database's test (`test_shown_thread_events.py`) says which those are, from the same cases.

function rowsOf(job: AgentJobApi, events: AgentThreadEventApi[]) {
  const fold = new TranscriptFold(job);
  fold.append(events);
  return fold.rows;
}

function stepsOf(job: AgentJobApi, events: AgentThreadEventApi[]) {
  const steps = buildTrajectorySteps(events, { isAttemptActive: () => job.state === 'running' });
  const records = recordsByAttempt(steps);
  // Everything but the list of stored records, which is read whole when a reader opens it.
  return steps.map(({ sourceEvents, ...step }) => ({
    ...step,
    first: sourceEvents[0].id,
    clock: stepClock({ ...step, sourceEvents }, records),
  }));
}

describe('a log without the pieces that a complete message replaced', () => {
  it.each(shared)('draws the same: $about', ({ state, events, left_out: leftOut }) => {
    const job = jobRow({
      id: 'job-1',
      state: state as AgentJobApi['state'],
      current_attempt_id: 1,
    });
    const whole = events.map(([type, payload], index) =>
      storedOnClock(index + 1, type as string, payload as Record<string, unknown>),
    );
    const shown = whole.filter((event) => !(leftOut as number[]).includes(event.seq));
    expect(rowsOf(job, shown)).toEqual(rowsOf(job, whole));
    expect(stepsOf(job, shown)).toEqual(stepsOf(job, whole));

    // The page that followed the turn up to any event has its pieces, and reads the rest.
    for (const { id: seen } of whole) {
      const again = [
        ...whole.filter((event) => event.id <= seen),
        ...shown.filter((event) => event.id > seen),
      ];
      expect(rowsOf(job, again)).toEqual(rowsOf(job, whole));
      expect(stepsOf(job, again)).toEqual(stepsOf(job, whole));
    }
  });
});
