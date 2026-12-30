// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ComponentProps, ReactElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentJobUsage } from '@/lib/api/agents';
import { jobRow, RUNNING_JOB } from '@/test/agentJobs';
import { attemptLog, call, text } from '@/test/trajectories';

import { RunDetails } from './RunDetails';
import { AgentReadProvider } from '../AgentReadProvider';
import type { AgentJob } from '../types';

const navigation = vi.hoisted(() => ({ push: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => navigation,
}));

const unanswered = () => new Promise(() => {});
vi.mock('@/lib/api/agents', () => ({
  createAgentJob: vi.fn(),
  // Read ahead of opening the new task.
  getAgentJob: () => unanswered(),
  getAgentJobThread: () => unanswered(),
  readTrajectoryPage: () => unanswered(),
  getAgentJobUsage: vi.fn(),
}));

beforeEach(() => {
  vi.mocked(getAgentJobUsage).mockReset().mockResolvedValue(null);
  vi.mocked(createAgentJob).mockReset();
  navigation.push.mockReset();
});

afterEach(cleanup);

const HISTORY_JOB = jobRow({
  id: 'ajob_0',
  thread_id: 'athr_1',
  parent_job_id: 'previous-job',
  turn_no: 2,
  state: 'succeeded',
  conversation_state: 'idle',
  repo: 'acme/widgets',
  task_prompt: '  Add checkout to the catalog page  ',
  runtime: 'codex',
  model: 'gpt-observed',
  model_connection_id: 'mc_1',
  base_ref: 'release',
  skills: [{ id: 7, name: 'review', description: '', revision: 2 }],
  reasoning_effort: 'high',
  base_sha: 'abcdef1',
  output_branch: 'agent/checkout',
  cancel_requested: false,
  current_attempt_id: 4,
  published_pr_url: null,
  detail: null,
  revision: 1,
  thread_revision: 1,
  created_at: null,
  updated_at: null,
  started_at: '2026-08-19T09:00:00.000Z',
  finished_at: '2026-08-19T09:02:00.000Z',
});

/** The turn's one attempt. */
const ATTEMPT = attemptLog([call('Bash', { command: 'make' }, 'made'), text('Made it.')], {
  attempt_id: 48213,
  job_id: 'ajob_0',
  turn_no: 2,
  continuity_mode: 'warm_native',
  context_status: 'restored',
  duration_ms: 120_000,
});

const CURRENT_JOB: AgentJob = {
  id: 'ajob_1',
  threadId: 'athr_1',
  title: 'Add checkout',
  state: 'done',
  conversationState: 'idle',
  repo: 'acme/widgets',
  baseSha: 'abcdef1',
  branch: 'agent/checkout',
  runtime: 'claude-code',
  model: 'qwen-test',
  attempts: [{ no: 1, status: 'finished' }],
  turnNo: 7,
  events: [],
  diffFiles: [],
};

function Panel(props: Partial<ComponentProps<typeof RunDetails>>) {
  return (
    <RunDetails
      jobId="ajob_0"
      turnNo={2}
      tab="overview"
      job={HISTORY_JOB}
      attempts={[]}
      onSelectTab={vi.fn()}
      onOpenGitDiff={vi.fn()}
      {...props}
    />
  );
}

function show(element: ReactElement) {
  return render(<AgentReadProvider>{element}</AgentReadProvider>);
}

describe('RunDetails', () => {
  it('describes the selected turn, not the turn the page is showing', () => {
    show(<Panel fallback={CURRENT_JOB} attempts={[ATTEMPT]} />);

    expect(screen.getByText('codex')).toBeInTheDocument();
    expect(screen.getByText('gpt-observed')).toBeInTheDocument();
    expect(screen.getByText('high')).toBeInTheDocument();
    expect(screen.queryByText('qwen-test')).toBeNull();
    expect(screen.getByText('Attempt 1')).toBeInTheDocument();
    expect(screen.getByText('warm_native')).toHaveAttribute(
      'title',
      expect.stringMatching(/^Continuity: how this attempt picked up the chat’s agent session\./),
    );
    expect(screen.getAllByText('2m')).toHaveLength(2);
  });

  it('opens Measurements from Overview', () => {
    const onSelectTab = vi.fn();
    show(<Panel onSelectTab={onSelectTab} />);

    const section = screen.getByRole('heading', { name: 'Measurements' }).closest('section')!;
    fireEvent.click(within(section).getByRole('button', { name: 'Open tab' }));
    expect(onSelectTab).toHaveBeenCalledWith('measurements');
  });

  it('uses a matching loaded turn for its status summary when the thread row is unavailable', () => {
    show(
      <Panel
        jobId="ajob_1"
        turnNo={7}
        job={null}
        fallback={{
          ...CURRENT_JOB,
          startedAt: '2026-08-19T09:00:00.000Z',
          finishedAt: '2026-08-19T09:02:00.000Z',
        }}
      />,
    );

    const summary = screen.getByRole('region', { name: 'Run 7 summary' });
    expect(within(summary).getByRole('heading', { name: 'Completed' })).toBeInTheDocument();
    expect(within(summary).getByText('2m')).toBeInTheDocument();
    expect(screen.getByText('qwen-test')).toBeInTheDocument();
  });

  it('never borrows status, failure, or metadata from another turn when a historical row is missing', () => {
    show(
      <Panel
        jobId="ajob_missing"
        job={null}
        fallback={{
          ...CURRENT_JOB,
          state: 'failed',
          stateNote: 'The latest turn failed.',
          startedAt: '2026-08-19T09:00:00.000Z',
          finishedAt: '2026-08-19T09:02:00.000Z',
          prUrl: 'https://github.test/current-pr',
        }}
      />,
    );

    expect(screen.getByRole('heading', { name: 'Status not recorded' })).toBeInTheDocument();
    expect(screen.queryByText('qwen-test')).not.toBeInTheDocument();
    expect(screen.queryByText('The latest turn failed.')).not.toBeInTheDocument();
    expect(screen.queryByText('2m')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Open draft pull request' })).not.toBeInTheDocument();
    expect(screen.queryByText(/follow-up/)).not.toBeInTheDocument();
  });

  it('links the turn’s draft pull request on GitHub', () => {
    const url = 'https://github.com/acme/widgets/pull/7';
    show(<Panel job={{ ...HISTORY_JOB, published_pr_url: url }} />);

    expect(screen.getByRole('link', { name: 'Open draft pull request' })).toHaveAttribute(
      'href',
      url,
    );
  });

  // The thread's row is read as the API sent it, and the loaded turn is
  // checked the same way: only a web address becomes a link.
  it('links no pull request at a javascript: address', () => {
    const url = 'javascript:alert(1)';
    const { unmount } = show(<Panel job={{ ...HISTORY_JOB, published_pr_url: url }} />);
    expect(screen.queryByRole('link', { name: 'Open draft pull request' })).not.toBeInTheDocument();
    unmount();

    show(<Panel jobId="ajob_1" turnNo={7} fallback={{ ...CURRENT_JOB, prUrl: url }} />);
    expect(screen.queryByRole('link', { name: 'Open draft pull request' })).not.toBeInTheDocument();
  });

  it('shows the selected turn’s owner-facing failure reason and retry guidance', () => {
    show(
      <Panel
        job={{
          ...HISTORY_JOB,
          state: 'failed',
          detail: 'shared Agent CLI turn exceeded its execution timeout',
        }}
        fallback={{ ...CURRENT_JOB, state: 'failed', stateNote: 'Unrelated current failure' }}
      />,
    );

    const summary = screen.getByRole('region', { name: 'Run 2 summary' });
    expect(within(summary).getByRole('heading', { name: 'Failed' })).toBeInTheDocument();
    expect(summary).toHaveTextContent('This response took too long and was stopped.');
    expect(screen.queryByText('Unrelated current failure')).not.toBeInTheDocument();
  });

  it('reports missing failure details without inventing a reason', () => {
    show(<Panel job={{ ...HISTORY_JOB, state: 'failed', detail: null }} />);

    expect(screen.getByText(/No failure details were recorded/)).toBeInTheDocument();
  });

  it.each([
    {
      detail: "source archive exceeds this host's 1.00 GiB retained import size limit",
      guidance: /Ask an admin to raise the repository import limit/,
    },
    {
      detail: 'Site misconfigured: no MCP relay is configured. Ask an administrator.',
      guidance: /An admin needs to finish setting up the site/,
    },
    {
      detail:
        'Codex is not signed in to ChatGPT in this chat. Open this chat’s Terminal tab, choose Sign in to ChatGPT, finish signing in there, and send your message again. (subscription_sign_in_required)',
      guidance: /Sign in from the failed message or from the task’s Terminal tab/,
    },
  ])('gives an actionable prerequisite instead of a retry for $detail', ({ detail, guidance }) => {
    show(<Panel job={{ ...HISTORY_JOB, state: 'failed', detail }} />);

    expect(screen.getByText(guidance)).toBeInTheDocument();
  });

  it('explains lost context without offering to continue the same chat', () => {
    show(<Panel job={{ ...HISTORY_JOB, state: 'failed', context_status: 'lost', detail: null }} />);

    expect(screen.getByText(/Continue in a new task/)).toBeInTheDocument();
  });

  it('offers to restart a failed run in a new session, then navigates to it', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ ...RUNNING_JOB, id: 'ajob_new' });
    show(<Panel job={{ ...HISTORY_JOB, state: 'failed', detail: 'Build step timed out.' }} />);

    const restart = screen.getByRole('button', { name: 'Restart in a new task' });
    expect(restart).toBeInTheDocument();
    fireEvent.click(restart);

    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(
        {
          repo: 'acme/widgets',
          task_prompt: 'Add checkout to the catalog page',
          // The server refuses a task without its connection, and runs one without its agent on
          // Claude Code.
          runtime: 'codex',
          model: 'gpt-observed',
          model_connection_id: 'mc_1',
          reasoning_effort: 'high',
          base_ref: 'release',
          skill_ids: [7],
        },
        { account: undefined },
      ),
    );
    expect(navigation.push).toHaveBeenCalledWith('/ajob_new');
  });

  it('keeps the restart button, and focus on it, while a restart is on its way and after it fails', async () => {
    let refuse!: (cause: Error) => void;
    vi.mocked(createAgentJob).mockReturnValue(
      new Promise((_, reject) => {
        refuse = reject;
      }),
    );
    show(<Panel job={{ ...HISTORY_JOB, state: 'failed', detail: 'Build step timed out.' }} />);

    const restart = screen.getByRole('button', { name: 'Restart in a new task' });
    restart.focus();
    fireEvent.click(restart);
    expect(restart).toBeInTheDocument();
    expect(restart).toHaveTextContent('Restarting…');
    expect(restart).toHaveAttribute('aria-disabled', 'true');
    expect(restart).toHaveFocus();
    fireEvent.click(restart);
    expect(createAgentJob).toHaveBeenCalledTimes(1);

    await act(async () => refuse(new Error('Repository not found')));
    expect(screen.getByText('Repository not found')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Restart in a new task' })).toBe(restart);
    expect(restart).not.toHaveAttribute('aria-disabled');
    expect(restart).toHaveFocus();
    expect(navigation.push).not.toHaveBeenCalled();
  });

  it('offers the workspace diff while saying it is the current workspace, and no restart for a run that is not failed', () => {
    const onOpenGitDiff = vi.fn();
    show(<Panel onOpenGitDiff={onOpenGitDiff} />);

    expect(screen.queryByRole('button', { name: 'Restart in a new task' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'About Workspace' }));
    expect(screen.getByRole('dialog', { name: 'About Workspace' })).toHaveTextContent(
      'The diff shows the task’s current workspace, not only this run’s changes.',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Open current Git diff' }));
    expect(onOpenGitDiff).toHaveBeenCalled();
  });

  it('says what is known of each attempt, and of a run that goes on what it has no end for', () => {
    const next = {
      ...ATTEMPT,
      attempt_id: 48214,
      attempt_no: 2,
      status: 'running' as const,
      continuity_mode: null,
      context_status: null,
      duration_ms: null,
    };
    show(<Panel attempts={[ATTEMPT, next]} />);
    const attempts = screen.getByRole('heading', { name: 'Attempts' }).closest('section')!;
    const rows = within(attempts).getAllByRole('listitem');
    expect(rows.map((item) => [...item.children].map((part) => part.textContent))).toEqual([
      ['Attempt 1', 'warm_native', 'restored', '2m'],
      ['Attempt 2', 'continuity not recorded', 'context not recorded', 'duration not recorded'],
    ]);
  });

  it('lists the run’s records in Raw under the number of their attempt', () => {
    show(<Panel tab="raw" attempts={[ATTEMPT]} />);
    expect(screen.getByText('2 entries for Run 2, grouped by attempt.')).toBeInTheDocument();
    expect(screen.getByText('Attempt 1 · 2 entries')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download' })).toBeInTheDocument();
  });
});
