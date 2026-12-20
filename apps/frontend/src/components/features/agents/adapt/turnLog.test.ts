import { afterEach, describe, expect, it, vi } from 'vitest';

import type {
  AgentJobApi,
  AgentJobEventApi,
  AgentThreadApi,
  AgentThreadEventApi,
} from '@/lib/api/agents';

import { eventStream } from '@/test/agentEventStream';
import { RUNNING_JOB } from '@/test/agentJobs';

import { createDisplayJobAdapter, toDisplayJob } from './jobAdapter';
import { TranscriptFold } from './transcriptFold';
import { createTurnLogProjector, readTurnLog } from './turnLog';

afterEach(() => {
  vi.restoreAllMocks();
});

const JOB: AgentJobApi = {
  ...RUNNING_JOB,
  id: 'job-live',
  thread_id: 'thread-1',
  turn_no: 3,
  task_prompt: 'keep going',
  runtime: 'codex',
};

/** The job and log a page holds after each change: appends, state changes and reloads. */
function streamSnapshots(seed: number, steps: number) {
  const stream = eventStream(seed);
  const snapshots: Array<{ job: AgentJobApi; events: AgentJobEventApi[] }> = [];
  let job = JOB;
  let events: AgentJobEventApi[] = [];
  for (let step = 0; step < steps; step += 1) {
    const roll = stream.roll();
    if (roll < 0.02 && events.length) {
      // A reload: the same records read again, as new objects.
      events = events.map((event) => ({ ...event, payload: { ...event.payload } }));
    } else if (roll < 0.035 && events.length) {
      // A stored record replaced by a later read of it.
      const index = Math.floor(stream.roll() * events.length);
      events = events.map((event, at) =>
        at === index ? { ...event, payload: { ...event.payload, text: 'corrected' } } : event,
      );
    } else if (roll < 0.07) {
      const state = (['running', 'running', 'failed', 'succeeded', 'queued'] as const)[
        Math.floor(stream.roll() * 5)
      ];
      job = {
        ...job,
        state,
        current_attempt_id: stream.roll() < 0.1 ? null : stream.attempt(),
      };
    } else {
      events = [...events, ...stream.batch()];
    }
    snapshots.push({ job, events });
  }
  return snapshots;
}

describe('a running turn projected as it streams', () => {
  // Each of these streams records every event kind, a repeated id, an attempt
  // out of order, every job state and a turn with no attempt. Streams 1 and 3
  // to 8 ran here before: 3, 4 and 5 had no turn without an attempt, and 1, 6
  // and 8 reached no code that these two and the page adapter test below miss.
  it.each([2, 7])('reads the same as the log read whole, for random stream %i', (seed) => {
    const snapshots = streamSnapshots(seed, 400);
    const append = vi.spyOn(TranscriptFold.prototype, 'append');
    const project = createTurnLogProjector();
    const projected = snapshots.map(({ job, events }) => project(job, events));
    const folded = append.mock.calls.reduce((sum, [batch]) => sum + batch.length, 0);
    append.mockRestore();

    snapshots.forEach(({ job, events }, step) => {
      expect(projected[step], `step ${step}`).toEqual(readTurnLog(job, events));
    });
    // Read whole at every step, the log would fold this many events.
    const whole = snapshots.reduce((sum, { events }) => sum + events.length, 0);
    expect(folded).toBeLessThan(whole / 4);
  });

  it('reads the same through the page adapter, with stored turns and a reload', () => {
    const stored = (jobId: string, turnNo: number, seed: number, from: number) => {
      const stream = eventStream(seed);
      return Array.from({ length: 30 }, stream.batch)
        .flat()
        .map((event, index) => ({ ...event, id: from + index, job_id: jobId, turn_no: turnNo }));
    };
    const earlier = [...stored('job-1', 1, 11, 1), ...stored('job-2', 2, 12, 1000)];
    const thread: AgentThreadApi = {
      thread_id: 'thread-1',
      jobs: [
        { ...JOB, id: 'job-1', turn_no: 1, state: 'succeeded' },
        { ...JOB, id: 'job-2', turn_no: 2, state: 'succeeded' },
        JOB,
      ],
      messages: [
        { id: 1, job_id: 'job-1', role: 'user', content: 'first', created_at: null },
        { id: 2, job_id: 'job-2', role: 'assistant', content: 'second', created_at: null },
        { id: 3, job_id: JOB.id, role: 'assistant', content: 'durable', created_at: null },
      ],
    };
    // As useAgentJob holds them: a streamed event keeps its object, and the
    // conversation's log grows by it; a reload replaces both.
    const rows = new Map<AgentJobEventApi, AgentThreadEventApi>();
    const own = (event: AgentJobEventApi) => {
      const row = rows.get(event) ?? {
        ...event,
        id: event.id + 10_000,
        job_id: JOB.id,
        turn_no: 3,
      };
      rows.set(event, row);
      return row;
    };
    const adapt = createDisplayJobAdapter();
    let threadEvents: AgentThreadEventApi[] = earlier;
    let held: AgentJobEventApi[] = [];
    let late = 5000;
    streamSnapshots(21, 300).forEach(({ job, events }, step) => {
      const appended = held.every((event, index) => events[index] === event);
      threadEvents = appended
        ? [...threadEvents, ...events.slice(held.length).map(own)]
        : [...earlier, ...events.map(own)];
      held = events;
      // Now and then a stored turn's late record.
      if (step % 37 === 36) {
        threadEvents = [...threadEvents, { ...earlier[0], id: ++late, job_id: 'job-1' }];
      }
      const options = {
        events: events.map(own),
        thread,
        threadEvents,
        historyLoading: step % 23 === 0,
      };
      expect(adapt(job, options), `step ${step}`).toEqual(toDisplayJob(job, options));
    });
  });
});

describe('reading a running turn', () => {
  it('reads each streamed event when it arrives, not again for every later event', () => {
    const stream = eventStream(99, { plain: true });
    let reads = 0;
    const counted = (event: AgentJobEventApi): AgentJobEventApi => {
      const payload = event.payload;
      return {
        ...event,
        get payload() {
          reads += 1;
          return payload;
        },
      };
    };
    const adapt = createDisplayJobAdapter();
    let events: AgentJobEventApi[] = [];
    const readsAt: number[] = [];
    for (let step = 0; step < 600; step += 1) {
      events = [...events, ...stream.batch().map(counted)];
      adapt(JOB, { events });
      readsAt.push(reads);
    }
    // Reading the whole log at every step reads the first half again for
    // each event of the second; reading what was appended does not.
    const firstHalf = readsAt[299];
    const secondHalf = readsAt[599] - readsAt[299];
    expect(secondHalf).toBeLessThan(firstHalf * 2);
    expect(reads / events.length).toBeLessThan(25);
  });
});

describe('a Stop pressed while the turn still runs', () => {
  it('rebuilds the log, so the call the Stop cancelled reads as stopped by the owner', () => {
    const running: AgentJobApi = { ...JOB, state: 'running', current_attempt_id: 2 };
    const stored = (
      id: number,
      event_type: string,
      payload: Record<string, unknown>,
    ): AgentJobEventApi => ({ id, attempt_id: 2, seq: id, event_type, payload, created_at: null });
    const call = stored(1, 'tool_use', { id: 'c1', name: 'Bash', input: { command: 'sleep 600' } });
    const cancelled = stored(2, 'tool_result', {
      tool_use_id: 'c1',
      content: "The user doesn't want to proceed with this tool use.",
      is_error: true,
      native_tool_status: 'cancelled',
    });
    const project = createTurnLogProjector();

    project(running, [call]);
    // The owner presses Stop: the job still runs, but now asks to stop.
    const log = project({ ...running, cancel_requested: true }, [call, cancelled]);

    const row = log.rows.find((entry) => entry.kind === 'tool_use');
    expect(row).toMatchObject({ resultState: 'cancelled', stoppedByOwner: true });
  });
});
