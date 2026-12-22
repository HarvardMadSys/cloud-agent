// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { terminalListing } from '@/test/terminals';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getAgentAttemptTelemetry,
  getAgentJobGit,
  type AgentJobApi,
  type AgentThreadApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { toDisplayJob } from './adapt/jobAdapter';
import { JobDetail } from './JobDetail';

// Every turn ends with one footer row, whatever its state and whether it is
// stored or the newest: what it is doing while it runs, then its actions in
// one order, and View execution at the right. An earlier turn keeps its
// workspace actions once a newer turn starts, and says they read the
// workspace as it is now. The run's measurements are not drawn in Chat: View
// execution opens them in Run details. `conversation/TurnFooter.test.tsx`
// covers the measurements themselves.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/newest-turn',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['codex'],
      ...offering(['test-model']),
      github_connected: true,
      github_install_url: null,
    }),
  ),
  getAgentJobGit: vi.fn(),
  listAgentJobArtifactImages: vi.fn().mockResolvedValue({ images: [], truncated: false }),
  getAgentJobGitMetadata: vi.fn().mockResolvedValue({
    available: false,
    branch: '',
    changes: [],
    change_count: 0,
  }),
  getAgentTrajectoryTimings: vi.fn().mockRejectedValue(new Error('Timing unavailable')),
  getAgentJob: vi.fn().mockRejectedValue(new Error('Timing unavailable')),
  getAgentAttemptTelemetry: vi.fn(),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
  listAgentTerminals: vi.fn().mockResolvedValue(terminalListing()),
  getAgentJobFiles: vi.fn().mockResolvedValue({ path: '', kind: 'directory', entries: [] }),
}));

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn().mockResolvedValue({ questions: [] }),
  answerThreadQuestion: vi.fn(),
}));

vi.mock('@/lib/api/mcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/mcp')>()),
  listMcpInvocations: vi.fn().mockResolvedValue({ invocations: [] }),
  getMcpThreadBindings: vi.fn().mockResolvedValue({ bindings: [] }),
  listMcpConnections: vi.fn().mockResolvedValue({ connections: [] }),
}));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn().mockImplementation(async (threadId: string) => ({
    thread_id: threadId,
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: null,
    latest_turn_no: null,
    latest_job_state: null,
  })),
}));

const LIVE_PATCH = [
  'diff --git a/src/app.ts b/src/app.ts',
  'index 111..222 100644',
  '--- a/src/app.ts',
  '+++ b/src/app.ts',
  '@@ -1 +1 @@',
  '-before',
  '+after',
  '',
].join('\n');

const WORKSPACE_NOW = 'Shows the workspace as it is now; later runs may have changed it.';

function rawJob(id: string, turn: number, overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return {
    id,
    thread_id: 'footer-thread',
    parent_job_id: turn === 1 ? null : 'earlier-turn',
    turn_no: turn,
    revision: 1,
    thread_revision: 1,
    repo: 'owner/repository',
    task_prompt: `Question for turn ${turn}`,
    title: 'Turn footers',
    runtime: 'codex',
    model: 'test-model',
    model_connection_id: TEST_CONNECTION,
    base_ref: 'dev',
    base_sha: 'abcdef123',
    output_branch: 'agent/footer-thread',
    state: 'succeeded',
    conversation_state: 'idle',
    cancel_requested: false,
    current_attempt_id: turn * 100,
    attempt_telemetry: [],
    published_pr_url: null,
    detail: null,
    metadata: null,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

/** One of the newest turn's calls, as its log records it. */
function toolCall(job: AgentJobApi, seq: number): AgentThreadEventApi {
  return {
    id: job.turn_no! * 100 + seq,
    job_id: job.id,
    turn_no: job.turn_no!,
    attempt_id: job.current_attempt_id!,
    seq,
    event_type: 'tool_use',
    payload: { id: `call-${seq}`, name: 'Bash', input: { command: `npm test -- ${seq}` } },
    created_at: null,
  };
}

/**
 * A conversation of two turns whose workspace has a change, as the page
 * receives it: opened at its newest turn, or at the earlier one's own URL.
 */
function conversation(
  newest: Partial<AgentJobApi> = {},
  {
    calls = 0,
    earlier = {},
    openAt = 'newest',
  }: { calls?: number; earlier?: Partial<AgentJobApi>; openAt?: 'earlier' | 'newest' } = {},
) {
  const jobs = [rawJob('earlier-turn', 1, earlier), rawJob('newest-turn', 2, newest)];
  const current = openAt === 'earlier' ? jobs[0] : jobs[1];
  const events = Array.from({ length: calls }, (_, index) => toolCall(current, index + 1));
  const thread: AgentThreadApi = {
    thread_id: 'footer-thread',
    jobs,
    messages: jobs.flatMap((job) => {
      const question = {
        id: job.turn_no! * 10,
        role: 'user' as const,
        content: job.task_prompt,
        job_id: job.id,
        created_at: null,
      };
      // A turn still running has not answered yet.
      if (job.state !== 'succeeded') return [question];
      const answer = { ...question, id: question.id + 1, role: 'assistant' as const };
      return [question, { ...answer, content: `Answer for ${job.id}` }];
    }),
  };
  return {
    job: toDisplayJob(current, { patch: LIVE_PATCH, events, thread, threadEvents: events }),
    events,
    threadJobs: jobs,
    userId: 'footer-owner',
  };
}

/** The row a turn ends with. */
function footerOf(jobId: string): HTMLElement {
  const footer = document.querySelector<HTMLElement>(`[data-block-key="${jobId}:footer"]`);
  if (!footer) throw new Error(`No footer for ${jobId}`);
  return footer;
}

/** Run details, as a turn's View execution opens it. */
async function openRunDetails(jobId: string): Promise<HTMLElement> {
  fireEvent.click(within(footerOf(jobId)).getByRole('button', { name: 'View execution' }));
  const panel = screen.getByRole('region', { name: 'Run details' });
  await within(panel).findByRole('button', { name: 'Close details' });
  return panel;
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.mocked(getAgentJobGit)
    .mockReset()
    .mockResolvedValue({
      available: true,
      branch: 'agent/footer-thread',
      changes: [{ code: 'M', path: 'src/app.ts' }],
      patch: LIVE_PATCH,
      commits: [],
    });
  vi.mocked(getAgentAttemptTelemetry)
    .mockReset()
    .mockImplementation(async (_jobId, attemptId) => ({
      attempt_id: attemptId,
      attempt_no: 1,
      continuity_mode: null,
      context_status: null,
      duration_ms: null,
      resources: null,
    }));
});

afterEach(cleanup);

describe('the footer every turn ends with', () => {
  it('lays out an earlier turn and the newest one alike, View execution last in both', () => {
    render(<JobDetail {...conversation()} />);
    const earlier = footerOf('earlier-turn');
    const newest = footerOf('newest-turn');
    for (const [footer, turn] of [
      [earlier, 'Run 1'],
      [newest, 'Run 2'],
    ] as const) {
      // Each turn's own footer, closing its own section.
      expect(screen.getByRole('region', { name: turn })).toContainElement(footer);
      const buttons = within(footer).getAllByRole('button');
      expect(buttons[0]).toHaveAccessibleName('View changes');
      expect(buttons.at(-1)).toHaveAccessibleName('View execution');
      // One row on the left holds the turn's actions, View execution last.
      const row = buttons.at(-1)!.parentElement!;
      expect(row.parentElement).toBe(footer);
      expect(row).toContainElement(buttons[0]);
      expect(row.lastElementChild).toBe(buttons.at(-1));
    }
    const [earlierRun, newestRun] = [earlier, newest].map((footer) =>
      within(footer).getByRole('button', { name: 'View execution' }),
    );
    expect(earlierRun.className).toBe(newestRun.className);
    // Only the earlier turn's Git view has moved on since it ended.
    expect(earlier).toHaveTextContent(WORKSPACE_NOW);
    expect(newest).not.toHaveTextContent(WORKSPACE_NOW);
  });

  it('keeps an earlier turn’s View changes while the next turn runs, and says what it opens', async () => {
    render(
      <JobDetail
        {...conversation({ state: 'running', conversation_state: 'running' }, { calls: 1 })}
      />,
    );
    const earlier = footerOf('earlier-turn');
    const viewChanges = within(earlier).getByRole('button', { name: 'View changes' });
    expect(viewChanges).toHaveAccessibleDescription(WORKSPACE_NOW);
    // The running turn offers no actions of its own yet.
    expect(
      within(footerOf('newest-turn')).queryByRole('button', { name: 'View changes' }),
    ).not.toBeInTheDocument();

    fireEvent.click(viewChanges);
    expect(screen.getByRole('region', { name: 'Task workspace' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /^Git/ })).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(getAgentJobGit).toHaveBeenCalled());
  });

  it('keeps an earlier turn’s workspace download, from that turn', () => {
    const workspace = { repo: TEMPORARY_WORKSPACE, sandbox_id: 'asbx_1' };
    render(<JobDetail {...conversation(workspace, { earlier: workspace })} />);
    const download = within(footerOf('earlier-turn')).getByRole('button', {
      name: 'Download workspace',
    });
    expect(download).toBeInTheDocument();
    expect(
      within(footerOf('newest-turn')).getByRole('button', { name: 'Download workspace' }),
    ).toBeInTheDocument();
  });

  it('leaves a running turn’s state to the transcript’s status line, and its call count to Run details', async () => {
    render(
      <JobDetail
        {...conversation({ state: 'running', conversation_state: 'running' }, { calls: 3 })}
      />,
    );
    const footer = footerOf('newest-turn');
    // One line says what the agent is doing: the transcript's, which names the
    // newest call still running. The footer does not say it a second time.
    expect(await screen.findByRole('status', { name: 'Agent status' })).toHaveTextContent(
      'Running npm test -- 3',
    );
    expect(within(footer).queryByText('In progress')).not.toBeInTheDocument();
    // Chat draws no measurements for the run, in the footer or anywhere else.
    expect(within(footer).getAllByRole('button').at(-1)).toHaveAccessibleName('View execution');
    expect(screen.queryByRole('button', { name: '3 tool calls' })).not.toBeInTheDocument();
    expect(screen.queryByText('This run')).not.toBeInTheDocument();

    // View execution opens them in Run details, with the table they open.
    const panel = await openRunDetails('newest-turn');
    const count = await within(panel).findByRole('button', { name: '3 tool calls' });
    expect(within(panel).getByText('This run')).toBeInTheDocument();
    expect(count).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(count);
    expect(within(panel).getByRole('region', { name: 'Tool call measurements' })).toBeVisible();
  });

  it('leaves a running turn’s state before its first output to the status line and the pill, and a queued one’s too', async () => {
    const { rerender } = render(
      <JobDetail {...conversation({ state: 'running', conversation_state: 'running' })} />,
    );
    // Nothing recorded yet: the sandbox is being set up, which the transcript's
    // status line and the header's pill both say; the footer does not.
    expect(await screen.findByRole('status', { name: 'Agent status' })).toHaveTextContent(
      'Setting up sandbox…',
    );
    expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent('Setting up');
    expect(within(footerOf('newest-turn')).queryByText('In progress')).not.toBeInTheDocument();

    // A queued turn says it is waiting to start, and its footer does not
    // contradict that.
    rerender(
      <JobDetail
        {...conversation({
          state: 'queued',
          conversation_state: 'queued',
          current_attempt_id: null,
        })}
      />,
    );
    expect(screen.getByText('Waiting to start')).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent('Queued');
    expect(screen.queryByRole('status', { name: 'Agent status' })).not.toBeInTheDocument();
  });

  it('draws a settled turn’s measurements in Run details, not under its reply', async () => {
    render(<JobDetail {...conversation({}, { calls: 3 })} />);
    const turn = screen.getByRole('region', { name: 'Run 2' });
    expect(within(turn).getByText('Answer for newest-turn')).toBeInTheDocument();
    expect(screen.queryByText('This run')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '3 tool calls' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Tool call measurements' })).toBeNull();

    const panel = await openRunDetails('newest-turn');
    expect(await within(panel).findByText('This run')).toBeInTheDocument();
    // Still absent from the transcript once the panel has them.
    expect(within(turn).queryByText('This run')).not.toBeInTheDocument();
    const count = within(panel).getByRole('button', { name: '3 tool calls' });
    count.focus();
    fireEvent.click(count);
    const table = within(panel).getByRole('region', { name: 'Tool call measurements' });
    expect(within(table).getAllByRole('row')).toHaveLength(4);
    const hide = within(panel).getByRole('button', { name: 'Hide' });
    expect(hide).toHaveFocus();
    fireEvent.click(hide);
    expect(within(panel).queryByRole('region', { name: 'Tool call measurements' })).toBeNull();
    expect(within(panel).getByRole('button', { name: '3 tool calls' })).toBeInTheDocument();
  });

  it('says an earlier turn opened at its own URL shows the workspace as it is now', () => {
    render(<JobDetail {...conversation({}, { openAt: 'earlier' })} />);
    expect(document.querySelector('[data-block-key="newest-turn:footer"]')).toBeNull();
    const footer = footerOf('earlier-turn');
    expect(
      within(footer).getByRole('button', { name: 'View changes' }),
    ).toHaveAccessibleDescription(WORKSPACE_NOW);
    expect(within(footer).getAllByRole('button').at(-1)).toHaveAccessibleName('View execution');
  });

  it('keeps a stopped turn’s actions in its footer, under the card that says why', () => {
    render(
      <JobDetail
        {...conversation({
          state: 'cancelled',
          conversation_state: 'idle',
          repo: TEMPORARY_WORKSPACE,
          sandbox_id: 'asbx_1',
        })}
      />,
    );
    const turn = screen.getByRole('region', { name: 'Run 2' });
    const card = within(turn).getByText('Run stopped');
    const footer = footerOf('newest-turn');
    expect(within(footer).getByRole('button', { name: 'View changes' })).toBeInTheDocument();
    expect(within(footer).getByRole('button', { name: 'Download workspace' })).toBeInTheDocument();
    expect(within(footer).getAllByRole('button').at(-1)).toHaveAccessibleName('View execution');
    expect(card.compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(footer).not.toHaveTextContent(WORKSPACE_NOW);
  });
});
