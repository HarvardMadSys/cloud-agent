// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  createAgentJob,
  getAgentAttemptTelemetry,
  getAgentJobUsage,
  type AgentJobApi,
  type AgentJobUsageApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { RUNNING_JOB } from '@/test/agentJobs';
import { LanguageMenu } from '@/test/locale';

import { RunDetails } from './RunDetails';
import { AgentReadProvider } from '../AgentReadProvider';
import { PUSH_BATCH_MS, receiveHint, resetAgentPush } from '../agentPush';
import type { AgentJob } from '../types';

const navigation = vi.hoisted(() => ({ push: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => navigation,
}));

vi.mock('@/lib/api/agents', () => ({
  createAgentJob: vi.fn(),
  getAgentAttemptTelemetry: vi.fn(),
  getAgentJobUsage: vi.fn(),
}));

beforeEach(() => {
  vi.mocked(getAgentJobUsage).mockReset();
  vi.mocked(getAgentAttemptTelemetry)
    .mockReset()
    .mockReturnValue(new Promise(() => {}));
  vi.mocked(createAgentJob).mockReset();
  navigation.push.mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function event(over: Partial<AgentThreadEventApi> & { id: number }): AgentThreadEventApi {
  return {
    attempt_id: 1,
    seq: over.id,
    event_type: 'message',
    payload: {},
    created_at: '2026-08-19T10:00:00.000Z',
    job_id: 'ajob_0',
    turn_no: 2,
    ...over,
  };
}

const HISTORY_JOB: AgentJobApi = {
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
  reasoning_effort: 'high',
  base_sha: 'abcdef1',
  output_branch: 'agent/checkout',
  cancel_requested: false,
  current_attempt_id: 4,
  published_pr_url: null,
  detail: null,
  revision: 1,
  thread_revision: 1,
  metadata: null,
  created_at: null,
  updated_at: null,
  started_at: '2026-08-19T09:00:00.000Z',
  finished_at: '2026-08-19T09:02:00.000Z',
  attempt_telemetry: [
    {
      attempt_id: 4,
      attempt_no: 1,
      continuity_mode: 'warm_native',
      context_status: 'restored',
      duration_ms: 120000,
    },
  ],
};

/** The turn the page has loaded: a later, finished turn of the same task. */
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
  sandbox: 'container',
  attempts: [{ no: 1, status: 'finished' }],
  turnNo: 7,
  events: [],
  diffFiles: [],
  gates: [],
};

function usage(): AgentJobUsageApi {
  return {
    runtime: { source: 'runtime', input_tokens: 1000, output_tokens: 200, cache_read_tokens: null },
  };
}

/** Usage whose runtime-reported input names the snapshot, for assertions. */
function usageWithTokens(tokensIn: number): AgentJobUsageApi {
  const snapshot = usage();
  snapshot.runtime = { ...snapshot.runtime, input_tokens: tokensIn };
  return snapshot;
}

/** Every panel mounts inside the shell's per-owner read scope, as the app does. */
function renderPanel(element: ReactElement) {
  return render(<AgentReadProvider>{element}</AgentReadProvider>);
}

describe('RunDetails', () => {
  it('describes the selected turn, not the turn the page is showing', () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(usage());
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={HISTORY_JOB}
        fallback={CURRENT_JOB}
        events={[event({ id: 1 }), event({ id: 2, job_id: 'ajob_1', turn_no: 7 })]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    expect(screen.getByText('codex')).toBeInTheDocument();
    expect(screen.getByText('gpt-observed')).toBeInTheDocument();
    expect(screen.getByText('high')).toBeInTheDocument();
    expect(screen.queryByText('qwen-test')).toBeNull();
    expect(screen.getByText('Attempt 1')).toBeInTheDocument();
    // The attempt's continuity explains itself on hover.
    expect(screen.getByText('warm_native')).toHaveAttribute(
      'title',
      expect.stringMatching(/^Continuity: how this attempt picked up the chat’s agent session\./),
    );
    // Elapsed for the turn and the recorded attempt duration are separate
    // readings of the same two minutes, and both stay visible.
    expect(screen.getAllByText('2m')).toHaveLength(2);
  });

  it('uses a matching loaded turn for its status summary when the thread row is unavailable', () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    renderPanel(
      <RunDetails
        jobId="ajob_1"
        turnNo={7}
        tab="overview"
        fallback={{
          ...CURRENT_JOB,
          startedAt: '2026-08-19T09:00:00.000Z',
          finishedAt: '2026-08-19T09:02:00.000Z',
        }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    const summary = screen.getByRole('region', { name: 'Run 7 summary' });
    expect(within(summary).getByRole('heading', { name: 'Completed' })).toBeInTheDocument();
    expect(within(summary).getByText('2m')).toBeInTheDocument();
    expect(screen.getByText('qwen-test')).toBeInTheDocument();
  });

  it('draws the loaded turn’s measurements under its overview, from its last attempt, and the table they open', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    vi.mocked(getAgentAttemptTelemetry).mockImplementation(async (_jobId, attemptId) => ({
      attempt_id: attemptId,
      attempt_no: 2,
      continuity_mode: null,
      context_status: null,
      duration_ms: 30_000,
      resources: null,
    }));
    const call = (id: string, attemptNo: number): AgentJob['events'][number] => ({
      kind: 'tool_use',
      tool: 'Bash',
      detail: `npm test -- ${id}`,
      id,
      attemptNo,
    });
    const loaded: AgentJob = {
      ...CURRENT_JOB,
      attempts: [
        { id: 10, no: 1, status: 'superseded' },
        { id: 11, no: 2, status: 'finished' },
      ],
      events: [call('first', 1), call('second', 2), call('third', 2)],
    };
    const { rerender } = renderPanel(
      <RunDetails
        jobId="ajob_1"
        turnNo={7}
        tab="overview"
        fallback={loaded}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    // The last attempt's own figures: its time, and its two calls of three.
    const line = (await screen.findByText('This run')).parentElement!;
    await waitFor(() => expect(line).toHaveTextContent('This run30s·2 tool calls'));
    expect(getAgentAttemptTelemetry).toHaveBeenCalledWith('ajob_1', 11, expect.any(AbortSignal));
    expect(getAgentAttemptTelemetry).toHaveBeenCalledTimes(1);
    // After the summary the panel opens on, in the same tab.
    const summary = screen.getByRole('region', { name: 'Run 7 summary' });
    expect(summary.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole('tabpanel')).toContainElement(line);

    const count = within(line).getByRole('button', { name: '2 tool calls' });
    expect(count).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(count);
    const table = screen.getByRole('region', { name: 'Tool call measurements' });
    expect(within(table).getAllByRole('row')).toHaveLength(3);
    expect(within(line).getByRole('button', { name: 'Hide' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );

    // The other tabs do not repeat them.
    rerender(
      <AgentReadProvider>
        <RunDetails
          jobId="ajob_1"
          turnNo={7}
          tab="usage"
          fallback={loaded}
          events={[]}
          onOpenGitDiff={vi.fn()}
        />
      </AgentReadProvider>,
    );
    expect(screen.queryByText('This run')).not.toBeInTheDocument();
  });

  it('draws no measurements for a turn the page has not loaded', () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={HISTORY_JOB}
        fallback={{ ...CURRENT_JOB, attempts: [{ id: 11, no: 1, status: 'finished' }] }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    expect(screen.getByRole('region', { name: 'Run 2 summary' })).toBeInTheDocument();
    expect(screen.queryByText('This run')).not.toBeInTheDocument();
    expect(getAgentAttemptTelemetry).not.toHaveBeenCalled();
  });

  it('never borrows status, failure, or metadata from another turn when a historical row is missing', () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    renderPanel(
      <RunDetails
        jobId="ajob_missing"
        turnNo={2}
        tab="overview"
        fallback={{
          ...CURRENT_JOB,
          state: 'failed',
          stateNote: 'The latest turn failed.',
          startedAt: '2026-08-19T09:00:00.000Z',
          finishedAt: '2026-08-19T09:02:00.000Z',
          prUrl: 'https://github.test/current-pr',
        }}
        events={[]}
        onOpenGitDiff={vi.fn()}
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
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    const url = 'https://github.com/acme/widgets/pull/7';
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={{ ...HISTORY_JOB, published_pr_url: url }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    expect(screen.getByRole('link', { name: 'Open draft pull request' })).toHaveAttribute(
      'href',
      url,
    );
  });

  // The thread's row is read as the API sent it, and the loaded turn is
  // checked the same way: only a web address becomes a link.
  it.each(['javascript:alert(1)'])('links no pull request at %j', (url) => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    const { unmount } = renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={{ ...HISTORY_JOB, published_pr_url: url }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );
    expect(screen.queryByRole('link', { name: 'Open draft pull request' })).not.toBeInTheDocument();
    unmount();

    renderPanel(
      <RunDetails
        jobId="ajob_1"
        turnNo={7}
        tab="overview"
        fallback={{ ...CURRENT_JOB, prUrl: url }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );
    expect(screen.queryByRole('link', { name: 'Open draft pull request' })).not.toBeInTheDocument();
  });

  it('shows the selected turn’s owner-facing failure reason and retry guidance', () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={{
          ...HISTORY_JOB,
          state: 'failed',
          detail: 'shared Agent CLI turn exceeded its execution timeout',
        }}
        fallback={{ ...CURRENT_JOB, state: 'failed', stateNote: 'Unrelated current failure' }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    const summary = screen.getByRole('region', { name: 'Run 2 summary' });
    expect(within(summary).getByRole('heading', { name: 'Failed' })).toBeInTheDocument();
    expect(summary).toHaveTextContent('This response took too long and was stopped.');
    expect(summary).toHaveTextContent(
      'Review these details before sending a follow-up to try again.',
    );
    expect(screen.queryByText('Unrelated current failure')).not.toBeInTheDocument();
  });

  it('reports missing failure details without inventing a reason', () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={{ ...HISTORY_JOB, state: 'failed', detail: null }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );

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
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={{ ...HISTORY_JOB, state: 'failed', detail }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    expect(screen.getByText(guidance)).toBeInTheDocument();
    expect(screen.queryByText(/sending a follow-up to try again/)).not.toBeInTheDocument();
  });

  it('explains lost context without offering to continue the same chat', () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={{ ...HISTORY_JOB, state: 'failed', context_status: 'lost', detail: null }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    expect(screen.getByText(/or continue in a new task/)).toBeInTheDocument();
    expect(screen.queryByText(/sending a follow-up to try again/)).not.toBeInTheDocument();
  });

  it('offers to restart a failed run in a new session, then navigates to it', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    vi.mocked(createAgentJob).mockResolvedValue({ ...RUNNING_JOB, id: 'ajob_new' });
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={{ ...HISTORY_JOB, state: 'failed', detail: 'Build step timed out.' }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    const restart = screen.getByRole('button', { name: 'Restart in a new task' });
    expect(restart).toBeInTheDocument();
    fireEvent.click(restart);

    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(
        {
          repo: 'acme/widgets',
          task_prompt: 'Add checkout to the catalog page',
          model: 'gpt-observed',
          reasoning_effort: 'high',
        },
        { account: undefined },
      ),
    );
    expect(navigation.push).toHaveBeenCalledWith('/ajob_new');
  });

  it('keeps the restart button, and focus on it, while a restart is on its way and after it fails', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    let refuse!: (cause: Error) => void;
    vi.mocked(createAgentJob).mockReturnValue(
      new Promise((_, reject) => {
        refuse = reject;
      }),
    );
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={{ ...HISTORY_JOB, state: 'failed', detail: 'Build step timed out.' }}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    const restart = screen.getByRole('button', { name: 'Restart in a new task' });
    restart.focus();
    fireEvent.click(restart);
    expect(restart).toBeInTheDocument();
    expect(restart).toHaveTextContent('Restarting…');
    expect(restart).toHaveAttribute('aria-disabled', 'true');
    expect(restart).toHaveFocus();
    // It says it is busy, and a second press starts nothing.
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
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
    const onOpenGitDiff = vi.fn();
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="overview"
        job={HISTORY_JOB}
        events={[]}
        onOpenGitDiff={onOpenGitDiff}
      />,
    );

    expect(screen.queryByRole('button', { name: 'Restart in a new task' })).not.toBeInTheDocument();
    expect(screen.getByText(/current shared workspace, not this run/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Open current Git diff' }));
    expect(onOpenGitDiff).toHaveBeenCalled();
  });

  it('says a turn on a provided model ran on the deployment’s key, not the owner’s provider', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue({
      ...usage(),
      external_provider: true,
      source: 'provided',
    });
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="usage"
        job={HISTORY_JOB}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );
    expect(await screen.findByText(/a model this deployment provides/)).toBeInTheDocument();
    expect(screen.getByText(/on the deployment’s own key/)).toBeInTheDocument();
    expect(screen.getByText('Cost')).toBeInTheDocument();
    expect(screen.queryByText(/\$/)).toBeNull();
  });

  it('shows what the agent reported, with no billing line for a turn on an owner connection, and stops polling', async () => {
    vi.useFakeTimers();
    vi.mocked(getAgentJobUsage).mockResolvedValue({ ...usage(), external_provider: true });
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="usage"
        job={HISTORY_JOB}
        events={[]}
        onOpenGitDiff={vi.fn()}
      />,
    );
    await act(async () => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText('1,000')).toBeInTheDocument();
    expect(screen.getByText('200')).toBeInTheDocument();
    expect(screen.queryByText('Cost')).toBeNull();
    expect(screen.queryByText('Ledger')).toBeNull();
    // An unreported counter is not recorded, never zero; no cost is shown.
    expect(screen.getAllByText('Not recorded').length).toBeGreaterThan(0);
    expect(screen.queryByText(/\$/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Refresh' })).toBeNull();
    // A pending Gateway ledger would be read again; this one never fills in.
    await act(async () => vi.advanceTimersByTimeAsync(60_000));
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });

  it('shows usage the change stream sent without reading it again', async () => {
    vi.useFakeTimers();
    vi.mocked(getAgentJobUsage).mockResolvedValue(usage());
    await act(async () => {
      renderPanel(
        <RunDetails
          jobId="ajob_pushed"
          turnNo={2}
          tab="usage"
          job={HISTORY_JOB}
          events={[]}
          onOpenGitDiff={vi.fn()}
        />,
      );
    });
    expect(screen.getByText('1,000')).toBeInTheDocument();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);

    const pushed = usage();
    pushed.runtime = { ...pushed.runtime, input_tokens: 4321 };
    act(() => receiveHint('usage', 'ajob_pushed', pushed));
    await act(async () => vi.advanceTimersByTimeAsync(PUSH_BATCH_MS));

    expect(screen.getByText('4,321')).toBeInTheDocument();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
    resetAgentPush();
  });

  it('keeps the newer of the usage it read and the usage it was pushed', async () => {
    vi.useFakeTimers();
    const read = usage();
    read.version = '0005';
    read.runtime = { ...read.runtime, input_tokens: 5555 };
    vi.mocked(getAgentJobUsage).mockResolvedValue(read);
    await act(async () => {
      renderPanel(
        <RunDetails
          jobId="ajob_versions"
          turnNo={2}
          tab="usage"
          job={HISTORY_JOB}
          events={[]}
          onOpenGitDiff={vi.fn()}
        />,
      );
    });
    expect(screen.getByText('5,555')).toBeInTheDocument();

    // Computed before that read, delivered after it.
    const older = usage();
    older.version = '0004';
    older.runtime = { ...older.runtime, input_tokens: 4444 };
    act(() => receiveHint('usage', 'ajob_versions', older));
    await act(async () => vi.advanceTimersByTimeAsync(PUSH_BATCH_MS));
    expect(screen.getByText('5,555')).toBeInTheDocument();
    expect(screen.queryByText('4,444')).toBeNull();
    resetAgentPush();
  });

  it('exports only this turn and groups it by attempt', () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(usage());
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="raw"
        job={HISTORY_JOB}
        events={[
          event({
            id: 1,
            attempt_id: 4,
            event_type: 'tool_use',
            payload: { id: 't', name: 'Bash' },
          }),
          event({ id: 2, attempt_id: 4 }),
          event({ id: 3, job_id: 'ajob_1', turn_no: 7 }),
        ]}
        onOpenGitDiff={vi.fn()}
      />,
    );

    expect(screen.getByText('2 stored events for Run 2, grouped by attempt.')).toBeInTheDocument();
    // Numbered in the turn, as Overview numbers it, not by the attempt's id (4).
    expect(screen.getByText('Attempt 1 · 2 events')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download' })).toBeInTheDocument();
  });

  /** The Raw tab of turn 2, `ajob_0`, with the page's own turn loaded beside it. */
  function renderRaw(job: AgentJobApi | undefined, loaded: AgentJob, attemptIds: number[]) {
    vi.mocked(getAgentJobUsage).mockResolvedValue(usage());
    renderPanel(
      <RunDetails
        jobId="ajob_0"
        turnNo={2}
        tab="raw"
        job={job}
        fallback={loaded}
        events={attemptIds.map((attemptId, index) =>
          event({ id: index + 1, attempt_id: attemptId }),
        )}
        onOpenGitDiff={vi.fn()}
      />,
    );
  }

  it('numbers the attempts of the turn the page has loaded while its row is not in hand', () => {
    renderRaw(
      undefined,
      { ...CURRENT_JOB, id: 'ajob_0', attempts: [{ id: 48213, no: 1, status: 'finished' }] },
      [48213],
    );

    expect(screen.getByText('Attempt 1 · 1 event')).toBeInTheDocument();
  });

  it('numbers an attempt that started after the turn’s row was read', () => {
    // The row lists attempt 4; the page has since seen attempt 9 start.
    const loaded: AgentJob = {
      ...CURRENT_JOB,
      id: 'ajob_0',
      attempts: [
        { id: 4, no: 1, status: 'superseded' },
        { id: 9, no: 2, status: 'live' },
      ],
    };
    renderRaw(HISTORY_JOB, loaded, [4, 9]);

    expect(screen.getByText('Attempt 1 · 1 event')).toBeInTheDocument();
    expect(screen.getByText('Attempt 2 · 1 event')).toBeInTheDocument();
  });

  it('never gives two attempts one number', () => {
    // The page saw no event of attempt 4, which the row numbers 1, so it numbers 9 as 1 too.
    renderRaw(
      HISTORY_JOB,
      { ...CURRENT_JOB, id: 'ajob_0', attempts: [{ id: 9, no: 1, status: 'live' }] },
      [4, 9],
    );

    expect(screen.getByText('Attempt 1 · 1 event')).toBeInTheDocument();
    expect(screen.getByText('Attempt ID 9 · 1 event')).toBeInTheDocument();
  });

  it('numbers no attempt from a loaded turn that is another one', () => {
    // A row from the thread's read, which lists no attempts.
    renderRaw(
      { ...HISTORY_JOB, attempt_telemetry: [] },
      { ...CURRENT_JOB, attempts: [{ id: 9, no: 1, status: 'live' }] },
      [9],
    );

    expect(screen.getByText('Attempt ID 9 · 1 event')).toBeInTheDocument();
  });

  it('reuses a settled snapshot when the same account reopens the panel', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(usage());
    const panel = (
      <RunDetails
        jobId="ledger-same-owner"
        turnNo={2}
        tab="usage"
        events={[]}
        onOpenGitDiff={vi.fn()}
      />
    );
    const view = render(<AgentReadProvider>{panel}</AgentReadProvider>);
    await waitFor(() => expect(screen.getByText('1,000')).toBeInTheDocument());
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);

    // The shell keeps the provider mounted across one panel closing; the same
    // account reopening the turn reads nothing new.
    view.rerender(<AgentReadProvider>{null}</AgentReadProvider>);
    view.rerender(<AgentReadProvider>{panel}</AgentReadProvider>);
    await waitFor(() => expect(screen.getByText('1,000')).toBeInTheDocument());
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
  });

  it('shows the next account its own usage, never the previous account snapshot', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue(usageWithTokens(1111));
    const first = render(
      <AgentReadProvider userId="alice">
        <RunDetails
          jobId="ajob_shared"
          turnNo={2}
          tab="usage"
          events={[]}
          onOpenGitDiff={vi.fn()}
        />
      </AgentReadProvider>,
    );
    await waitFor(() => expect(screen.getByText('1,111')).toBeInTheDocument());
    first.unmount();

    vi.mocked(getAgentJobUsage).mockClear();
    vi.mocked(getAgentJobUsage).mockResolvedValue(usageWithTokens(2222));
    render(
      <AgentReadProvider userId="bob">
        <RunDetails
          jobId="ajob_shared"
          turnNo={2}
          tab="usage"
          events={[]}
          onOpenGitDiff={vi.fn()}
        />
      </AgentReadProvider>,
    );

    // Bob's scope starts empty: the panel reads his usage and never shows the
    // snapshot it kept for Alice.
    await waitFor(() => expect(screen.getByText('2,222')).toBeInTheDocument());
    expect(screen.queryByText('1,111')).toBeNull();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
  });

  it('ignores a usage read that outlives its account', async () => {
    let answer!: (value: AgentJobUsageApi) => void;
    vi.mocked(getAgentJobUsage).mockImplementation(
      () =>
        new Promise<AgentJobUsageApi>((resolve) => {
          answer = resolve;
        }),
    );
    const first = render(
      <AgentReadProvider userId="alice">
        <RunDetails jobId="ajob_late" turnNo={2} tab="usage" events={[]} onOpenGitDiff={vi.fn()} />
      </AgentReadProvider>,
    );
    first.unmount();

    vi.mocked(getAgentJobUsage).mockResolvedValue(usageWithTokens(2222));
    render(
      <AgentReadProvider userId="bob">
        <RunDetails jobId="ajob_late" turnNo={2} tab="usage" events={[]} onOpenGitDiff={vi.fn()} />
      </AgentReadProvider>,
    );
    await waitFor(() => expect(screen.getByText('2,222')).toBeInTheDocument());

    // Alice's read lands after the switch; it belongs to a scope that is gone.
    answer(usageWithTokens(1111));
    await waitFor(() => expect(screen.getByText('2,222')).toBeInTheDocument());
    expect(screen.queryByText('1,111')).toBeNull();
  });

  it('drops a read that left under one account when the same panel joins another', async () => {
    let aliceRead!: (value: AgentJobUsageApi) => void;
    vi.mocked(getAgentJobUsage).mockImplementationOnce(
      () =>
        new Promise<AgentJobUsageApi>((resolve) => {
          aliceRead = resolve;
        }),
    );
    const view = render(
      <AgentReadProvider userId="alice">
        <RunDetails
          jobId="ajob_rejoin"
          turnNo={2}
          tab="usage"
          events={[]}
          onOpenGitDiff={vi.fn()}
        />
      </AgentReadProvider>,
    );

    // The shell swaps the signed-in account without unmounting the panel.
    vi.mocked(getAgentJobUsage).mockResolvedValue(usageWithTokens(2222));
    view.rerender(
      <AgentReadProvider userId="bob">
        <RunDetails
          jobId="ajob_rejoin"
          turnNo={2}
          tab="usage"
          events={[]}
          onOpenGitDiff={vi.fn()}
        />
      </AgentReadProvider>,
    );
    await waitFor(() => expect(screen.getByText('2,222')).toBeInTheDocument());
    expect(getAgentJobUsage).toHaveBeenCalledTimes(2);

    // Alice's answer then lands on the still-mounted panel; it belongs to a
    // scope the panel has left.
    aliceRead(usageWithTokens(1111));
    await waitFor(() => expect(screen.getByText('2,222')).toBeInTheDocument());
    expect(screen.queryByText('1,111')).toBeNull();
  });
});

describe('RunDetails across a change of language', () => {
  // Chinese loads on demand, and these tests read it synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  afterEach(() => localStorage.clear());

  /** The usage tab in English, with a language menu to change it while open. */
  function renderUsage() {
    return render(
      <LocaleProvider>
        <AgentReadProvider>
          <LanguageMenu />
          <RunDetails
            jobId="ajob_0"
            turnNo={2}
            tab="usage"
            job={HISTORY_JOB}
            events={[]}
            onOpenGitDiff={vi.fn()}
          />
        </AgentReadProvider>
      </LocaleProvider>,
    );
  }

  // Nothing is kept of a read that failed or is still on its way, so running
  // the read again for a change of language read the usage a second time.
  it('says a failed usage read again in the new language, without reading again', async () => {
    // Not an Error, so the panel words it.
    vi.mocked(getAgentJobUsage).mockRejectedValue('offline');
    renderUsage();
    expect(await screen.findByText('Could not load usage')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expect(screen.getByText('无法加载用量')).toBeInTheDocument();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
  });

  it('lets a usage read on its way land through a change of language', async () => {
    let answer!: (value: AgentJobUsageApi) => void;
    vi.mocked(getAgentJobUsage).mockReturnValue(
      new Promise<AgentJobUsageApi>((resolve) => {
        answer = resolve;
      }),
    );
    renderUsage();
    expect(screen.getByText('Loading usage…')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(screen.getByText('正在加载用量…')).toBeInTheDocument();
    await act(async () => answer(usage()));

    expect(screen.getByRole('heading', { name: '第 2 次运行用量' })).toBeInTheDocument();
    expect(screen.getByText('1,000')).toBeInTheDocument();
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
  });
});

describe('RunDetails in Chinese', () => {
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  beforeEach(() => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    vi.mocked(getAgentJobUsage).mockResolvedValue(usage());
  });

  afterEach(() => localStorage.clear());

  function renderTab(tab: 'overview' | 'raw', job: AgentJobApi, events: AgentThreadEventApi[]) {
    return render(
      <LocaleProvider>
        <AgentReadProvider>
          <RunDetails
            jobId="ajob_0"
            turnNo={2}
            tab={tab}
            job={job}
            events={events}
            onOpenGitDiff={vi.fn()}
          />
        </AgentReadProvider>
      </LocaleProvider>,
    );
  }

  it('calls an attempt the turn has no number for by its id, not an ordinal', () => {
    renderTab('raw', { ...HISTORY_JOB, attempt_telemetry: [] }, [
      event({ id: 1, attempt_id: 48213 }),
    ]);

    expect(screen.getByText('尝试 ID 48213 · 1 个事件')).toBeInTheDocument();
    expect(screen.queryByText(/第 48213 次/)).not.toBeInTheDocument();
  });
});
