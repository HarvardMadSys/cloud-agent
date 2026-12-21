// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { getAgentJob, listAllAgentThreadEvents } from '@/lib/api/agents';
import type { AgentJobApi, AgentThreadEventApi } from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { jobRow } from '@/test/agentJobs';
import { useForkLineage } from './useForkLineage';

vi.mock('@/lib/api/agents', () => ({
  getAgentJob: vi.fn(),
  listAllAgentThreadEvents: vi.fn(),
}));

afterEach(() => vi.clearAllMocks());

function event(id: number, jobId: string, turnNo: number): AgentThreadEventApi {
  return {
    id,
    attempt_id: 1,
    seq: id,
    event_type: 'message',
    payload: { text: `reply ${id}` },
    created_at: '2026-12-01T00:00:00Z',
    job_id: jobId,
    turn_no: turnNo,
  } as AgentThreadEventApi;
}

// G ran turns 1 and 2; P forked G at turn 1 and ran 2 to 4; F forked P at
// turn 3. F's turns 1 to 3 are copies: turn 1's events are G's, 2 and 3 are P's.
const TASKS: Record<string, AgentJobApi> = {
  'p-3': jobRow({ id: 'p-3', title: 'Parent task', turn_no: 3, fork_anchor_job_id: 'g-1' }),
  'g-1': jobRow({ id: 'g-1', title: 'First task', turn_no: 1, fork_anchor_job_id: null }),
};
const THREADS: Record<string, AgentThreadEventApi[]> = {
  'p-3': [event(20, 'p-2', 2), event(30, 'p-3', 3), event(40, 'p-4', 4)],
  'g-1': [event(10, 'g-1', 1), event(11, 'g-2', 2)],
};
const FORK_ROWS = [
  jobRow({ id: 'f-1', turn_no: 1, task_prompt: 'One', forked_from_job_id: 'p-1' }),
  jobRow({ id: 'f-2', turn_no: 2, task_prompt: 'Two', forked_from_job_id: 'p-2' }),
  jobRow({ id: 'f-3', turn_no: 3, task_prompt: 'Three', forked_from_job_id: 'p-3' }),
  jobRow({ id: 'f-4', turn_no: 4, task_prompt: 'Four' }),
];

function serveChain() {
  vi.mocked(getAgentJob).mockImplementation(async (id) => TASKS[id]);
  vi.mocked(listAllAgentThreadEvents).mockImplementation(async (id) => THREADS[id]);
}

describe('a fork’s lineage', () => {
  it('is null for a task that is not a fork', () => {
    const { result } = renderHook(() =>
      useForkLineage({ job: {}, threadJobs: [FORK_ROWS[3]], load: true }),
    );
    expect(result.current).toBeNull();
    expect(getAgentJob).not.toHaveBeenCalled();
  });

  it('reads the task it came from, and its steps only once they are asked for', async () => {
    serveChain();
    const { result, rerender } = renderHook(
      (load: boolean) =>
        useForkLineage({ job: { forkSourceJobId: 'p-3' }, threadJobs: FORK_ROWS, load }),
      { initialProps: false },
    );
    await waitFor(() =>
      expect(result.current?.parent).toEqual({
        anchorJobId: 'p-3',
        turnNo: 3,
        title: 'Parent task',
        state: 'ready',
      }),
    );
    expect(result.current?.inherited.status).toBe('idle');
    expect(listAllAgentThreadEvents).not.toHaveBeenCalled();
    expect(result.current?.copiedJobIds).toEqual(new Set(['f-1', 'f-2', 'f-3']));

    rerender(true);
    await waitFor(() => expect(result.current?.inherited.status).toBe('ready'));
    // Up the chain: P's own turns to the fork point, then G's up to P's.
    const steps = result.current!.inherited.steps;
    expect([...new Set(steps.map((step) => step.jobId))]).toEqual(['g-1', 'p-2', 'p-3']);
    expect(steps.some((step) => step.detail === 'One')).toBe(true);
    expect(steps.some((step) => step.detail === 'reply 40')).toBe(false);
    expect(steps.some((step) => step.detail === 'reply 11')).toBe(false);

    // Read once: closing and opening the trajectory reads nothing again.
    const reads = vi.mocked(listAllAgentThreadEvents).mock.calls.length;
    rerender(false);
    rerender(true);
    expect(vi.mocked(listAllAgentThreadEvents).mock.calls.length).toBe(reads);
  });

  it('says the task it came from was deleted, and that its steps could not be read', async () => {
    vi.mocked(getAgentJob).mockRejectedValue(new APIError('NOT_FOUND', 'Not found', 404));
    const { result } = renderHook(() =>
      useForkLineage({ job: { forkSourceJobId: 'p-3' }, threadJobs: FORK_ROWS, load: true }),
    );
    await waitFor(() => expect(result.current?.parent.state).toBe('missing'));
    await waitFor(() => expect(result.current?.inherited.status).toBe('failed'));
  });

  it.each([
    ['row', 'getAgentJob' as const],
    ['events', 'listAllAgentThreadEvents' as const],
  ])(
    'keeps what it read, and says the earliest steps are missing, when an earlier task’s %s cannot be read',
    async (_part, failing) => {
      serveChain();
      vi.mocked(getAgentJob).mockImplementation(async (id) => {
        if (failing === 'getAgentJob' && id === 'g-1') throw new APIError('NOT_FOUND', 'Gone', 404);
        return TASKS[id];
      });
      vi.mocked(listAllAgentThreadEvents).mockImplementation(async (id) => {
        if (failing === 'listAllAgentThreadEvents' && id === 'g-1') throw new Error('Bad gateway');
        return THREADS[id];
      });
      const { result } = renderHook(() =>
        useForkLineage({ job: { forkSourceJobId: 'p-3' }, threadJobs: FORK_ROWS, load: true }),
      );
      await waitFor(() => expect(result.current?.inherited.status).toBe('partial'));
      const jobs = new Set(result.current!.inherited.steps.map((step) => step.jobId));
      expect(jobs.has('p-2')).toBe(true);
      expect(jobs.has('p-3')).toBe(true);
      expect(jobs.has('g-1')).toBe(false);
    },
  );

  it('says the earliest steps are missing past the longest chain it reads', async () => {
    // a-5 forked b-4, which forked c-3, then d-2, then e-1: five tasks.
    const chain = ['a-5', 'b-4', 'c-3', 'd-2', 'e-1'];
    vi.mocked(getAgentJob).mockImplementation(async (id) => {
      const index = chain.indexOf(id);
      return jobRow({ id, turn_no: 5 - index, fork_anchor_job_id: chain[index + 1] ?? null });
    });
    vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
    const { result } = renderHook(() =>
      useForkLineage({ job: { forkSourceJobId: 'a-5' }, threadJobs: FORK_ROWS, load: true }),
    );
    await waitFor(() => expect(result.current?.inherited.status).toBe('partial'));
    expect(vi.mocked(listAllAgentThreadEvents).mock.calls.map(([id]) => id)).toEqual([
      'a-5',
      'b-4',
      'c-3',
      'd-2',
    ]);
  });

  it('reads again after a failed read: when the trajectory opens again, and on Try again', async () => {
    serveChain();
    vi.mocked(listAllAgentThreadEvents).mockRejectedValueOnce(new Error('Bad gateway'));
    const { result, rerender, unmount } = renderHook(
      (load: boolean) =>
        useForkLineage({ job: { forkSourceJobId: 'p-3' }, threadJobs: FORK_ROWS, load }),
      { initialProps: true },
    );
    await waitFor(() => expect(result.current?.inherited.status).toBe('failed'));
    rerender(false);
    rerender(true);
    await waitFor(() => expect(result.current?.inherited.status).toBe('ready'));
    expect(result.current?.inherited.retry).toBeUndefined();

    unmount();
    vi.mocked(listAllAgentThreadEvents).mockRejectedValueOnce(new Error('Bad gateway'));
    const again = renderHook(() =>
      useForkLineage({ job: { forkSourceJobId: 'p-3' }, threadJobs: FORK_ROWS, load: true }),
    );
    await waitFor(() => expect(again.result.current?.inherited.status).toBe('failed'));
    act(() => again.result.current?.inherited.retry?.());
    await waitFor(() => expect(again.result.current?.inherited.status).toBe('ready'));
  });
});
