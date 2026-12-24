import { describe, expect, it } from 'vitest';

import type { AgentJobApi, AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { eventStream, random } from '@/test/agentEventStream';
import { RUNNING_JOB } from '@/test/agentJobs';
import { stored as storedEvent } from '@/test/storedEvents';

import { createConversationStepsReader, turnContextFromJobs } from './conversationSteps';
import {
  buildTrajectorySteps,
  buildTrajectoryStepsWhole,
  type StoredEvent,
} from './trajectorySteps';

/** A reader over the whole builder, counting the events it hands that builder. */
function countingReader() {
  const counted = { events: 0 };
  const read = createConversationStepsReader((events, context) => {
    counted.events += events.length;
    return buildTrajectoryStepsWhole(events, context);
  });
  return { read, counted };
}

function row(turnNo: number, state: AgentJobApi['state'], attempt: number | null): AgentJobApi {
  return {
    ...RUNNING_JOB,
    id: `job-${turnNo}`,
    thread_id: 'thread-1',
    turn_no: turnNo,
    task_prompt: `Question ${turnNo}`,
    runtime: 'codex',
    state,
    current_attempt_id: attempt,
  };
}

/**
 * The conversation a page holds after each change: the newest turn streaming,
 * rows changing state and attempt, stored turns' late records, edited prompts,
 * queued turns, reloads, and rarely a record without its turn or two turns read
 * as one number.
 */
function conversations(seed: number, steps: number) {
  const roll = random(seed);
  const streams = new Map<string, ReturnType<typeof eventStream>>();
  let id = 0;
  const label = (job: AgentJobApi, event: AgentJobEventApi): AgentThreadEventApi => ({
    ...event,
    id: ++id,
    job_id: job.id,
    turn_no: job.turn_no ?? 1,
  });
  const recorded = (job: AgentJobApi, count: number) => {
    const stream = streams.get(job.id) ?? eventStream(seed * 100 + (job.turn_no ?? 1));
    streams.set(job.id, stream);
    return Array.from({ length: count }, () => stream.batch())
      .flat()
      .map((event) => label(job, event));
  };
  let jobs = [1, 2, 3, 4].map((turnNo) => row(turnNo, 'succeeded', 1));
  jobs.push(row(5, 'running', 1));
  let events: StoredEvent[] = jobs.flatMap((job, index) => recorded(job, index < 4 ? 80 : 4));
  const snapshots: Array<{ jobs: AgentJobApi[]; events: StoredEvent[] }> = [];
  for (let step = 0; step < steps; step += 1) {
    const live = jobs[jobs.length - 1];
    const chance = roll();
    if (chance < 0.03) {
      events = events.map((event) => ({ ...event, payload: { ...event.payload } }));
    } else if (chance < 0.045) {
      const at = Math.floor(roll() * events.length);
      events = events.map((event, index) =>
        index === at ? { ...event, payload: { ...event.payload, text: 'corrected' } } : event,
      );
    } else if (chance < 0.06) {
      events = [...events, ...recorded(jobs[Math.floor(roll() * (jobs.length - 1))], 1)];
    } else if (chance < 0.1) {
      const state = (['running', 'failed', 'succeeded'] as const)[Math.floor(roll() * 3)];
      jobs = [...jobs.slice(0, -1), { ...live, state, current_attempt_id: Math.ceil(roll() * 3) }];
    } else if (chance < 0.12) {
      const at = Math.floor(roll() * jobs.length);
      jobs = jobs.map((job, index) =>
        index === at ? { ...job, task_prompt: `Edited ${step}` } : job,
      );
    } else if (chance < 0.135) {
      jobs = [...jobs, row(jobs.length + 1, 'queued', null)];
    } else if (chance < 0.15 && step > steps * 0.8) {
      // Late in the stream, logs only the whole conversation can place: a
      // record no turn claims, or one read as another turn's number.
      const [event] = recorded(live, 1);
      const { job_id: _job, turn_no: _turn, ...unlabelled } = event;
      const which = roll();
      events = [
        ...events,
        which < 0.33
          ? unlabelled
          : which < 0.66
            ? { ...event, turn_no: 1 }
            : { ...event, job_id: 'job-twin' },
      ];
    } else {
      events = [...events, ...recorded(live, 1)];
    }
    snapshots.push({ jobs, events });
  }
  return snapshots;
}

const contextOf = (jobs: AgentJobApi[]) => turnContextFromJobs(jobs);

describe('the conversation steps a page reads as a turn streams', () => {
  // Stream 51 takes every branch of conversations(); stream 1 reaches a builder path 51 does not.
  it.each([1, 51])('match the whole conversation built again, stream %i', (seed) => {
    const snapshots = conversations(seed, 250);
    const { read, counted } = countingReader();
    const steps = snapshots.map(({ jobs, events }) => read(events, contextOf(jobs)));
    const folded = counted.events;

    snapshots.forEach(({ jobs, events }, step) => {
      expect(steps[step], `step ${step}`).toEqual(
        buildTrajectoryStepsWhole(events, contextOf(jobs)),
      );
    });
    // Built whole at every step, the conversation would be read this often.
    const whole = snapshots.reduce((sum, { events }) => sum + events.length, 0);
    expect(folded).toBeLessThan(whole / 2);
  });

  it("keeps a stored turn's steps while the newest turn streams", () => {
    const jobs = [row(1, 'succeeded', 1), row(2, 'running', 1)];
    const stored = (turnNo: number, from: number, count: number): AgentThreadEventApi[] =>
      eventStream(turnNo)
        .batch()
        .concat(...Array.from({ length: count }, eventStream(turnNo + 10).batch))
        .map((event, index) => ({
          ...event,
          id: from + index,
          job_id: `job-${turnNo}`,
          turn_no: turnNo,
        }));
    const first = stored(1, 1, 40);
    let events: StoredEvent[] = [...first, ...stored(2, 1000, 5)];
    const { read, counted } = countingReader();
    const before = read(events, contextOf(jobs)).filter((step) => step.jobId === 'job-1');
    counted.events = 0;
    events = [...events, ...stored(2, 2000, 1)];
    const after = read(events, contextOf(jobs));

    const kept = after.filter((step) => step.jobId === 'job-1');
    expect(kept).toHaveLength(before.length);
    kept.forEach((step, index) => expect(step).toBe(before[index]));
    expect(counted.events).toBe(events.length - first.length);
    expect(after).toEqual(buildTrajectoryStepsWhole(events, contextOf(jobs)));
  });

  it("keeps the running turn's steps that say the same, and replaces the one that changed", () => {
    const context = contextOf([row(1, 'running', 1)]);
    const { read } = countingReader();
    let events: StoredEvent[] = [];
    let held = new Set(read(events, context));
    /** The kinds of the steps that are not the objects they were before `event` arrived. */
    const replacedBy = (event: StoredEvent) => {
      events = [...events, event];
      const steps = read(events, context);
      const replaced = steps.filter((step) => !held.has(step)).map((step) => step.kind);
      held = new Set(steps);
      expect(steps).toEqual(buildTrajectoryStepsWhole(events, context));
      return replaced;
    };
    const call = { id: 't1', name: 'Bash', input: { command: 'make' } };
    const piece = { protocol: 'reply-preview', preview_id: 'answer' };

    expect(replacedBy(storedEvent(1, 'tool_use', call))).toEqual(['tool']);
    expect(
      replacedBy(storedEvent(2, 'tool_result', { tool_use_id: 't1', content: 'made' })),
    ).toEqual(['tool']);
    expect(replacedBy(storedEvent(3, 'raw', { ...piece, delta: 'It ' }))).toEqual(['assistant']);
    expect(replacedBy(storedEvent(4, 'raw', { ...piece, delta: 'works' }))).toEqual(['assistant']);
  });

  it.each([
    [
      'a record names no turn',
      (event: AgentThreadEventApi) => {
        const { job_id: _job, turn_no: _turn, ...unlabelled } = event;
        return unlabelled;
      },
    ],
    [
      "a turn's records name different numbers",
      (event: AgentThreadEventApi) => ({
        ...event,
        turn_no: 1,
      }),
    ],
    [
      'two turns are read as one number',
      (event: AgentThreadEventApi) => ({
        ...event,
        job_id: 'job-twin',
      }),
    ],
  ])('reads the whole conversation when %s', (_case, change) => {
    const jobs = [row(1, 'succeeded', 1), row(2, 'running', 1)];
    const turn = (turnNo: number, from: number) =>
      Array.from({ length: 20 }, eventStream(turnNo).batch)
        .flat()
        .map((event, index) => ({
          ...event,
          id: from + index,
          job_id: `job-${turnNo}`,
          turn_no: turnNo,
        }));
    const events: StoredEvent[] = [...turn(1, 1), ...turn(2, 1000)];
    const { read, counted } = countingReader();
    read(events, contextOf(jobs));
    const odd = change({ ...(events.at(-1) as AgentThreadEventApi), id: 5000 });
    const next = [...events, odd];
    counted.events = 0;
    const steps = read(next, contextOf(jobs));
    expect(counted.events).toBe(next.length);
    expect(steps).toEqual(buildTrajectoryStepsWhole(next, contextOf(jobs)));
  });
});

describe('buildTrajectorySteps', () => {
  const labelled = (turnNo: number, from: number, count: number): AgentThreadEventApi[] =>
    Array.from({ length: count }, eventStream(turnNo).batch)
      .flat()
      .map((event, index) => ({
        ...event,
        id: from + index,
        job_id: `job-${turnNo}`,
        turn_no: turnNo,
      }));

  it('builds only the changed turns when a page reads again with the same context', () => {
    const context = contextOf([row(1, 'succeeded', 1), row(2, 'running', 1)]);
    let events: StoredEvent[] = [...labelled(1, 1, 30), ...labelled(2, 1000, 5)];
    const stored = buildTrajectorySteps(events, context).filter((step) => step.jobId === 'job-1');
    events = [...events, ...labelled(2, 2000, 1)];
    const steps = buildTrajectorySteps(events, context);

    expect(steps).toEqual(buildTrajectoryStepsWhole(events, context));
    const kept = steps.filter((step) => step.jobId === 'job-1');
    kept.forEach((step, index) => expect(step).toBe(stored[index]));
    const other = buildTrajectorySteps(events, { ...context });
    expect(other).toEqual(steps);
    expect(other.find((step) => step.jobId === 'job-1')).not.toBe(kept[0]);
    expect(buildTrajectorySteps(events)[0]).not.toBe(buildTrajectorySteps(events)[0]);
  });
});

describe('turnContextFromJobs: how an attempt ended', () => {
  const outcomeOf = (job: AgentJobApi, attemptId: number) =>
    turnContextFromJobs([job]).attemptOutcome?.(job.id, attemptId);

  it("reads the row's state for the attempt it names, and nothing for an earlier one", () => {
    expect(outcomeOf(row(1, 'succeeded', 2), 2)).toBe('completed');
    expect(outcomeOf(row(1, 'succeeded', 2), 1)).toBeNull();
    expect(outcomeOf(row(1, 'failed', 1), 1)).toBe('failed');
    expect(outcomeOf({ ...row(1, 'cancelled', 1), cancel_requested: true }, 1)).toBe('stopped');
    expect(outcomeOf({ ...row(1, 'cancelled', 1), cancel_requested: false }, 1)).toBe('cancelled');
  });

  it('reads nothing while the turn runs, for a row naming no attempt, or without a row', () => {
    expect(outcomeOf(row(1, 'running', 1), 1)).toBeNull();
    expect(outcomeOf(row(1, 'succeeded', null), 1)).toBeNull();
    expect(turnContextFromJobs([]).attemptOutcome?.('job-1', 1)).toBeNull();
  });

  it('reads nothing for any attempt of a row stopped while its last claim was released', () => {
    // The released attempt (2) never ran; attempt 1, which did, did not end in that stop.
    const released = { ...row(1, 'cancelled', null), cancel_requested: true };
    expect(outcomeOf(released, 1)).toBeNull();
    expect(outcomeOf(released, 2)).toBeNull();
  });
});

describe('the step that ends a run with failed calls', () => {
  const turn: AgentThreadEventApi[] = [
    {
      id: 1,
      job_id: 'job-1',
      turn_no: 1,
      attempt_id: 1,
      seq: 1,
      event_type: 'message',
      payload: { text: 'done' },
      created_at: null,
    },
    {
      id: 2,
      job_id: 'job-1',
      turn_no: 1,
      attempt_id: 1,
      seq: 2,
      event_type: 'error',
      payload: { detail: '2 tool calls failed' },
      created_at: null,
    },
  ];
  const last = (steps: ReturnType<typeof buildTrajectorySteps>) => {
    const step = steps.at(-1)!;
    return [step.label, step.detail, step.status, step.isError];
  };

  it("says how the turn's row says the run ended", () => {
    expect(last(buildTrajectorySteps(turn, contextOf([row(1, 'succeeded', 1)])))).toEqual([
      'Completed',
      '2 recovered tool errors',
      'completed',
      false,
    ]);
    expect(last(buildTrajectorySteps(turn, contextOf([row(1, 'failed', 1)])))).toEqual([
      'Failed',
      '2 tool calls failed',
      'failed',
      true,
    ]);
  });

  it("is built again when only the row's outcome changes", () => {
    const { read } = countingReader();
    const settling = read(turn, contextOf([row(1, 'running', null)]));
    expect(last(settling)).toEqual(['Tool errors', '2 tool calls failed', 'recorded', false]);
    const failed = read(turn, contextOf([row(1, 'failed', 1)]));
    expect(last(failed)).toEqual(['Failed', '2 tool calls failed', 'failed', true]);
    // The same attempt, ended otherwise: whether it runs has not changed.
    const completed = read(turn, contextOf([row(1, 'succeeded', 1)]));
    expect(last(completed)).toEqual(['Completed', '2 recovered tool errors', 'completed', false]);
  });
});
