// @vitest-environment jsdom
import { cleanup, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi, AgentThreadEventApi } from '@/lib/api/agents';
import { jobRow } from '@/test/agentJobs';
import { displayEvents, ownedBySubagent, subagentDisplayEvents } from '../adapt/transcriptFold';
import { turnActivityOverview, type OverviewSubagent } from '../conversation/activityOverview';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import type { AgentEvent } from '../types';
import { useSubagentTranscripts } from './subagentTranscripts';
import type { JobDetailPanels } from './useJobDetailPanels';
import { useOpenSubagent } from './useOpenSubagent';

vi.mock('../adapt/transcriptFold', async (importOriginal) => {
  const original = await importOriginal<typeof import('../adapt/transcriptFold')>();
  return {
    ...original,
    ownedBySubagent: vi.fn(original.ownedBySubagent),
    subagentDisplayEvents: vi.fn(original.subagentDisplayEvents),
  };
});
const owned = vi.mocked(ownedBySubagent);
const folded = vi.mocked(subagentDisplayEvents);
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function stored(
  id: number,
  eventType: string,
  payload: Record<string, unknown>,
  { jobId = 'job-a', attemptId = 1 } = {},
): AgentThreadEventApi {
  return {
    id,
    job_id: jobId,
    turn_no: 1,
    attempt_id: attemptId,
    seq: id,
    event_type: eventType,
    payload,
    created_at: null,
  };
}

function read(id: number, parent: string, file: string, scope?: Parameters<typeof stored>[3]) {
  return stored(
    id,
    'tool_use',
    { id: `read-${id}`, name: 'Read', input: { file_path: file }, parent_tool_use_id: parent },
    scope,
  );
}

const LAUNCHES = [
  stored(1, 'tool_use', { id: 'toolu_a', name: 'Agent', input: { description: 'First' } }),
  stored(2, 'tool_use', { id: 'toolu_b', name: 'Agent', input: { description: 'Second' } }),
  stored(3, 'tool_result', { tool_use_id: 'toolu_a', content: 'First done' }),
  stored(4, 'tool_result', { tool_use_id: 'toolu_b', content: 'Second done' }),
];
const [FIRST, SECOND] = turnActivityOverview(
  displayEvents(LAUNCHES).map((event) => ({ ...event, attemptNo: 1 })),
).subagents;

function files(rows: AgentEvent[]): unknown[] {
  return rows.flatMap((row) =>
    row.kind === 'tool_use' ? [(row.input as { file_path?: string }).file_path] : [],
  );
}

function subagentTranscript(
  events: readonly AgentThreadEventApi[],
  jobId: string,
  agent: OverviewSubagent,
  threadJobs: readonly AgentJobApi[],
): AgentEvent[] {
  const subagents = [agent];
  const { result } = renderHook(() =>
    useSubagentTranscripts({ enabled: true, events, jobId, subagents, threadJobs }),
  );
  return result.current[0].events;
}

describe('a subagent’s transcript', () => {
  it('reads the records it owns in the turn and attempt that started it', () => {
    const events = [
      ...LAUNCHES,
      read(10, 'toolu_a', 'src/first.py'),
      read(11, 'toolu_b', 'src/second.py'),
      // Another attempt and another turn may reuse the call's id.
      read(12, 'toolu_a', 'src/retried.py', { attemptId: 2 }),
      read(13, 'toolu_a', 'src/elsewhere.py', { jobId: 'job-b' }),
    ];

    expect(files(subagentTranscript(events, 'job-a', FIRST, []))).toEqual(['src/first.py']);
    expect(files(subagentTranscript(events, 'job-a', SECOND, []))).toEqual(['src/second.py']);
  });
});

describe('every box’s transcript', () => {
  const props = (events: AgentThreadEventApi[], enabled = true) => ({
    enabled,
    events,
    jobId: 'job-a',
    subagents: [FIRST, SECOND],
    threadJobs: [],
  });

  it('keeps a box’s rows while only another subagent records', () => {
    const before = [...LAUNCHES, read(10, 'toolu_a', 'src/first.py')];
    const { result, rerender } = renderHook((input) => useSubagentTranscripts(input), {
      initialProps: props(before),
    });
    const [first, second] = result.current;
    expect(first.agent).toBe(FIRST);
    expect(files(first.events)).toEqual(['src/first.py']);
    expect(second.events).toEqual([]);

    // The stream appends, so the records already read keep their identity.
    const arrived = [...before, read(11, 'toolu_b', 'src/second.py')];
    rerender(props(arrived));
    expect(result.current[0].events).toBe(first.events);
    expect(files(result.current[1].events)).toEqual(['src/second.py']);

    const unchanged = result.current;
    rerender(props([...arrived, stored(20, 'message', { text: 'The main agent’s own' })]));
    expect(result.current[0].events).toBe(unchanged[0].events);
    expect(result.current[1].events).toBe(unchanged[1].events);
  });

  it('asks only of the records that name a subagent, however long the run is', () => {
    const chatter = Array.from({ length: 1_000 }, (_, at) =>
      stored(100 + at, 'message', { text: `Line ${at}` }),
    );
    const events = [...LAUNCHES, ...chatter, read(2_000, 'toolu_a', 'src/first.py')];
    const { result, rerender } = renderHook((input) => useSubagentTranscripts(input), {
      initialProps: props(events),
    });
    expect(files(result.current[0].events)).toEqual(['src/first.py']);
    expect(owned.mock.calls.length).toBeLessThanOrEqual(1);

    owned.mockClear();
    rerender(props([...events, read(2_001, 'toolu_b', 'src/second.py')]));
    expect(files(result.current[1].events)).toEqual(['src/second.py']);
    expect(owned.mock.calls.length).toBeLessThanOrEqual(2);
  });

  it('gives a record to the Codex thread it names over the call it names, in order', () => {
    const codex = (agent: OverviewSubagent, targets: string[]): OverviewSubagent => ({
      ...agent,
      activity: { ...agent.activity, targets },
    });
    const on = (id: number, parent: string, thread: string | undefined, file: string) => {
      const event = read(id, parent, file);
      return { ...event, payload: { ...event.payload, agent_thread_id: thread } };
    };
    const events = [
      ...LAUNCHES,
      on(10, 'toolu_b', 'thread-a2', 'other-call.py'),
      on(11, 'toolu_a', 'thread-b', 'other-thread.py'),
      on(12, 'toolu_a', undefined, 'no-thread.py'),
      on(13, 'toolu_a', 'thread-a1', 'both.py'),
    ];
    const first = subagentTranscript(events, 'job-a', codex(FIRST, ['thread-a1', 'thread-a2']), []);
    expect(files(first)).toEqual(['other-call.py', 'no-thread.py', 'both.py']);
    const second = subagentTranscript(events, 'job-a', codex(SECOND, ['thread-b']), []);
    expect(files(second)).toEqual(['other-thread.py']);
  });

  it('says a call was stopped by the owner once the turn’s Stop is known', () => {
    const events = [
      ...LAUNCHES,
      read(10, 'toolu_a', 'src/first.py'),
      stored(11, 'status', { phase: 'cancelled' }),
    ];
    const turn = (cancel_requested: boolean) =>
      jobRow({ id: 'job-a', state: 'cancelled', current_attempt_id: 1, cancel_requested });
    const { result, rerender } = renderHook(
      (asked: boolean) => useSubagentTranscripts({ ...props(events), threadJobs: [turn(asked)] }),
      { initialProps: false },
    );
    const before = result.current[0].events;
    rerender(true);
    expect(result.current[0].events).not.toBe(before);
    expect(folded).toHaveBeenLastCalledWith(
      expect.anything(),
      expect.anything(),
      expect.objectContaining({ cancel_requested: true }),
    );
  });

  it('reads nothing while the pane is closed', () => {
    const { result } = renderHook(() =>
      useSubagentTranscripts(props([...LAUNCHES, read(10, 'toolu_a', 'src/first.py')], false)),
    );
    expect(result.current).toEqual([]);
  });
});

describe('the subagent open in Chat', () => {
  const turn: ConversationTurnDescription = {
    key: 'job-a',
    jobId: 'job-a',
    displayNo: 1,
    messages: [],
    events: displayEvents(LAUNCHES).map((event) => ({ ...event, attemptNo: 1 })),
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

  it('is folded again only when it records something itself', () => {
    const { result, rerender } = renderHook(
      (events: AgentThreadEventApi[]) =>
        useOpenSubagent({ panels, currentTurn: turn, historyTurns, events, threadJobs, t }),
      { initialProps: [...LAUNCHES, read(10, 'toolu_a', 'src/first.py')] },
    );
    const before = result.current.subagentEvents;
    expect(files(before)).toEqual(['src/first.py']);

    const others = [
      ...LAUNCHES,
      read(10, 'toolu_a', 'src/first.py'),
      read(11, 'toolu_b', 'src/second.py'),
    ];
    // The records already read keep their identity, as in the page's store.
    rerender(others);
    const settled = result.current.subagentEvents;
    folded.mockClear();
    rerender([...others, stored(20, 'message', { text: 'The main agent’s own' })]);
    expect(folded).not.toHaveBeenCalled();
    expect(result.current.subagentEvents).toBe(settled);

    rerender([...others, read(21, 'toolu_a', 'src/third.py')]);
    expect(folded).toHaveBeenCalledOnce();
    expect(files(result.current.subagentEvents)).toEqual(['src/first.py', 'src/third.py']);
  });
});
