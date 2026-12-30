// @vitest-environment jsdom
import { conversationOf, settledTurn } from '@/test/jobDetailPage';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getAgentJobGit,
  getAgentJobImage,
  listAgentJobArtifactImages,
  type AgentJobApi,
} from '@/lib/api/agents';
import { clearScreenshotListings } from '@/components/features/agents/conversation/TurnScreenshots';
import { JobDetail } from './JobDetail';
import { NO_TRAJECTORY } from '@/lib/trajectory/trajectory';
import { happened, turnLog } from '@/test/trajectories';
import { gitStatus, gitView } from '@/test/workspace';

const stepsRead = vi.hoisted(() => vi.fn());
vi.mock('@/components/features/agents/trajectory/trajectorySteps', async (importOriginal) => {
  const original =
    await importOriginal<
      typeof import('@/components/features/agents/trajectory/trajectorySteps')
    >();
  const createStepsReader: typeof original.createStepsReader = () => {
    const read = original.createStepsReader();
    return (...args) => {
      stepsRead(...args);
      return read(...args);
    };
  };
  return { ...original, createStepsReader };
});

function rawJob(id: string, turn: number, overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return settledTurn(id, turn, {
    thread_id: 'results-thread',
    title: 'Recorded result review',
    runtime: 'codex',
    ...overrides,
  });
}

function patch(path: string, added: string): string {
  return [
    `diff --git a/${path} b/${path}`,
    'index 111..222 100644',
    `--- a/${path}`,
    `+++ b/${path}`,
    '@@ -1 +1 @@',
    '-before',
    `+${added}`,
    '',
  ].join('\n');
}

/** The log of a turn that recorded its changes in `diffs`. */
const recorded = (job: AgentJobApi, diffs: string[], facts = {}) =>
  turnLog(
    job,
    diffs.map((output) => happened('diff', {}, { output, facts })),
  );

const LIVE_PATCH = patch('src/live-workspace.tsx', 'live workspace content');

function fixture(
  jobs = [rawJob('history-turn', 1), rawJob('current-turn', 2)],
  /** Facts of the recorded diffs. */
  facts = {},
) {
  const attempts = jobs.map((job) => {
    const path = job.id === 'history-turn' ? 'src/history.tsx' : 'src/current.tsx';
    return recorded(job, [patch(path, `${job.id} recorded content`)], facts);
  });
  const page = conversationOf(jobs, attempts, {
    open: jobs.find((job) => job.id === 'current-turn'),
    replies: Object.fromEntries(jobs.map(({ id }) => [id, [{ content: `Answer for ${id}` }]])),
    gitMetadata: gitStatus({
      branch: 'main',
      changes: [{ code: ' M', path: 'src/live-workspace.tsx' }],
    }),
  });
  return { ...page, userId: 'result-owner' };
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.mocked(getAgentJobGit)
    .mockReset()
    .mockResolvedValue(
      gitView({
        branch: 'agent/results-thread',
        changes: [{ code: 'M', path: 'src/live-workspace.tsx' }],
        patch: LIVE_PATCH,
      }),
    );
});

afterEach(cleanup);

describe('recorded results in the conversation', () => {
  it('reads the steps only once Trajectory shows them, and again only once there are more', async () => {
    const props = fixture();
    const { rerender } = render(<JobDetail {...props} />);
    expect(stepsRead).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    fireEvent.change(await screen.findByLabelText('Search steps'), {
      target: { value: 'current' },
    });
    expect(stepsRead).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'chat' }));

    const current = props.threadJobs[1];
    const trajectory = new Map(props.trajectory).set(current.id, [
      recorded(current, [patch('src/current.tsx', 'before'), patch('src/new.ts', 'new')]),
    ]);
    rerender(<JobDetail {...props} trajectory={trajectory} />);
    expect(stepsRead).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    expect(stepsRead).toHaveBeenCalledTimes(2);
    expect(stepsRead).toHaveBeenLastCalledWith(trajectory, props.threadJobs);
  });

  it('moves keyboard focus into the recorded workspace and restores the file opener when closed', async () => {
    render(<JobDetail {...fixture()} />);
    const opener = screen.getByRole('button', {
      name: 'Open recorded diff for src/history.tsx',
    });
    opener.focus();
    expect(opener).toHaveFocus();
    fireEvent.click(opener);

    const git = screen.getByRole('tab', { name: /^Git/ });
    expect(git).toHaveAttribute('aria-selected', 'true');
    expect(git).toHaveFocus();
    expect(await screen.findByRole('region', { name: 'Recorded changes · Run 1' })).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
    await waitFor(() => expect(opener).toHaveFocus());
    expect(screen.queryByRole('region', { name: 'Task workspace' })).not.toBeInTheDocument();
  });

  it('opens a historical file from its producing turn without fetching the shared live diff', async () => {
    const props = fixture();
    render(<JobDetail {...props} />);
    const historical = screen.getByRole('region', { name: 'Run 1' });
    const result = within(historical).getByRole('region', { name: 'Recorded run results' });
    expect(result).toHaveAttribute('data-recorded-job-id', 'history-turn');
    expect(within(result).queryByText('src/live-workspace.tsx')).not.toBeInTheDocument();
    fireEvent.click(
      within(result).getByRole('button', { name: 'Open recorded diff for src/history.tsx' }),
    );
    const recorded = await screen.findByRole('region', { name: 'Recorded changes · Run 1' });
    expect(recorded).toHaveTextContent('src/history.tsx');
    expect(recorded).toHaveTextContent('+history-turn recorded content');
    expect(recorded).not.toHaveTextContent('live workspace content');
    expect(recorded).not.toHaveTextContent('+current-turn recorded content');
    expect(recorded.querySelector('[data-recorded-job-id]')).toHaveAttribute(
      'data-recorded-job-id',
      'history-turn',
    );
    await waitFor(() => expect(getAgentJobGit).not.toHaveBeenCalled());

    fireEvent.click(within(recorded).getByRole('button', { name: 'Back to current workspace' }));
    await waitFor(() => expect(getAgentJobGit).toHaveBeenCalledWith('current-turn'));
    expect(
      screen.queryByRole('region', { name: 'Recorded changes · Run 1' }),
    ).not.toBeInTheDocument();
  });

  it('shows an earlier turn the screenshots taken while it ran', async () => {
    clearScreenshotListings();
    URL.createObjectURL = vi.fn(() => 'blob:turn-1');
    URL.revokeObjectURL = vi.fn();
    vi.mocked(getAgentJobImage).mockResolvedValue(new Blob(['png'], { type: 'image/png' }));
    vi.mocked(listAgentJobArtifactImages).mockResolvedValue({
      images: [
        {
          path: '.cloud-agent-artifacts/example.com.png',
          size: 68104,
          modified_at: Date.parse('2026-11-06T01:39:00Z') / 1000,
        },
      ],
      truncated: false,
    });
    const props = fixture([
      rawJob('history-turn', 1, {
        started_at: '2026-11-06T01:38:05Z',
        finished_at: '2026-11-06T01:39:09Z',
      }),
      rawJob('current-turn', 2, {
        started_at: '2026-11-08T02:56:27Z',
        finished_at: '2026-11-08T02:56:56Z',
      }),
    ]);
    render(<JobDetail {...props} />);

    const historical = screen.getByRole('region', { name: 'Run 1' });
    expect(
      await within(historical).findByRole('button', { name: 'Open example.com.png' }),
    ).toBeInTheDocument();
    expect(getAgentJobImage).toHaveBeenCalledWith(
      'history-turn',
      '.cloud-agent-artifacts/example.com.png',
      expect.any(AbortSignal),
    );
    expect(listAgentJobArtifactImages).toHaveBeenCalledTimes(1);
    expect(screen.getAllByRole('button', { name: 'Open example.com.png' })).toHaveLength(1);
  });

  it('assigns each turn only its directly recorded PR, including historical turns', () => {
    const props = fixture([
      rawJob('history-turn', 1, {
        published_pr_url: 'https://github.com/owner/repository/pull/1',
      }),
      rawJob('current-turn', 2, {
        published_pr_url: 'https://github.com/owner/repository/pull/2',
      }),
    ]);
    render(<JobDetail {...props} />);
    for (const number of [1, 2]) {
      const turn = screen.getByRole('region', { name: `Run ${number}` });
      const result = within(turn).getByRole('region', { name: 'Recorded run results' });
      expect(within(result).getByRole('link', { name: 'Open pull request' })).toHaveAttribute(
        'href',
        `https://github.com/owner/repository/pull/${number}`,
      );
    }
  });

  it('does not inherit a later turn PR into the current or historical recorded result', () => {
    const props = fixture([
      rawJob('history-turn', 1),
      rawJob('current-turn', 2),
      rawJob('later-turn', 3, {
        published_pr_url: 'https://github.com/owner/repository/pull/3',
      }),
    ]);
    // The existing generic workspace action intentionally follows the shared
    // conversation's PR. Recorded result cards still belong to their own turn.
    expect(props.job.prUrl).toBe('https://github.com/owner/repository/pull/3');
    render(<JobDetail {...props} />);
    for (const number of [1, 2]) {
      const turn = screen.getByRole('region', { name: `Run ${number}` });
      const result = within(turn).getByRole('region', { name: 'Recorded run results' });
      expect(
        within(result).queryByRole('link', { name: 'Open pull request' }),
      ).not.toBeInTheDocument();
    }
  });

  it('keeps live workspace changes out of cards when the stored turn diff is clipped', () => {
    const props = fixture(undefined, { output_truncated: true });
    render(<JobDetail {...props} />);
    expect(props.job.diffFiles).toContain('src/live-workspace.tsx');
    expect(screen.queryByRole('region', { name: 'Recorded run results' })).not.toBeInTheDocument();
  });

  it.each(['thread', 'account'] as const)(
    'clears an open recorded result when its owning %s changes',
    async (scope) => {
      const props = fixture();
      const { rerender } = render(<JobDetail {...props} />);
      fireEvent.click(
        screen.getByRole('button', { name: 'Open recorded diff for src/history.tsx' }),
      );
      expect(
        await screen.findByRole('region', { name: 'Recorded changes · Run 1' }),
      ).toBeInTheDocument();
      rerender(
        <JobDetail
          key={scope}
          {...props}
          job={scope === 'thread' ? { ...props.job, threadId: 'other-thread' } : props.job}
          userId={scope === 'account' ? 'other-owner' : props.userId}
          trajectory={NO_TRAJECTORY}
          threadJobs={[]}
        />,
      );
      await waitFor(() =>
        expect(
          screen.queryByRole('region', { name: 'Recorded changes · Run 1' }),
        ).not.toBeInTheDocument(),
      );
    },
  );
});
