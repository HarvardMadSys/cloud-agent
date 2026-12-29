import { describe, expect, it } from 'vitest';

import type { AgentJobApi, AgentThreadApi } from '@/lib/api/agents';
import type { ToldSpan, TrajectoryRecord } from '@/lib/trajectory/spans';
import {
  NO_TRAJECTORY,
  withHead,
  withRead,
  withRecords,
  type Trajectory,
} from '@/lib/trajectory/trajectory';
import { attemptSummary, RUNNING_JOB, threadFields } from '@/test/agentJobs';
import { attemptLog, call, text, thinking } from '@/test/trajectories';

import { createDisplayJobAdapter, toDisplayJob } from './jobAdapter';

/** A conversation whose last turn runs. `reads` counts how often what a span told is looked at. */
function conversation(turns: number, spansPerTurn: number) {
  const jobs: AgentJobApi[] = Array.from({ length: turns }, (_, index) => ({
    ...RUNNING_JOB,
    id: `job-${index + 1}`,
    thread_id: 'thread-1',
    turn_no: index + 1,
    task_prompt: `Question ${index + 1}`,
    state: index === turns - 1 ? 'running' : 'succeeded',
    current_attempt_id: index + 1,
  }));
  let reads = 0;
  const counted = (span: ToldSpan): ToldSpan => ({
    ...span,
    get output() {
      reads += 1;
      return span.output;
    },
  });
  const said = (index: number) =>
    [
      thinking(`Plan ${index}`),
      call('Bash', { command: `echo ${index}` }, `${index}`),
      text(`Reply ${index}`),
    ][index % 3];
  const attempts = jobs.map((job, index) => {
    const log = attemptLog(
      Array.from({ length: spansPerTurn }, (_, at) => said(at)),
      {
        attempt_id: index + 1,
        job_id: job.id,
        turn_no: job.turn_no,
        status: job.state === 'running' ? 'running' : 'finished',
      },
    );
    return { ...log, spans: log.spans.map(counted) };
  });
  const thread: AgentThreadApi = {
    ...threadFields('thread-1'),
    jobs,
    messages: jobs.map((job, index) => ({
      id: index + 1,
      job_id: job.id,
      role: 'user',
      content: job.task_prompt,
      created_at: null,
    })),
  };
  return {
    jobs,
    thread,
    current: jobs[turns - 1],
    trajectory: withRead(NO_TRAJECTORY, attempts),
    reads: () => reads,
  };
}

/** `trajectory` with one more record of the running attempt. */
function grown(
  trajectory: Trajectory,
  { id, current_attempt_id }: AgentJobApi,
  record: object,
): Trajectory {
  const attempt = trajectory.get(id)!.at(-1)!;
  return withRecords(trajectory, id, [
    { attempt_id: current_attempt_id, seq: attempt.seq + 1, ...record } as TrajectoryRecord,
  ]);
}

describe('a conversation of 20,000 spans', () => {
  const { thread, current, trajectory, reads } = conversation(20, 1000);
  const adapt = createDisplayJobAdapter();
  const first = adapt(current, { thread, trajectory });

  it('makes nothing anew but the row of the span that a record is about', () => {
    expect(first.historyTurns).toHaveLength(19);
    expect(first.events).toHaveLength(1000);
    let held = grown(trajectory, current, { record: 'open', no: 1001, kind: 'text' });
    let shown = adapt(current, { thread, trajectory: held });
    const before = reads();
    for (const word of ['One', ' more', ' reply']) {
      held = grown(held, current, { record: 'grow', no: 1001, text: word });
      const next = adapt(current, { thread, trajectory: held });
      expect(next.historyTurns).toBe(first.historyTurns);
      const earlier = new Set(shown.events);
      expect(next.events.filter((row) => !earlier.has(row))).toEqual([next.events.at(-1)]);
      shown = next;
    }
    expect(shown.events.at(-1)).toMatchObject({ kind: 'message', text: 'One more reply' });
    // Not one of the spans before it was looked into.
    expect(reads() - before).toBe(0);
  });

  it('keeps its rows as the turn ends, but for those that say it', () => {
    const open = grown(trajectory, current, {
      record: 'open',
      no: 1001,
      kind: 'tool',
      name: 'Bash',
    });
    const running = adapt(current, { thread, trajectory: open });
    const over = withHead(
      open,
      { job_id: current.id, turn_no: current.turn_no },
      {
        ...attemptSummary(20),
        status: 'finished',
        tool_time_ms: null,
        tool_timing_exact: false,
      },
    );
    const ended = adapt({ ...current, state: 'failed' }, { thread, trajectory: over });
    const earlier = new Set(running.events);
    expect(ended.events.filter((row) => !earlier.has(row))).toEqual([
      expect.objectContaining({ kind: 'tool_use', resultState: 'not_recorded' }),
    ]);
  });
});

describe('the earlier turns of a conversation', () => {
  it('are made again where a late result, message, state or goal changed them', () => {
    const { jobs, thread, trajectory, current } = conversation(3, 3);
    const adapt = createDisplayJobAdapter();
    const before = adapt(current, { thread, trajectory });
    const changed: AgentThreadApi = {
      ...thread,
      jobs: [
        {
          ...jobs[0],
          state: 'failed',
          native_fork_available: true,
          turn_source: 'goal',
          goal_round: 2,
          goal_report_detail: 'Needs another round',
        },
        ...jobs.slice(1),
      ],
      messages: [...thread.messages, { ...thread.messages[0], id: 10, content: 'Late message' }],
    };
    const late = grown(trajectory, jobs[0], {
      record: 'open',
      no: 4,
      kind: 'text',
      state: 'done',
      output: 'Late stored response',
    });
    const after = adapt(current, { thread: changed, trajectory: late });

    expect(after).toEqual(toDisplayJob(current, { thread: changed, trajectory: late }));
    expect(after.historyTurns?.[1]).toBe(before.historyTurns?.[1]);
    expect(after.historyTurns?.[0]).not.toBe(before.historyTurns?.[0]);
    expect(after.historyTurns?.[0]).toMatchObject({
      state: 'failed',
      forkable: true,
      goalTurn: { round: 2, reportDetail: 'Needs another round' },
    });
    expect(after.historyTurns?.[0].messages.at(-1)?.content).toBe('Late message');
    expect(after.historyTurns?.[0].events.at(-1)).toMatchObject({ text: 'Late stored response' });
  });

  it('are made again when only their trajectory changed', () => {
    const { jobs, thread, trajectory, current } = conversation(3, 3);
    const adapt = createDisplayJobAdapter();
    const before = adapt(current, { thread, trajectory });
    const late = grown(trajectory, jobs[0], { record: 'note', no: 2, facts: { exit_code: 0 } });
    const after = adapt(current, { thread, trajectory: late });
    expect(after.historyTurns?.[0]).not.toBe(before.historyTurns?.[0]);
    expect(after.historyTurns?.[0].events[1]).toMatchObject({ exitCode: 0 });
    expect(after.historyTurns?.[1]).toBe(before.historyTurns?.[1]);
  });

  it('are forgotten once the conversation no longer shows them', () => {
    const { thread, trajectory, current } = conversation(3, 3);
    const adapt = createDisplayJobAdapter();
    const before = adapt(current, { thread, trajectory });
    const hidden = { ...thread, jobs: thread.jobs.slice(1) };
    expect(adapt(current, { thread: hidden, trajectory }).historyTurns).toHaveLength(1);
    const restored = adapt(current, { thread, trajectory });
    expect(restored.historyTurns?.[0]).not.toBe(before.historyTurns?.[0]);
    expect(restored.historyTurns?.[1]).toBe(before.historyTurns?.[1]);
  });
});
