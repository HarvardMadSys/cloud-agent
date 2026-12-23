// @vitest-environment jsdom
import { liveTurn, serveTurn } from '@/test/turnReads';
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentJobGit,
  getAgentJobGitMetadata,
  type AgentGitWorkspaceApi,
  type AgentGitWorkspaceMetadataApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { setPageHidden } from '@/test/pageVisibility';
import { GitPanel } from './job-detail/GitPanel';
import { useAgentJob } from './useAgentJob';
import { workspaceMayHaveChanged } from './workspace/workspaceGitNews';
import { clearWorkspaceGitCache } from './workspace/workspaceGitCache';
import { knownChangeCount } from './workspace/workspaceGitMetadata';

// The Changes count in the task header and the Git panel beside it are of one workspace.

const ENDED = liveTurn({
  state: 'succeeded',
  conversation_state: 'idle',
  repo: 'owner/repo',
});
const JOB = ENDED.id;
const DEPLOYING = new APIError('workspace_unavailable', 'The host is not reachable.', 503);

const added = (path: string) =>
  `diff --git a/${path} b/${path}\nnew file mode 100644\n--- /dev/null\n+++ b/${path}\n@@ -0,0 +1 @@\n+one`;

function status(revision: string, ...paths: string[]): AgentGitWorkspaceMetadataApi {
  return {
    available: true,
    revision,
    branch: 'main',
    changes: paths.map((path) => ({ code: '??', path })),
    change_count: paths.length,
  };
}

function view(revision: string, ...paths: string[]): AgentGitWorkspaceApi {
  return { ...status(revision, ...paths), patch: paths.map(added).join('\n'), commits: [] };
}

function Page({ panel }: { panel: boolean }) {
  const { job } = useAgentJob(JOB);
  if (!job) return null;
  return (
    <>
      <output aria-label="Badge">{String(knownChangeCount(job))}</output>
      <GitPanel job={job} active={panel} changeCount={knownChangeCount(job)} />
    </>
  );
}

const badge = () => screen.getByLabelText('Badge');
const files = () => screen.queryAllByRole('heading', { level: 3 }).map((name) => name.textContent);
const settle = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));

async function open(panel = false) {
  const page = render(<Page panel={panel} />);
  await settle();
  return {
    ...page,
    show: async (shown: boolean) => {
      page.rerender(<Page panel={shown} />);
      await settle();
    },
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  setPageHidden(false);
  clearWorkspaceGitCache();
  serveTurn(ENDED);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.mocked(getAgentJobGit).mockReset();
  vi.mocked(getAgentJobGitMetadata).mockReset();
});

describe('what the Git panel reads', () => {
  it('is what the badge says, when the status read before it failed', async () => {
    vi.mocked(getAgentJobGitMetadata).mockRejectedValue(DEPLOYING);
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r1', 'bg.txt', 'bg2.txt', 'extra.txt'));
    const page = await open();
    expect(badge()).toHaveTextContent('undefined');

    await page.show(true);

    expect(files()).toEqual(['bg.txt', 'bg2.txt', 'extra.txt']);
    expect(badge()).toHaveTextContent('3');
    expect(getAgentJobGit).toHaveBeenCalledTimes(1);
    // The status reads that go on failing after it take nothing away.
    const failed = vi.mocked(getAgentJobGitMetadata).mock.calls.length;
    await settle(300_000);
    expect(vi.mocked(getAgentJobGitMetadata).mock.calls.length).toBeGreaterThan(failed);
    expect(badge()).toHaveTextContent('3');
  });

  it('does not end the retries of a status read, since the panel may show an earlier read', async () => {
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'bg.txt'));
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r1', 'bg.txt'));
    const page = await open(true);
    await page.show(false);

    // A command in a terminal made a file, and the panel is opened while the status read fails.
    vi.mocked(getAgentJobGitMetadata).mockRejectedValueOnce(DEPLOYING);
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r2', 'bg.txt', 'extra.txt'));
    act(() => workspaceMayHaveChanged(ENDED.thread_id!));
    await page.show(true);
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r2', 'bg.txt', 'extra.txt'));
    await settle(10_000);

    expect(files()).toEqual(['bg.txt', 'extra.txt']);
    expect(badge()).toHaveTextContent('2');
  });

  it('is what the badge says, when Refresh finds a file made since the status was read', async () => {
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'bg.txt'));
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r1', 'bg.txt'));
    await open(true);
    expect(badge()).toHaveTextContent('1');

    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r2', 'bg.txt', 'extra.txt'));
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r2', 'bg.txt', 'extra.txt'));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await settle();

    expect(files()).toEqual(['bg.txt', 'extra.txt']);
    expect(badge()).toHaveTextContent('2');
  });

  it('is what the badge goes on saying, when the status names both ends of a rename', async () => {
    const moved =
      'diff --git a/a.txt b/b.txt\nsimilarity index 100%\nrename from a.txt\nrename to b.txt';
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'a.txt', 'b.txt'));
    vi.mocked(getAgentJobGit).mockResolvedValue({ ...view('r1'), patch: moved });
    await open(true);
    expect(files()).toEqual(['b.txt']);
    expect(badge()).toHaveTextContent('1');

    act(() => workspaceMayHaveChanged(ENDED.thread_id!));
    await settle();

    expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(2);
    expect(badge()).toHaveTextContent('1');
    expect(getAgentJobGit).toHaveBeenCalledTimes(1);
  });

  it('is read on Refresh, when the status found no workspace', async () => {
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue({
      available: false,
      branch: '',
      changes: [],
    });
    await open(true);
    expect(screen.getByText('Workspace not ready')).toBeInTheDocument();
    expect(getAgentJobGit).not.toHaveBeenCalled();

    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'bg.txt'));
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r1', 'bg.txt'));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await settle();

    expect(files()).toEqual(['bg.txt']);
    expect(badge()).toHaveTextContent('1');
  });
});

describe('a status read that failed', () => {
  const read = () => renderHook(() => useAgentJob(JOB)).result;
  const count = (result: ReturnType<typeof read>) =>
    result.current.job && knownChangeCount(result.current.job);

  it('is made again after a pause, and the count is unknown until it answers', async () => {
    vi.mocked(getAgentJobGitMetadata)
      .mockRejectedValueOnce(DEPLOYING)
      .mockRejectedValueOnce(DEPLOYING)
      .mockResolvedValue(status('r1', 'bg.txt', 'bg2.txt'));
    const result = read();
    await settle();
    expect(count(result)).toBeUndefined();
    expect(result.current.job?.workspaceGitMetadataFailed).toBe(true);

    await settle(10_000);

    expect(count(result)).toBe(2);
    await settle(300_000);
    expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(3);
  });

  it('is made a few times with longer pauses, then once more when the window has focus again', async () => {
    vi.mocked(getAgentJobGitMetadata).mockRejectedValue(DEPLOYING);
    const result = read();
    await settle();
    expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(1);
    await settle(3_600_000);
    const tried = vi.mocked(getAgentJobGitMetadata).mock.calls.length;
    expect(tried).toBeGreaterThan(3);
    expect(tried).toBeLessThan(10);

    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'bg.txt'));
    window.dispatchEvent(new Event('focus'));
    await settle();
    expect(count(result)).toBe(1);

    window.dispatchEvent(new Event('focus'));
    await settle(3_600_000);
    expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(tried + 1);
  });

  it('is not made again when the answer would be the same', async () => {
    vi.mocked(getAgentJobGitMetadata).mockRejectedValue(
      new APIError('agent_job_not_found', 'No such task.', 404),
    );
    const result = read();
    await settle(3_600_000);
    window.dispatchEvent(new Event('focus'));
    await settle();

    expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(1);
    expect(count(result)).toBeUndefined();
  });

  it('is left alone once the page is closed', async () => {
    vi.mocked(getAgentJobGitMetadata).mockRejectedValue(DEPLOYING);
    const { unmount } = renderHook(() => useAgentJob(JOB));
    await settle();
    unmount();
    await settle(3_600_000);
    expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(1);
  });
});

it('reads the status again when a terminal may have changed the files, and keeps the count until then', async () => {
  vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'bg.txt'));
  await open();
  const answer = deferred<AgentGitWorkspaceMetadataApi>();
  vi.mocked(getAgentJobGitMetadata).mockReturnValue(answer.promise);

  act(() => workspaceMayHaveChanged('another-thread'));
  await settle();
  expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(1);
  act(() => workspaceMayHaveChanged(ENDED.thread_id!));
  await settle();
  expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(2);
  expect(badge()).toHaveTextContent('1');

  answer.resolve(status('r2', 'bg.txt', 'extra.txt'));
  await settle();
  expect(badge()).toHaveTextContent('2');
});
