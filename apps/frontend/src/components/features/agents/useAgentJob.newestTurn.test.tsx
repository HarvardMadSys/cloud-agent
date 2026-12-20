// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  getAgentJob,
  getAgentJobGitMetadata,
  getAgentJobThread,
  listAllAgentThreadEvents,
  type AgentJobApi,
  type AgentThreadApi,
} from '@/lib/api/agents';
import { useAgentJob } from './useAgentJobs';
import { jobRow } from '@/test/agentJobs';

vi.mock('@/lib/api/agents', () => ({
  getAgentJob: vi.fn(),
  getAgentJobGit: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAllAgentThreadEvents: vi.fn(),
  streamAgentJob: vi.fn(),
}));

// A conversation of two turns: the task, then a follow-up the owner stopped.
const turn = (no: number, state: AgentJobApi['state']) =>
  jobRow({
    id: `job-${no}`,
    thread_id: 'thread',
    turn_no: no,
    revision: 1,
    thread_revision: 1,
    task_prompt: no === 1 ? 'Write the parser' : 'Now handle empty input',
    title: 'Parser',
    title_source: 'manual',
    runtime: 'codex',
    model: 'model',
    state,
    current_attempt_id: null,
    repo: 'owner/repo',
  });
const TURNS = { 'job-1': turn(1, 'succeeded'), 'job-2': turn(2, 'cancelled') };

/** The anchored page: the turns up to the selected one, and the newest turn's id. */
function anchoredPage(jobId: 'job-1' | 'job-2'): AgentThreadApi {
  const jobs = jobId === 'job-1' ? [TURNS['job-1']] : [TURNS['job-1'], TURNS['job-2']];
  return {
    thread_id: 'thread',
    jobs,
    messages: jobs.map((row) => ({
      id: row.turn_no,
      job_id: row.id,
      role: 'user',
      content: row.task_prompt,
      created_at: null,
    })),
    current_job_id: 'job-2',
    next_cursor: null,
    sync_cursor: 'tail',
  };
}

beforeEach(() => {
  vi.mocked(getAgentJob).mockImplementation(async (id) => TURNS[id as keyof typeof TURNS]);
  vi.mocked(getAgentJobThread).mockImplementation(async (id) =>
    anchoredPage(id as 'job-1' | 'job-2'),
  );
  vi.mocked(getAgentJobGitMetadata).mockResolvedValue({
    available: true,
    changes: [{ path: 'parser.py', code: 'M' }],
  } as Awaited<ReturnType<typeof getAgentJobGitMetadata>>);
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('opens the newest turn when the address names an earlier one, showing nothing of the earlier', async () => {
  const onNewerTurn = vi.fn();
  const { result, rerender } = renderHook(({ id }) => useAgentJob(id, { onNewerTurn }), {
    initialProps: { id: 'job-1' },
  });

  await waitFor(() => expect(onNewerTurn).toHaveBeenCalledWith('job-2'));
  // A reload of the first turn's address must not draw a conversation that
  // ends there while its totals count the follow-up: it stays loading instead.
  expect(result.current.job).toBeNull();
  expect(result.current.loading).toBe(true);
  expect(listAllAgentThreadEvents).not.toHaveBeenCalled();
  expect(getAgentJobGitMetadata).not.toHaveBeenCalled();

  // The page puts the newest turn in its address.
  rerender({ id: 'job-2' });
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.job?.id).toBe('job-2');
  expect(result.current.job?.prompt).toBe('Now handle empty input');
  expect(result.current.job?.historyTurns?.map((row) => row.jobId)).toEqual(['job-1']);
  expect(result.current.threadJobs.map((row) => row.id)).toEqual(['job-1', 'job-2']);
  // What the Changes button counts is read for the turn on screen.
  await waitFor(() => expect(result.current.job?.diffFiles).toEqual(['parser.py']));
  expect(getAgentJobGitMetadata).toHaveBeenCalledWith('job-2');
  expect(onNewerTurn).toHaveBeenCalledOnce();
});

it('shows the same turns after opening an early turn of a long conversation as a fresh open of the newest', async () => {
  // Forty turns; an anchored page holds the selected turn and the nine before it.
  const rows = new Map(
    Array.from({ length: 40 }, (_, at) => [`job-${at + 1}`, turn(at + 1, 'succeeded')]),
  );
  vi.mocked(getAgentJob).mockImplementation(async (id) => rows.get(id)!);
  vi.mocked(getAgentJobThread).mockImplementation(async (id, options) => {
    if (!options?.anchor) throw new Error(`Unexpected history read of ${id}`);
    const selected = rows.get(id)!.turn_no;
    const jobs = [...rows.values()].filter(
      (row) => row.turn_no <= selected && row.turn_no > selected - 10,
    );
    return {
      thread_id: 'thread',
      jobs,
      messages: jobs.map((row) => ({
        id: row.turn_no,
        job_id: row.id,
        role: 'user',
        content: row.task_prompt,
        created_at: null,
      })),
      current_job_id: 'job-40',
      next_cursor: jobs[0].turn_no > 1 ? 'older' : null,
      sync_cursor: 'tail',
    };
  });
  const newest = Array.from({ length: 9 }, (_, at) => `job-${at + 31}`);
  const fresh = renderHook(() => useAgentJob('job-40', { onNewerTurn: vi.fn() }));
  await waitFor(() => expect(fresh.result.current.loading).toBe(false));
  expect(fresh.result.current.job?.historyTurns?.map((row) => row.jobId)).toEqual(newest);
  fresh.unmount();

  const onNewerTurn = vi.fn();
  const { result, rerender } = renderHook(({ id }) => useAgentJob(id, { onNewerTurn }), {
    initialProps: { id: 'job-1' },
  });
  await waitFor(() => expect(onNewerTurn).toHaveBeenCalledWith('job-40'));
  rerender({ id: 'job-40' });
  await waitFor(() => expect(result.current.loading).toBe(false));

  // The first turn, read only to find the newest, is not kept above turn 31
  // with turns 2 to 30 missing between them.
  expect(result.current.job?.historyTurns?.map((row) => row.jobId)).toEqual(newest);
  expect(result.current.threadJobs.map((row) => row.id)).toEqual([...newest, 'job-40']);
  expect(result.current.history?.hasOlder).toBe(true);
});

it('keeps an earlier turn for a reader that does not ask to move', async () => {
  const { result } = renderHook(() => useAgentJob('job-1'));

  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(result.current.job?.id).toBe('job-1');
});
