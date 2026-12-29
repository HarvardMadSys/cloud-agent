// @vitest-environment jsdom
import { cleanup, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/trajectory/spans';
import { NO_TRAJECTORY, withRead, type Trajectory } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, call, text, told } from '@/test/trajectories';
import { turnRows } from '../adapt/turnRows';
import { turnActivityOverview, type OverviewSubagent } from '../conversation/activityOverview';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import { createStepsReader } from '../trajectory/trajectorySteps';
import type { AgentEvent } from '../types';
import { subagentSteps, useSubagentTranscripts } from './subagentTranscripts';
import type { JobDetailPanels } from './useJobDetailPanels';
import { useOpenSubagent } from './useOpenSubagent';

type Told = ReturnType<typeof told>;

afterEach(cleanup);

/** The calls that start two subagents: spans 1 and 2 of their attempt. */
const LAUNCHES = [
  call('Agent', { description: 'First' }, 'First done'),
  call('Agent', { description: 'Second' }, 'Second done'),
];

/** A read by the subagent that span `agent` started, on the Codex thread `thread` if it has one. */
const read = (agent: number, file: string, thread?: string) =>
  call('Read', { file_path: file }, null, {
    agent,
    data: thread ? { agent_thread_id: thread } : {},
  });

const log = (spans: Told[], fields: Partial<AttemptLog> = {}) =>
  attemptLog(spans, { job_id: 'job-a', ...fields });
const held = (...logs: AttemptLog[]) => withRead(NO_TRAJECTORY, logs);
/** The turn whose attempt did `spans` after it started the two subagents. */
const ran = (...spans: Told[]) => held(log([...LAUNCHES, ...spans]));

const [FIRST, SECOND] = turnActivityOverview(turnRows([log(LAUNCHES)])).subagents;

function files(rows: AgentEvent[]): unknown[] {
  return rows.flatMap((row) =>
    row.kind === 'tool_use' ? [(row.input as { file_path?: string }).file_path] : [],
  );
}

const codex = (agent: OverviewSubagent, targets: string[]): OverviewSubagent => ({
  ...agent,
  activity: { ...agent.activity, targets },
});

describe('every box’s transcript', () => {
  const props = (trajectory: Trajectory, subagents = [FIRST, SECOND]) => ({
    enabled: true,
    trajectory,
    jobId: 'job-a',
    subagents,
    threadJobs: [] as AgentJobApi[],
  });
  const transcripts = (...given: Parameters<typeof props>) =>
    renderHook(() => useSubagentTranscripts(props(...given))).result.current.map(({ events }) =>
      files(events),
    );

  it('has what its subagent did in the turn and attempt that started it', () => {
    const trajectory = held(
      log([...LAUNCHES, read(1, 'src/first.py'), read(2, 'src/second.py')]),
      // The spans of another attempt and another turn have the same numbers.
      log([...LAUNCHES, read(1, 'src/retried.py')], { attempt_id: 2, attempt_no: 2 }),
      log([...LAUNCHES, read(1, 'src/elsewhere.py')], { attempt_id: 3, job_id: 'job-b' }),
    );
    expect(transcripts(trajectory)).toEqual([['src/first.py'], ['src/second.py']]);
  });

  it('keeps its rows while only another subagent or the main agent goes on', () => {
    // The spans that nothing more was told of stay the objects they were, as in the page's store.
    const known = log([...LAUNCHES, read(1, 'src/first.py')]);
    const grown = (more: Told) => {
      const { spans } = log([...LAUNCHES, read(1, 'src/first.py'), more]);
      return held({ ...known, spans: [...known.spans, ...spans.slice(known.spans.length)] });
    };
    const { result, rerender } = renderHook((input) => useSubagentTranscripts(input), {
      initialProps: props(held(known)),
    });
    const [before, second] = result.current;
    expect(before.agent).toBe(FIRST);
    expect(files(before.events)).toEqual(['src/first.py']);
    expect(second.events).toEqual([]);

    rerender(props(grown(read(2, 'src/second.py'))));
    expect(result.current[0].events).toBe(before.events);
    expect(files(result.current[1].events)).toEqual(['src/second.py']);

    rerender(props(grown(text('The main agent’s own'))));
    expect(result.current[0].events).toBe(before.events);
  });

  it('gives what was done to the Codex thread it names over the call it names, in order', () => {
    const trajectory = ran(
      read(2, 'other-call.py', 'thread-a2'),
      read(1, 'other-thread.py', 'thread-b'),
      read(1, 'no-thread.py'),
      read(1, 'both.py', 'thread-a1'),
    );
    const agents = [codex(FIRST, ['thread-a1', 'thread-a2']), codex(SECOND, ['thread-b'])];
    expect(transcripts(trajectory, agents)).toEqual([
      ['other-call.py', 'no-thread.py', 'both.py'],
      ['other-thread.py'],
    ]);
  });

  it('says a call was stopped by the owner once the turn’s Stop is known', () => {
    const trajectory = ran({ ...read(1, 'src/first.py'), state: 'stopped' });
    const turn = (cancel_requested: boolean) =>
      jobRow({ id: 'job-a', state: 'cancelled', current_attempt_id: 1, cancel_requested });
    const { result, rerender } = renderHook(
      (asked: boolean) =>
        useSubagentTranscripts({ ...props(trajectory), threadJobs: [turn(asked)] }),
      { initialProps: false },
    );
    expect(result.current[0].events).toMatchObject([{ stoppedByOwner: undefined }]);
    rerender(true);
    expect(result.current[0].events).toMatchObject([{ stoppedByOwner: true }]);
  });

  it('reads nothing while the pane is closed', () => {
    const { result } = renderHook(() =>
      useSubagentTranscripts({ ...props(ran(read(1, 'src/first.py'))), enabled: false }),
    );
    expect(result.current).toEqual([]);
  });
});

describe('the trajectory narrowed to one subagent', () => {
  const stepsOf = (trajectory: Trajectory, agent: OverviewSubagent) =>
    subagentSteps(createStepsReader()(trajectory, []), agent).map(({ key }) => key);

  it('has the call that started it, then its steps in that attempt', () => {
    const trajectory = held(
      log([...LAUNCHES, read(1, 'a.py'), read(2, 'b.py'), text('Main'), read(1, 'c.py')]),
      log([...LAUNCHES, read(1, 'retried.py')], { attempt_id: 2, attempt_no: 2 }),
    );
    expect(stepsOf(trajectory, FIRST)).toEqual(['1:1', '1:3', '1:6']);
    expect(stepsOf(trajectory, SECOND)).toEqual(['1:2', '1:4']);
  });

  it('has the steps of its own Codex threads', () => {
    const trajectory = ran(
      read(2, 'other-call.py', 'thread-a2'),
      read(1, 'other-thread.py', 'thread-b'),
      read(1, 'both.py', 'thread-a1'),
    );
    expect(stepsOf(trajectory, codex(FIRST, ['thread-a1', 'thread-a2']))).toEqual([
      '1:1',
      '1:3',
      '1:5',
    ]);
  });
});

describe('the subagent open in Chat', () => {
  const turn: ConversationTurnDescription = {
    key: 'job-a',
    jobId: 'job-a',
    displayNo: 1,
    messages: [],
    events: turnRows([log(LAUNCHES)]),
    fallbackResponses: [],
    promptCard: null,
    forkable: false,
    prompt: 'Delegate it',
    lastResponse: '',
    isCurrent: true,
  };
  const historyTurns: ConversationTurnDescription[] = [];
  const threadJobs: AgentJobApi[] = [];
  const panels = {
    tab: 'chat',
    setTab: vi.fn(),
    subagent: { jobId: 'job-a', key: FIRST.key },
    setSubagent: vi.fn(),
    trajectorySteps: [],
  } as unknown as JobDetailPanels;
  const t = (() => '') as unknown as Parameters<typeof useOpenSubagent>[0]['t'];

  it('shows what the subagent did', () => {
    const { result } = renderHook(() =>
      useOpenSubagent({
        panels,
        currentTurn: turn,
        historyTurns,
        trajectory: ran(read(1, 'src/first.py'), read(2, 'src/second.py')),
        threadJobs,
        t,
      }),
    );
    expect(result.current.openSubagent?.key).toBe(FIRST.key);
    expect(files(result.current.subagentEvents)).toEqual(['src/first.py']);
  });
});
