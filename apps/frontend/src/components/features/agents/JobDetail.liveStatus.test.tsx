// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { terminalListing } from '@/test/terminals';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { getAgentJobUsage, type AgentJobEventApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { toDisplayJob } from './adapt/jobAdapter';
import { displayEvents } from './adapt/transcriptFold';
import { transcriptPresentationDefaultKey } from './conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';
import { ConversationStatusIcon } from './sidebar/ConversationStatusIcon';
import type { AgentJob } from './types';

// While the agent works, Chat says what it is doing at the end of the
// transcript, where its next output will appear, and not above the composer.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/ajob_1',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['qwen-test']),
      github_connected: true,
    }),
  ),
  getAgentJob: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobGit: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobGitMetadata: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentTrajectoryTimings: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentAttemptTelemetry: vi.fn().mockRejectedValue(new Error('offline')),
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
    latest_job_id: 'ajob_1',
    latest_turn_no: 1,
    latest_job_state: 'running',
  })),
}));

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue([]) }));

function event(id: number, event_type: string, payload: Record<string, unknown>) {
  return { id, attempt_id: 1, seq: id, event_type, payload, created_at: null } as AgentJobEventApi;
}

/** A first turn that has its sandbox and has started answering. */
const ANSWERING = [
  event(1, 'lifecycle', { phase: 'started' }),
  event(2, 'lifecycle', { phase: 'workspace_ready' }),
  event(3, 'lifecycle', { phase: 'init' }),
  event(4, 'message', { text: 'Let me look at the tests.' }),
];

/** Claude Code's notices while the provider refuses the next request. */
const RETRYING = [1, 2].map((attempt) =>
  event(4 + attempt, 'lifecycle', {
    phase: 'api_retry',
    attempt,
    max_retries: 15,
    retry_delay_ms: 2000,
    error_status: 529,
  }),
);

function running(log: AgentJobEventApi[]): AgentJob {
  return {
    id: 'ajob_1',
    threadId: 'ajob_1',
    turnNo: 1,
    title: 'Fix the flaky test',
    prompt: 'Fix the flaky test',
    state: 'running',
    conversationState: 'running',
    repo: 'owner/repository',
    baseRef: 'dev',
    baseSha: 'abcdef1',
    branch: 'agent/ajob_1',
    runtime: 'claude-code',
    model: 'qwen-test',
    modelConnectionId: TEST_CONNECTION,
    sandbox: 'container',
    attempts: [{ no: 1, status: 'live' }],
    currentAttemptNo: 1,
    events: displayEvents(log, RUNNING_JOB),
    // What the page reads from the same log: a model request is pending.
    liveNote: 'Waiting for LLM response',
    diffFiles: [],
    diffStat: { add: 0, del: 0 },
    gates: [],
  };
}

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("the agent's live status", () => {
  it('says Thinking… at the end of the transcript, after the last output', () => {
    render(<JobDetail job={running(ANSWERING)} />);

    const status = screen.getByRole('status', { name: 'Agent status' });
    expect(status).toHaveTextContent('Thinking…');
    const activity = screen.getByLabelText('Agent activity');
    expect(activity.lastElementChild).toContainElement(status);
    expect(
      within(activity).getByText('Let me look at the tests.').compareDocumentPosition(status) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.queryByText('Waiting for LLM response')).not.toBeInTheDocument();
  });

  it('leaves the waiting to the retry row while the request is retried', () => {
    const { rerender } = render(<JobDetail job={running([...ANSWERING, ...RETRYING])} />);

    expect(screen.queryByRole('status', { name: 'Agent status' })).not.toBeInTheDocument();
    expect(screen.getByText(/The model provider is busy\. Retrying \(2 of 15\)/)).toBeVisible();

    rerender(
      <JobDetail
        job={running([...ANSWERING, ...RETRYING, event(7, 'thinking', { text: 'Reading.' })])}
      />,
    );
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent('Thinking…');
    expect(screen.getByText('The model provider was busy. Retried 2 times.')).toBeVisible();
  });

  it('is said once in each view without a transcript: the list’s end, or above the composer', async () => {
    render(<JobDetail job={running(ANSWERING)} />);
    const composer = () => screen.getByLabelText('Add a follow-up').closest('[data-composer-dock]');

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    const inList = await screen.findByRole('status', { name: 'Agent status' });
    expect(composer()).not.toContainElement(inList);
    expect(inList.closest('[data-live-row="own"]')).not.toBeNull();
    expect(screen.queryByLabelText('Agent activity')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'context' }));
    await waitFor(() =>
      expect(composer()).toContainElement(screen.getByRole('status', { name: 'Agent status' })),
    );
  });
});

describe('the end of a run', () => {
  // The agent's closing record arrives while the platform still saves the
  // workspace; only the turn's row says the run has ended.
  const ENDED = [
    ...ANSWERING,
    event(5, 'message', { text: 'The workspace has two files.' }),
    event(6, 'lifecycle', { phase: 'result' }),
  ];
  const row = {
    ...RUNNING_JOB,
    thread_id: 'ajob_1',
    repo: 'owner/repository',
    task_prompt: 'List the files in the workspace',
    model: 'qwen-test',
    model_connection_id: TEST_CONNECTION,
  };
  const page = (state: 'running' | 'succeeded') => (
    <>
      <ConversationStatusIcon
        job={{ ...toDisplayJob(row), conversationState: 'running', state: 'running' }}
      />
      <JobDetail
        job={toDisplayJob(
          { ...row, state, conversation_state: state === 'running' ? 'running' : 'idle' },
          { events: ENDED },
        )}
        userId="reader"
      />
    </>
  );

  it('says the run is finishing everywhere until its row says it ended, then done everywhere', () => {
    // Standard keeps a finished run's rows in view; Compact, the level of an
    // account with no choice, folds them once the run ends.
    localStorage.setItem(transcriptPresentationDefaultKey('reader'), 'standard');
    const { rerender } = render(page('running'));
    const pill = () => screen.getByRole('group', { name: 'Run status' });
    expect(pill()).toHaveTextContent(/^Finishing/);
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent('Finishing…');
    expect(screen.queryByText('Agent finished')).not.toBeInTheDocument();
    expect(screen.queryByText('In progress')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Stop/ })).toBeInTheDocument();
    // The open conversation's sidebar row reads the page's turn.
    const sidebarIcon = screen.getByRole('img', { name: 'Running' });

    rerender(page('succeeded'));
    expect(pill()).toHaveTextContent(/^Done/);
    expect(screen.getByText('Agent finished')).toBeInTheDocument();
    expect(screen.queryByRole('status', { name: 'Agent status' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Stop/ })).not.toBeInTheDocument();
    // Its list still says the run is going; the page has read its end.
    expect(sidebarIcon).toHaveAccessibleName('Done');
  });

  // Moved from `JobDetail.test.tsx`, which is at its line limit.
  it('keeps startup detail out of completed follow-ups and preserves their output', () => {
    localStorage.setItem(transcriptPresentationDefaultKey('reader'), 'standard');
    render(
      <JobDetail
        userId="reader"
        job={{
          ...running(ANSWERING),
          turnNo: 3,
          historyTurns: [
            {
              jobId: 'ajob_2',
              turnNo: 2,
              state: 'done',
              forkable: true,
              messages: [],
              events: [
                { kind: 'lifecycle', text: 'workspace_preparing', attemptNo: 1 },
                { kind: 'lifecycle', text: 'workspace_reused', attemptNo: 1 },
                { kind: 'message', text: 'Follow-up answer', attemptNo: 1 },
                { kind: 'lifecycle', text: 'result', attemptNo: 1 },
              ],
            },
          ],
        }}
      />,
    );
    const history = within(screen.getByLabelText('Run 2 agent activity'));
    expect(history.queryByText(/workspace/i)).not.toBeInTheDocument();
    expect(history.getByText('Follow-up answer')).toBeInTheDocument();
    expect(history.getByText('Agent finished')).toBeInTheDocument();
  });

  // Moved from `JobDetail.test.tsx`, where the header's pill was not yet the
  // one place that says a run is done.
  it('keeps a successful reply free of completion metadata, which only the pill gives', () => {
    const stateNote = 'agent completed (shared workspace; publication snapshot pending)';
    const job = {
      ...running(ANSWERING),
      liveNote: undefined,
      stateNote,
      sandbox: 'io.containerd.kata.v2',
    };
    render(<JobDetail job={{ ...job, state: 'needs_review', conversationState: 'idle' }} />);
    expect(screen.queryByText(stateNote)).not.toBeInTheDocument();
    const transcript = screen.getByRole('region', { name: 'Task progress' });
    expect(
      within(transcript).queryByText(/^(Done|Completed|Outcome|Needs review)$/),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent(/^Done/);
    expect(screen.queryByRole('dialog', { name: 'Run details' })).not.toBeInTheDocument();
    expect(screen.queryByText('Sandbox')).not.toBeInTheDocument();
  });
});

describe('a running turn’s usage line', () => {
  it('sits below the turn while it runs, and under its newest reply once it settles', async () => {
    // A provided model's note is what Chat shows of the usage; the tokens are
    // in the Context tab.
    vi.mocked(getAgentJobUsage)
      .mockClear()
      .mockResolvedValue({
        runtime: {
          source: 'runtime',
          input_tokens: 1200,
          output_tokens: 80,
          cache_read_tokens: null,
        },
        source: 'provided',
      });
    const { rerender } = render(<JobDetail job={running(ANSWERING)} />);
    const usage = await screen.findByRole('region', { name: 'Usage' });
    expect(usage).toHaveTextContent(/a model this deployment provides/);
    expect(screen.queryByText(/output tokens/)).not.toBeInTheDocument();
    // While the turn runs its usage arrives and changes, so it sits below the
    // turn's footer, not under a reply above the rows still being added.
    const reply = (text: string) => screen.getByText(text).closest<HTMLElement>('.group')!;
    const inReply = (text: string) => within(reply(text)).queryByRole('region', { name: 'Usage' });
    expect(inReply('Let me look at the tests.')).toBeNull();
    const footer = document.querySelector('[data-block-key="ajob_1:footer"]')!;
    expect(footer.compareDocumentPosition(usage) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const answered = [...ANSWERING, event(5, 'message', { text: 'The fix is ready.' })];
    rerender(<JobDetail job={running(answered)} />);
    expect(inReply('The fix is ready.')).toBeNull();
    expect(screen.getAllByRole('region', { name: 'Usage' })).toHaveLength(1);
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);

    const settled = { ...running(answered), liveNote: undefined };
    rerender(<JobDetail job={{ ...settled, state: 'done', conversationState: 'idle' }} />);
    await waitFor(() => expect(inReply('The fix is ready.')).toBeInTheDocument());
    expect(inReply('Let me look at the tests.')).toBeNull();
    expect(screen.getAllByRole('region', { name: 'Usage' })).toHaveLength(1);
    expect(screen.queryByText(/output tokens/)).not.toBeInTheDocument();
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
  });
});
