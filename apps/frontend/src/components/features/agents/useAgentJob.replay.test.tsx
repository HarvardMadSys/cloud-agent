// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentJob,
  getAgentJobGitMetadata,
  getAgentJobThread,
  listAllAgentThreadEvents,
  streamAgentJob,
  type AgentJobApi,
  type AgentThreadApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { StreamRefusedError } from '@/lib/api/reconnect';
import { APIError } from '@/lib/utils/errors';
import { jobRow } from '@/test/agentJobs';
import { resumeAfter } from './conversation/threadHistory';
import { useAgentJob } from './useAgentJobs';

vi.mock('@/lib/api/agents', () => ({
  getAgentJob: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAllAgentThreadEvents: vi.fn(),
  streamAgentJob: vi.fn(),
}));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getAgentJobGitMetadata).mockResolvedValue({
    available: false,
  } as Awaited<ReturnType<typeof getAgentJobGitMetadata>>);
});

afterEach(() => cleanup());

function turn(id: string, turn_no: number, state: AgentJobApi['state'] = 'succeeded') {
  return jobRow({
    id,
    thread_id: 'thread',
    state,
    current_attempt_id: turn_no,
    turn_no,
    task_prompt: `Question ${turn_no}`,
    runtime: 'codex',
    model: 'test',
    title_source: 'generated',
  });
}

function stored(id: number, job: AgentJobApi): AgentThreadEventApi {
  return {
    id,
    seq: id,
    attempt_id: job.turn_no!,
    event_type: 'message',
    payload: { text: `Reply ${id}` },
    job_id: job.id,
    turn_no: job.turn_no!,
    created_at: '2026-12-04T10:00:00.000Z',
  } as AgentThreadEventApi;
}

/** The conversation as the server answers it: rows as they are now, events after a cursor. */
function serve(turns: AgentJobApi[], log: AgentThreadEventApi[]) {
  vi.mocked(getAgentJob).mockImplementation(async (id) => turns.find((job) => job.id === id)!);
  vi.mocked(getAgentJobThread).mockImplementation(
    async () => ({ thread_id: 'thread', jobs: [...turns], messages: [] }) as AgentThreadApi,
  );
  vi.mocked(listAllAgentThreadEvents).mockImplementation(async (_id, options) =>
    log.filter((row) => row.id > (options?.after ?? 0)).sort((a, b) => a.id - b.id),
  );
}

function readCursors(): number[] {
  return vi.mocked(listAllAgentThreadEvents).mock.calls.map(([, options]) => options!.after!);
}

const ids = (rows: readonly AgentThreadEventApi[]) => rows.map((row) => row.id);

describe('useAgentJob reading the conversation again', () => {
  it('reads nothing again of turns that had ended when it was read', async () => {
    const turns = [turn('turn-1', 1), turn('turn-2', 2)];
    const log = [
      stored(1, turns[0]),
      stored(2, turns[0]),
      stored(3, turns[1]),
      stored(4, turns[1]),
    ];
    serve(turns, log);
    vi.mocked(streamAgentJob).mockImplementation(() => new Promise(() => undefined));
    const { result } = renderHook(() => useAgentJob('turn-2'));
    await waitFor(() => expect(result.current.loading).toBe(false));

    act(() => result.current.reload());
    await waitFor(() => expect(readCursors()).toHaveLength(2));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(readCursors()).toEqual([0, 4]);
    expect(ids(result.current.events)).toEqual([1, 2, 3, 4]);
  });

  it('reads the running turn again, which brings a lower id that committed after a higher one', async () => {
    const turns = [turn('turn-1', 1), turn('turn-2', 2, 'running')];
    // Event 4 was still committing when the first read found 5.
    const late = stored(4, turns[1]);
    const log = [
      stored(1, turns[0]),
      stored(2, turns[0]),
      stored(3, turns[1]),
      stored(5, turns[1]),
    ];
    serve(turns, log);
    // The turn's stream is refused with a 502, so the conversation is read again.
    vi.mocked(streamAgentJob)
      .mockImplementationOnce(async (_id, options) => {
        log.push(late);
        options.onError?.(new StreamRefusedError(new APIError('bad', 'Bad gateway', 502), 0));
      })
      .mockImplementation(() => new Promise(() => undefined));
    const { result } = renderHook(() => useAgentJob('turn-2'));

    await waitFor(() => expect(readCursors()).toHaveLength(2));
    await waitFor(() => expect(result.current.loading).toBe(false));
    // The ended turn is kept as it was; the running one is read from its start.
    expect(readCursors()).toEqual([0, 2]);
    expect(ids(result.current.events)).toEqual([1, 2, 3, 4, 5]);
  });

  it('keeps every event exactly once across a turn ending and the next one starting', async () => {
    const turns = [turn('turn-1', 1), turn('turn-2', 2, 'running')];
    const log = [
      stored(1, turns[0]),
      stored(2, turns[0]),
      stored(3, turns[1]),
      stored(4, turns[1]),
    ];
    serve(turns, log);
    vi.mocked(streamAgentJob).mockImplementation(() => new Promise(() => undefined));
    const { result, rerender } = renderHook(({ id }) => useAgentJob(id), {
      initialProps: { id: 'turn-2' },
    });
    await waitFor(() => expect(result.current.loading).toBe(false));
    const stream = vi.mocked(streamAgentJob).mock.calls[0][1];

    log.push(stored(5, turns[1]), stored(6, turns[1]));
    act(() => log.slice(4).forEach((row) => stream.onEvent(row)));
    turns[1] = { ...turns[1], state: 'succeeded' };
    await act(async () => stream.onFinished?.({ state: 'succeeded', published_pr_url: null }));
    await waitFor(() => expect(readCursors()).toHaveLength(2));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(ids(result.current.events)).toEqual([1, 2, 3, 4, 5, 6]);

    const next = turn('turn-3', 3, 'running');
    turns.push(next);
    log.push(stored(7, next));
    rerender({ id: next.id });
    await waitFor(() => expect(result.current.job?.id).toBe(next.id));
    await waitFor(() => expect(result.current.loading).toBe(false));
    // Turn 2 was read again when it ended, and not once it had.
    expect(readCursors()).toEqual([0, 2, 6]);
    expect(ids(result.current.events)).toEqual([1, 2, 3, 4, 5, 6, 7]);
  });
});

describe('resumeAfter', () => {
  const [first, second] = [turn('turn-1', 1), turn('turn-2', 2)];
  const held = [stored(1, first), stored(2, first), stored(5, second), stored(6, second)];
  const as = (state: AgentJobApi['state']) => [first, { ...second, state }];

  it('resumes after the log once its newest turn had ended', () => {
    expect(resumeAfter(held, as('failed'))).toBe(6);
    expect(resumeAfter(held, as('cancelled'))).toBe(6);
  });

  it('reads the newest turn again from its first event once it had been claimed', () => {
    expect(resumeAfter(held, as('running'))).toBe(4);
  });

  it('reads the two newest turns again when the newest had not been claimed', () => {
    expect(resumeAfter(held, as('queued'))).toBe(0);
    expect(resumeAfter(held, [first])).toBe(0);
    expect(resumeAfter(held.slice(2), as('queued'))).toBe(4);
  });

  it('takes the furthest any row says the turn had got', () => {
    expect(resumeAfter(held, [...as('queued'), ...as('running')])).toBe(4);
    expect(resumeAfter(held, [...as('succeeded'), ...as('running')])).toBe(6);
  });

  it('reads from the start without a log', () => {
    expect(resumeAfter([], as('succeeded'))).toBe(0);
  });
});
