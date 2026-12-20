// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  getAgentJob,
  getAgentJobGitMetadata,
  getAgentJobThread,
  listAllAgentThreadEvents,
  streamAgentJob,
  type AgentGitWorkspaceMetadataApi,
  type AgentJobApi,
} from '@/lib/api/agents';
import { useAgentJob } from './useAgentJob';
import { jobRow } from '@/test/agentJobs';

vi.mock('@/lib/api/agents', () => ({
  getAgentJob: vi.fn(),
  getAgentJobGit: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAllAgentThreadEvents: vi.fn(),
  streamAgentJob: vi.fn(),
}));

// The task's first turn changed a file; the follow-up is the second turn.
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
    conversation_state: state === 'queued' || state === 'running' ? state : 'idle',
    current_attempt_id: null,
    repo: 'owner/repo',
  });
const rows = new Map<string, AgentJobApi>();

function status(...paths: string[]): AgentGitWorkspaceMetadataApi {
  return {
    available: true,
    branch: 'agent/thread',
    changes: paths.map((path) => ({ path, code: ' M' })),
  };
}
/** What the server answers for a turn no host has taken: no workspace to ask. */
const NO_HOST: AgentGitWorkspaceMetadataApi = { available: false, branch: '', changes: [] };

beforeEach(() => {
  rows.clear();
  rows.set('job-1', turn(1, 'succeeded'));
  vi.mocked(getAgentJob).mockImplementation(async (id) => rows.get(id)!);
  vi.mocked(getAgentJobThread).mockImplementation(async () => ({
    thread_id: 'thread',
    jobs: [...rows.values()],
    messages: [],
    current_job_id: [...rows.keys()].at(-1),
    next_cursor: null,
  }));
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
  vi.mocked(streamAgentJob).mockReturnValue(new Promise(() => {}));
  vi.mocked(getAgentJobGitMetadata).mockImplementation(async (id) =>
    rows.get(id)?.state === 'queued' ? NO_HOST : status('parser.py'),
  );
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

/** The page on the first turn, then moved to the follow-up it sent. */
async function followUp() {
  const hook = renderHook(({ id }) => useAgentJob(id), { initialProps: { id: 'job-1' } });
  await waitFor(() => expect(hook.result.current.job?.diffFiles).toEqual(['parser.py']));
  rows.set('job-2', turn(2, 'queued'));
  hook.rerender({ id: 'job-2' });
  return hook;
}

it('keeps the changes the previous turn read while the next one waits for a host', async () => {
  let answer!: (row: AgentJobApi) => void;
  vi.mocked(getAgentJob).mockImplementation(async (id) =>
    id === 'job-2' ? new Promise((resolve) => (answer = resolve)) : rows.get(id)!,
  );
  const { result } = await followUp();
  // The new turn's row is still being read: the previous turn stays on screen.
  expect(result.current.job?.id).toBe('job-1');
  expect(result.current.job?.diffFiles).toEqual(['parser.py']);

  await act(async () => answer(rows.get('job-2')!));
  await waitFor(() => expect(result.current.job?.id).toBe('job-2'));
  await waitFor(() => expect(getAgentJobGitMetadata).toHaveBeenCalledWith('job-2'));
  await act(async () => {});
  expect(result.current.job?.diffFiles).toEqual(['parser.py']);
  expect(result.current.job?.workspaceGitMetadataPending).toBeUndefined();
});

it('reads the changes again once the next turn runs, and shows what that read says', async () => {
  const { result } = await followUp();
  await waitFor(() => expect(getAgentJobGitMetadata).toHaveBeenCalledWith('job-2'));
  await act(async () => {});
  expect(result.current.job?.diffFiles).toEqual(['parser.py']);

  // Its own status replaces the earlier one, whatever it lists.
  rows.set('job-2', turn(2, 'running'));
  vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('parser.py', 'empty.py'));
  act(() => result.current.reload());
  await waitFor(() => expect(result.current.job?.diffFiles).toEqual(['parser.py', 'empty.py']));

  vi.mocked(getAgentJobGitMetadata).mockResolvedValue(NO_HOST);
  rows.set('job-2', turn(2, 'succeeded'));
  act(() => result.current.reload());
  await waitFor(() => expect(result.current.job?.diffFiles).toEqual([]));
});

it('does not keep another conversation’s changes', async () => {
  const hook = renderHook(({ id }) => useAgentJob(id), { initialProps: { id: 'job-1' } });
  await waitFor(() => expect(hook.result.current.job?.diffFiles).toEqual(['parser.py']));
  rows.set('other', { ...turn(1, 'queued'), id: 'other', thread_id: 'other-thread' });
  vi.mocked(getAgentJobThread).mockResolvedValue({
    thread_id: 'other-thread',
    jobs: [rows.get('other')!],
    messages: [],
    next_cursor: null,
  });
  // Its own read has not answered yet.
  vi.mocked(getAgentJobGitMetadata).mockReturnValue(new Promise(() => {}));
  hook.rerender({ id: 'other' });
  await waitFor(() => expect(hook.result.current.job?.id).toBe('other'));
  expect(hook.result.current.job?.diffFiles).toEqual([]);
  expect(hook.result.current.job?.workspaceGitMetadataPending).toBe(true);
});
