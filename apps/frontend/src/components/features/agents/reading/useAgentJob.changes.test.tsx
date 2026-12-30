// @vitest-environment jsdom
import {
  ENDED as OVER,
  endedTurn,
  hold,
  liveTurn,
  resetServer,
  rowFrame,
  runningTurn,
  serve,
  server,
  settle,
  tell,
  waitingTurn,
} from '@/test/turnReads';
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
import { GitPanel } from '@/components/features/agents/job-detail/GitPanel';
import { useAgentJob } from './useAgentJob';
import {
  shownChangeCount,
  type ShownChangeCount,
} from '@/components/features/agents/workspace/changeCount';
import { workspaceMayHaveChanged } from '@/components/features/agents/workspaceGitNews';
import { clearWorkspaceGitCache } from '@/components/features/agents/workspace/workspaceGitCache';
import { gitStatus, gitView } from '@/test/workspace';

// The Changes count in the task header and the Git panel beside it are of one workspace.

const ENDED = liveTurn({ ...OVER, repo: 'owner/repo' });
const JOB = ENDED.id;
const DEPLOYING = new APIError('workspace_unavailable', 'The host is not reachable.', 503);

const NONE = gitStatus({ available: false });

const added = (path: string) =>
  `diff --git a/${path} b/${path}\nnew file mode 100644\n--- /dev/null\n+++ b/${path}\n@@ -0,0 +1 @@\n+one`;

function status(revision: string, ...paths: string[]): AgentGitWorkspaceMetadataApi {
  return gitStatus({
    revision,
    branch: 'main',
    changes: paths.map((path) => ({ code: '??', path })),
  });
}

function view(revision: string, ...paths: string[]): AgentGitWorkspaceApi {
  const { changes } = status(revision, ...paths);
  return gitView({ revision, branch: 'main', changes, patch: paths.map(added).join('\n') });
}

function Page({ panel }: { panel: boolean }) {
  const { job } = useAgentJob(JOB);
  if (!job) return null;
  const count = shownChangeCount(job);
  return (
    <>
      <output aria-label="Badge">{count}</output>
      <GitPanel job={job} active={panel} changeCount={count} />
    </>
  );
}

const badge = () => screen.getByLabelText('Badge');
const files = () => screen.queryAllByRole('heading', { level: 3 }).map((name) => name.textContent);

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
  resetServer();
  serve([ENDED]);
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
    expect(badge()).toHaveTextContent('jobPage.changesUncounted');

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
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(gitStatus({ available: false }));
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

describe('an answer that comes late', () => {
  const mayHaveChanged = async () => {
    act(() => workspaceMayHaveChanged(ENDED.thread_id!));
    await settle();
  };
  const refresh = async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await settle();
  };

  it('of the panel, gives way to the status read that began after it', async () => {
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'bg.txt'));
    const slow = deferred<AgentGitWorkspaceApi>();
    vi.mocked(getAgentJobGit).mockReturnValue(slow.promise);
    const page = await open(true);
    await page.show(false);
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r2', 'bg.txt', 'extra.txt'));
    await mayHaveChanged();
    expect(badge()).toHaveTextContent('2');

    slow.resolve(view('r1', 'bg.txt'));
    await settle();
    expect(badge()).toHaveTextContent('2');

    vi.mocked(getAgentJobGit).mockResolvedValue(view('r2', 'bg.txt', 'extra.txt'));
    await page.show(true);
    expect(files()).toEqual(['bg.txt', 'extra.txt']);
    expect(badge()).toHaveTextContent('2');
  });

  it('of the status, gives way to the Refresh that began after it', async () => {
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'bg.txt'));
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r1', 'bg.txt'));
    await open(true);
    const slow = deferred<AgentGitWorkspaceMetadataApi>();
    vi.mocked(getAgentJobGitMetadata).mockReturnValue(slow.promise);
    await mayHaveChanged();

    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r2', 'bg.txt', 'extra.txt'));
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r2', 'bg.txt', 'extra.txt'));
    await refresh();
    expect(badge()).toHaveTextContent('2');

    slow.resolve(status('r1', 'bg.txt'));
    await settle();
    expect(files()).toEqual(['bg.txt', 'extra.txt']);
    expect(badge()).toHaveTextContent('2');
  });

  it('gives way to a status that only confirmed what the panel had read', async () => {
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'bg.txt'));
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r1', 'bg.txt'));
    const page = await open(true);
    const slow = deferred<AgentGitWorkspaceApi>();
    vi.mocked(getAgentJobGit).mockReturnValue(slow.promise);
    await refresh();
    await page.show(false);
    await mayHaveChanged();
    expect(getAgentJobGitMetadata).toHaveBeenCalledTimes(3);

    slow.resolve(view('r0', 'old.txt', 'older.txt'));
    await settle();
    expect(badge()).toHaveTextContent('1');
  });

  it('of a Refresh that found no workspace, gives way to a status read that began after it', async () => {
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'bg.txt'));
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r1', 'bg.txt'));
    const page = await open(true);
    const slow = deferred<AgentGitWorkspaceMetadataApi>();
    vi.mocked(getAgentJobGitMetadata).mockReturnValueOnce(slow.promise);
    await refresh();
    await page.show(false);
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r2', 'bg.txt', 'extra.txt'));
    await mayHaveChanged();

    slow.resolve(NONE);
    await settle();
    expect(badge()).toHaveTextContent('2');
  });

  it('of the revision on screen, still counts a rename as the panel does', async () => {
    const moved =
      'diff --git a/a.txt b/b.txt\nsimilarity index 100%\nrename from a.txt\nrename to b.txt';
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'a.txt', 'b.txt'));
    const slow = deferred<AgentGitWorkspaceApi>();
    vi.mocked(getAgentJobGit).mockReturnValue(slow.promise);
    await open(true);
    await mayHaveChanged();
    expect(badge()).toHaveTextContent('2');

    slow.resolve({ ...view('r1'), patch: moved });
    await settle();
    expect(files()).toEqual(['b.txt']);
    expect(badge()).toHaveTextContent('1');
  });

  it('does not count as current when the panel shows it again after a terminal is left', async () => {
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r1', 'bg.txt'));
    vi.mocked(getAgentJobGit).mockResolvedValue(view('r1', 'bg.txt'));
    const page = await open(true);
    await page.show(false);
    const slow = deferred<AgentGitWorkspaceMetadataApi>();
    vi.mocked(getAgentJobGitMetadata).mockReturnValue(slow.promise);
    await mayHaveChanged();
    await page.show(true);
    expect(files()).toEqual(['bg.txt']);
    expect(getAgentJobGit).toHaveBeenCalledTimes(1);
    await page.show(false);

    slow.reject(DEPLOYING);
    await settle();
    expect(badge()).toHaveTextContent('jobPage.changesUncounted');
  });
});

describe('a status read that failed', () => {
  const read = () => renderHook(() => useAgentJob(JOB)).result;
  const count = (result: ReturnType<typeof read>) =>
    result.current.job && shownChangeCount(result.current.job);

  it('is made again after a pause, and the count is unknown until it answers', async () => {
    vi.mocked(getAgentJobGitMetadata)
      .mockRejectedValueOnce(DEPLOYING)
      .mockRejectedValueOnce(DEPLOYING)
      .mockResolvedValue(status('r1', 'bg.txt', 'bg2.txt'));
    const result = read();
    await settle();
    expect(count(result)).toBe('jobPage.changesUncounted');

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

  it('has one set of retries for the task, however often it reloads, until one is answered', async () => {
    vi.mocked(getAgentJobGitMetadata).mockRejectedValue(DEPLOYING);
    const result = read();
    const calls = () => vi.mocked(getAgentJobGitMetadata).mock.calls.length;
    const reload = async () => {
      act(() => result.current.reload());
      await settle();
      await settle(3_600_000);
    };
    await settle();
    await settle(3_600_000);
    const tried = calls();

    // Each reload reads once and leaves the next try to the window's focus.
    for (let reloads = 1; reloads <= 5; reloads += 1) {
      await reload();
      expect(calls()).toBe(tried + reloads);
    }
    window.dispatchEvent(new Event('focus'));
    await settle(3_600_000);
    expect(calls()).toBe(tried + 6);

    vi.mocked(getAgentJobGitMetadata).mockResolvedValueOnce(status('r1', 'bg.txt'));
    await reload();
    expect(count(result)).toBe(1);
    await reload();
    expect(calls()).toBe(2 * tried + 7);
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
    expect(count(result)).toBe('jobPage.changesUncounted');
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

describe('the end of a turn whose status was read before it had a workspace', () => {
  const COUNTING = 'jobPage.countingChanges';
  const NOT_YET = 'jobPage.changesNotCounted';

  /** Open the running turn, end it, and return every count drawn, in order. */
  async function endTurn(answer: () => Promise<AgentGitWorkspaceMetadataApi>) {
    const running = liveTurn({ repo: 'owner/repo' });
    serve([running]);
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(NONE);
    const drawn: ShownChangeCount[] = [];
    renderHook(() => {
      const { job } = useAgentJob(running.id);
      if (!job) return;
      const count = shownChangeCount(job);
      if (drawn.at(-1) !== count) drawn.push(count);
    });
    await settle();
    expect(drawn).toEqual([COUNTING, NOT_YET]);

    vi.mocked(getAgentJobGitMetadata).mockImplementation(async () => {
      await new Promise((resolve) => setTimeout(resolve, 200));
      return answer();
    });
    serve([{ ...ENDED, revision: 2 }]);
    await tell(rowFrame(ENDED));
    await settle(100);
    // The row says that the turn has ended, and no status has answered since.
    expect(drawn).toEqual([COUNTING, NOT_YET, COUNTING]);
    await settle(200);
    return drawn;
  }

  it('leaves the dash until the status answers again', async () => {
    const drawn = await endTurn(async () => status('r1', 'bg.txt', 'extra.txt'));
    expect(drawn).toEqual([COUNTING, NOT_YET, COUNTING, 2]);
  });

  it('leaves the dash when that read fails', async () => {
    const drawn = await endTurn(async () => Promise.reject(DEPLOYING));
    expect(drawn).toEqual([COUNTING, NOT_YET, COUNTING, 'jobPage.changesUncounted']);
  });

  it('counts none once the ended turn’s own read finds no workspace', async () => {
    const drawn = await endTurn(async () => NONE);
    expect(drawn).toEqual([COUNTING, NOT_YET, COUNTING, 0]);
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

describe('the changes of a conversation, in its next turn', () => {
  /** What the server answers for a turn no host has taken: no workspace to ask. */
  const served = async (id: string) =>
    server.jobs.find((job) => job.id === id)?.state === 'queued' ? NONE : status('r1', 'a.py');

  async function followUp() {
    vi.mocked(getAgentJobGitMetadata).mockImplementation(served);
    serve([endedTurn(1)]);
    const page = renderHook(({ id }) => useAgentJob(id), { initialProps: { id: 'job-1' } });
    await settle();
    expect(page.result.current.job?.diffFiles).toEqual(['a.py']);
    server.jobs = [endedTurn(1), waitingTurn(2)];
    return page;
  }

  it('are those of the turn before it while it waits for a host', async () => {
    const { result, rerender } = await followUp();
    const row = hold('row');
    rerender({ id: 'job-2' });
    await settle();
    expect(result.current.job?.id).toBe('job-1');
    expect(result.current.job?.diffFiles).toEqual(['a.py']);
    await row.release();
    expect(result.current.job?.id).toBe('job-2');
    expect(getAgentJobGitMetadata).toHaveBeenLastCalledWith('job-2');
    expect(result.current.job?.diffFiles).toEqual(['a.py']);
    expect(result.current.job?.workspaceGitMetadataPending).toBeUndefined();
  });

  it('are read again once it runs, and are what that read says', async () => {
    const { result, rerender } = await followUp();
    rerender({ id: 'job-2' });
    await settle();
    server.jobs = [endedTurn(1), runningTurn(2)];
    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(status('r2', 'a.py', 'b.py'));
    await tell(rowFrame(runningTurn(2)));
    expect(result.current.job?.diffFiles).toEqual(['a.py', 'b.py']);

    vi.mocked(getAgentJobGitMetadata).mockResolvedValue(NONE);
    server.jobs = [endedTurn(1), endedTurn(2)];
    await tell(rowFrame(endedTurn(2)));
    expect(result.current.job?.diffFiles).toEqual([]);
  });

  it('are not those of another conversation', async () => {
    const { result, rerender } = await followUp();
    server.jobs = [endedTurn(1), { ...waitingTurn(1), id: 'other', thread_id: 'elsewhere' }];
    vi.mocked(getAgentJobGitMetadata).mockReturnValue(new Promise(() => undefined));
    rerender({ id: 'other' });
    await settle();
    expect(result.current.job?.id).toBe('other');
    expect(result.current.job?.diffFiles).toEqual([]);
    expect(result.current.job?.workspaceGitMetadataPending).toBe(true);
  });
});
