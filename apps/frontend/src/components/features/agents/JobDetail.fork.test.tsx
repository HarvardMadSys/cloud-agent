// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { soleTurnConversationState } from '@/test/conversationState';
import { jobRow } from '@/test/agentJobs';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { forkAgentJob, getAgentJob, listAllAgentThreadEvents } from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { APIError } from '@/lib/utils/errors';
import { composerDraftStorageKey } from './composer/useComposerDraft';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

// Fork and Edit & rewind on the task page: the confirmation that says the
// fork shares this task's workspace, the progress on the control that asked,
// why a Fork control is unavailable, and what a fork shows of the task it came
// from.

const navigation = vi.hoisted(() => ({ push: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => navigation,
  usePathname: () => '/ajob_1',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  forkAgentJob: vi.fn(),
  getAgentJob: vi.fn(),
  listAllAgentThreadEvents: vi.fn(),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['qwen-test']),
      github_connected: true,
    }),
  ),
  getAgentAttemptTelemetry: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
  getAgentTrajectoryTimings: vi.fn().mockRejectedValue(new Error('offline')),
}));

vi.mock('@/lib/api/mcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/mcp')>()),
  listMcpInvocations: vi.fn().mockResolvedValue({ invocations: [] }),
  getMcpThreadBindings: vi.fn().mockResolvedValue({ bindings: [] }),
  listMcpConnections: vi.fn().mockResolvedValue({ connections: [] }),
}));

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn().mockResolvedValue({ questions: [], attempt_id: 1 }),
  answerThreadQuestion: vi.fn(),
}));

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue([]) }));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn().mockResolvedValue({
    thread_id: 'ajob_1',
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: 'ajob_1',
    latest_turn_no: 1,
    latest_job_state: 'succeeded',
  }),
}));

/** A settled turn whose session can be forked. */
function makeJob(overrides: Partial<AgentJob> = {}): AgentJob {
  return {
    id: 'ajob_1',
    threadId: 'ajob_1',
    turnNo: 1,
    title: 'Current task',
    prompt: 'Current task\nwith all of its detail.',
    state: 'done',
    conversationState: soleTurnConversationState(overrides.state ?? 'done'),
    repo: 'owner/repository',
    baseRef: 'dev',
    baseSha: 'abcdef1',
    branch: 'agent/ajob_1',
    runtime: 'claude-code',
    model: 'qwen-test',
    modelConnectionId: TEST_CONNECTION,
    sandbox: 'container',
    sandboxId: 'asbx_1',
    workspaceShared: true,
    nativeForkAvailable: true,
    attempts: [{ no: 1, status: 'finished' }],
    currentAttemptNo: 1,
    events: [{ kind: 'message', text: 'I found the **cause**.', attemptNo: 1 }],
    diffFiles: [],
    diffStat: { add: 0, del: 0 },
    gates: [],
    ...overrides,
  };
}

const HISTORY = [
  { id: 1, role: 'user' as const, content: 'Earlier question', jobId: 'ajob_0', createdAt: null },
  {
    id: 2,
    role: 'assistant' as const,
    content: 'Earlier answer',
    jobId: 'ajob_0',
    createdAt: null,
  },
];

const dialog = () => screen.getByRole('dialog');
const SHARED = /Both tasks share one workspace/;
const NO_UNDO = /Rewinding does not undo file changes/;

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('confirming a fork', () => {
  it('asks in the page’s own dialog, says the workspace is shared, and creates nothing until confirmed', async () => {
    const confirm = vi.spyOn(globalThis, 'confirm');
    vi.mocked(forkAgentJob).mockResolvedValue({ id: 'ajob_fork' } as never);
    render(<JobDetail job={makeJob()} />);

    fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Fork' }));
    expect(dialog()).toHaveAccessibleName('Fork this task?');
    expect(dialog()).toHaveTextContent(SHARED);
    expect(dialog()).not.toHaveTextContent(NO_UNDO);
    expect(within(dialog()).getByRole('button', { name: 'Fork' })).toHaveFocus();
    expect(forkAgentJob).not.toHaveBeenCalled();

    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('ajob_1'));
    expect(navigation.push).toHaveBeenCalledWith('/ajob_fork');
    expect(confirm).not.toHaveBeenCalled();
  });

  it.each([
    ['Cancel', () => fireEvent.click(within(dialog()).getByRole('button', { name: 'Cancel' }))],
    ['Escape', () => fireEvent.keyDown(dialog(), { key: 'Escape' })],
  ])('creates nothing when the owner chooses %s', (_way, dismiss) => {
    render(<JobDetail job={makeJob()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Fork from here' }));
    dismiss();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(forkAgentJob).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Fork from here' })).not.toHaveAttribute(
      'aria-disabled',
    );
  });

  it('forks the settled current native session', async () => {
    let finish!: (fork: unknown) => void;
    vi.mocked(forkAgentJob).mockReturnValue(new Promise((resolve) => (finish = resolve)) as never);
    const { rerender } = render(
      <JobDetail
        job={makeJob({
          events: [
            { kind: 'message', text: 'Intermediate update', attemptNo: 1 },
            { kind: 'message', text: 'Final answer', attemptNo: 1 },
          ],
        })}
      />,
    );

    expect(screen.getAllByRole('button', { name: 'Fork from here' })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Fork from here' }));
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));
    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('ajob_1'));

    // The control that asked shows the fork being created; the menu's Fork
    // waits and says so.
    const working = screen.getByRole('button', { name: 'Creating fork…' });
    expect(working).toHaveAttribute('aria-busy', 'true');
    fireEvent.click(working);
    fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
    expect(screen.getByRole('menuitem', { name: 'Creating fork…' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });

    await act(async () => finish({ id: 'ajob_fork', thread_id: 'thread-fork' }));
    expect(navigation.push).toHaveBeenCalledWith('/ajob_fork');
    // Until the fork replaces this page, nothing asks for a second one.
    fireEvent.click(screen.getByRole('button', { name: 'Creating fork…' }));
    expect(forkAgentJob).toHaveBeenCalledTimes(1);

    rerender(
      <JobDetail
        job={makeJob({
          id: 'ajob_fork',
          events: [{ kind: 'message', text: 'Forked answer', attemptNo: 1 }],
        })}
      />,
    );
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Fork from here' })).not.toHaveAttribute(
        'aria-disabled',
      ),
    );
  });

  it('tells the task list about the new task, and reads it again after a failure', async () => {
    const changes: string[][] = [];
    const stop = onAgentSessionsChanged((change) => changes.push(change.threadIds));
    vi.mocked(forkAgentJob)
      .mockResolvedValueOnce({ id: 'ajob_fork', thread_id: 'thread-fork' } as never)
      .mockRejectedValueOnce(new APIError('UNKNOWN_ERROR', 'Gateway timeout', 504));
    try {
      const { rerender } = render(<JobDetail job={makeJob()} />);
      fireEvent.click(screen.getByRole('button', { name: 'Fork from here' }));
      fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));
      await waitFor(() => expect(changes).toEqual([['thread-fork']]));

      rerender(<JobDetail job={makeJob({ id: 'ajob_2' })} />);
      fireEvent.click(screen.getByRole('button', { name: 'Fork from here' }));
      fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));
      // A lost response can hide a fork the server made.
      await waitFor(() => expect(changes).toEqual([['thread-fork'], []]));
      expect(await screen.findByText('Gateway timeout')).toBeInTheDocument();
    } finally {
      stop();
    }
  });

  it('offers exactly one Fork action at the final assistant boundary of a turn', async () => {
    vi.mocked(forkAgentJob).mockResolvedValue({ id: 'ajob_boundary_fork' } as never);
    render(
      <JobDetail
        job={makeJob({
          turnNo: 2,
          historyTurns: [
            {
              jobId: 'ajob_0',
              turnNo: 1,
              state: 'done',
              forkable: true,
              messages: HISTORY,
              events: [
                { kind: 'message', text: 'Intermediate assistant update', attemptNo: 1 },
                {
                  kind: 'tool_use',
                  tool: 'Read',
                  detail: 'README.md',
                  output: [],
                  attemptNo: 1,
                },
                { kind: 'message', text: 'Final settled answer', attemptNo: 1 },
              ],
            },
          ],
        })}
      />,
    );

    const historicalTurn = within(screen.getByLabelText('Run 1'));
    expect(historicalTurn.getAllByRole('button', { name: 'Fork from here' })).toHaveLength(1);
    expect(historicalTurn.queryByRole('button', { name: 'Edit & rewind' })).not.toBeInTheDocument();
    fireEvent.click(historicalTurn.getByRole('button', { name: 'Fork from here' }));
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));

    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('ajob_0'));
  });
});

describe('Edit & rewind', () => {
  it.each([
    ['failed', 'Run 2', 'Retry this failed prompt'],
    ['current', 'Run 3', 'Current task\nwith all of its detail.'],
  ])('rewinds the %s turn from the nearest successful boundary', async (_turn, label, prompt) => {
    vi.mocked(forkAgentJob).mockResolvedValue({ id: 'ajob_rewind_failed' } as never);
    render(
      <JobDetail
        job={makeJob({
          turnNo: 3,
          historyTurns: [
            {
              jobId: 'ajob_success',
              turnNo: 1,
              state: 'done',
              forkable: true,
              messages: HISTORY,
              events: [{ kind: 'message', text: 'Settled answer', attemptNo: 1 }],
            },
            {
              jobId: 'ajob_failed',
              turnNo: 2,
              state: 'failed',
              forkable: false,
              messages: [
                {
                  id: 3,
                  role: 'user',
                  content: 'Retry this failed prompt',
                  jobId: 'ajob_failed',
                  createdAt: null,
                },
                {
                  id: 4,
                  role: 'assistant',
                  content: 'Partial failed output',
                  jobId: 'ajob_failed',
                  createdAt: null,
                },
              ],
              events: [{ kind: 'message', text: 'Partial failed output', attemptNo: 1 }],
            },
          ],
        })}
      />,
    );

    const failedTurn = within(screen.getByLabelText('Run 2'));
    expect(failedTurn.queryByRole('button', { name: 'Fork from here' })).not.toBeInTheDocument();
    fireEvent.click(
      within(screen.getByLabelText(label)).getByRole('button', { name: 'Edit & rewind' }),
    );
    expect(dialog()).toHaveAccessibleName('Edit and rewind?');
    expect(dialog()).toHaveTextContent(SHARED);
    expect(dialog()).toHaveTextContent(NO_UNDO);
    expect(forkAgentJob).not.toHaveBeenCalled();
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork and edit' }));

    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('ajob_success'));
    expect(sessionStorage.getItem('agent-rewind-draft-ajob_rewind_failed')).toBe(prompt);
  });

  it('forks before a user prompt and carries it to the child as a one-shot edit draft', async () => {
    vi.mocked(forkAgentJob).mockResolvedValue({ id: 'ajob_rewind' } as never);
    const historicalTurn = {
      jobId: 'ajob_0',
      turnNo: 1,
      state: 'done' as const,
      forkable: true,
      messages: HISTORY,
      events: [{ kind: 'message' as const, text: 'Earlier answer', attemptNo: 1 }],
    };
    const { rerender } = render(
      <JobDetail
        job={makeJob({ turnNo: 2, threadMessages: HISTORY, historyTurns: [historicalTurn] })}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Edit & rewind' }));
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork and edit' }));

    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('ajob_0'));
    expect(sessionStorage.getItem('agent-rewind-draft-ajob_rewind')).toBe(
      'Current task\nwith all of its detail.',
    );
    expect(navigation.push).toHaveBeenCalledWith('/ajob_rewind');

    rerender(<JobDetail job={makeJob({ id: 'ajob_rewind', turnNo: 1 })} />);
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Add a follow-up' })).toHaveValue(
        'Current task\nwith all of its detail.',
      ),
    );
    expect(sessionStorage.getItem('agent-rewind-draft-ajob_rewind')).toBeNull();
  });

  it('keeps the edited message as the new task’s draft, so it is there after a reload', async () => {
    vi.mocked(forkAgentJob).mockResolvedValue({
      id: 'ajob_rewind',
      thread_id: 'thread-rewind',
    } as never);
    const historicalTurn = {
      jobId: 'ajob_0',
      turnNo: 1,
      state: 'done' as const,
      forkable: true,
      messages: HISTORY,
      events: [{ kind: 'message' as const, text: 'Earlier answer', attemptNo: 1 }],
    };
    render(
      <JobDetail
        job={makeJob({ turnNo: 2, threadMessages: HISTORY, historyTurns: [historicalTurn] })}
        userId="alice"
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Edit & rewind' }));
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork and edit' }));
    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/ajob_rewind'));
    expect(localStorage.getItem(composerDraftStorageKey('alice', 'thread-rewind'))).not.toBeNull();

    // A reload: the one-shot copy for this tab is gone, the saved draft is not.
    cleanup();
    sessionStorage.clear();
    render(
      <JobDetail
        job={makeJob({ id: 'ajob_rewind', threadId: 'thread-rewind', turnNo: 1 })}
        userId="alice"
      />,
    );
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Add a follow-up' })).toHaveValue(
        'Current task\nwith all of its detail.',
      ),
    );
  });
});

describe('a Fork control that cannot fork', () => {
  it.each([
    [{ state: 'running' as const }, 'Wait for the run to finish.'],
    [
      { nativeForkAvailable: false, nativeForkUnavailable: 'subscription' as const },
      'A run on your own subscription cannot be forked yet.',
    ],
    [{ archivedAt: '2026-09-10T00:00:00Z' }, 'Unarchive this task to fork it.'],
  ])('stays in the menu, unavailable, and says why: %o', (overrides, reason) => {
    render(<JobDetail job={makeJob(overrides)} />);
    fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
    const fork = screen.getByRole('menuitem', { name: 'Fork' });
    expect(fork).toHaveAttribute('aria-disabled', 'true');
    expect(fork).toHaveAccessibleDescription(reason);
    fireEvent.click(fork);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(forkAgentJob).not.toHaveBeenCalled();
  });

  /** A settled earlier turn, as the server reports it while `reason` holds. */
  const storedTurn = (reason?: 'running' | 'runtime') => ({
    jobId: 'ajob_0',
    turnNo: 1,
    state: 'done' as const,
    forkable: reason === undefined,
    ...(reason ? { forkUnavailable: reason } : {}),
    messages: HISTORY,
    events: [{ kind: 'message' as const, text: 'Earlier answer', attemptNo: 1 }],
  });

  it.each([
    ['before the run started', undefined],
    ['after the run started', 'running' as const],
  ])(
    'keeps Fork from here and Edit & rewind on the messages while a run goes, and says why: read %s',
    (_read, reason) => {
      render(
        <JobDetail
          job={makeJob({
            turnNo: 2,
            state: 'running',
            nativeForkAvailable: false,
            nativeForkUnavailable: 'running',
            historyTurns: [storedTurn(reason)],
          })}
        />,
      );
      const forkHere = within(screen.getByLabelText('Run 1')).getByRole('button', {
        name: 'Fork from here',
      });
      const rewind = within(screen.getByLabelText('Run 2')).getByRole('button', {
        name: 'Edit & rewind',
      });
      for (const control of [forkHere, rewind]) {
        expect(control).toHaveAttribute('aria-disabled', 'true');
        expect(control).toHaveAccessibleDescription('Wait for the run to finish.');
        fireEvent.click(control);
      }
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(forkAgentJob).not.toHaveBeenCalled();
    },
  );

  it('keeps Fork from here on an archived task, unavailable until it is unarchived', () => {
    const archived = makeJob({ archivedAt: '2026-09-10T00:00:00Z' });
    const { rerender } = render(<JobDetail job={archived} />);
    const forkHere = screen.getByRole('button', { name: 'Fork from here' });
    expect(forkHere).toHaveAttribute('aria-disabled', 'true');
    expect(forkHere).toHaveAccessibleDescription('Unarchive this task to fork it.');
    fireEvent.click(forkHere);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    rerender(<JobDetail job={{ ...archived, archivedAt: null }} />);
    expect(screen.getByRole('button', { name: 'Fork from here' })).not.toHaveAttribute(
      'aria-disabled',
    );
  });

  it('says a fork is being created elsewhere on the reply’s Fork from here', () => {
    render(
      <JobDetail job={makeJob({ nativeForkAvailable: false, nativeForkUnavailable: 'forking' })} />,
    );
    const forkHere = screen.getByRole('button', { name: 'Fork from here' });
    expect(forkHere).toHaveAttribute('aria-disabled', 'true');
    expect(forkHere).toHaveAccessibleDescription(
      'A fork of this task is being created. Wait for it to finish.',
    );
  });

  it('offers no Fork from here or Edit & rewind at a turn the server cannot fork for a lasting reason', () => {
    // The task menu's Fork gives the reason for the turn on screen.
    render(<JobDetail job={makeJob({ turnNo: 2, historyTurns: [storedTurn('runtime')] })} />);
    const earlier = within(screen.getByLabelText('Run 1'));
    expect(earlier.queryByRole('button', { name: 'Fork from here' })).not.toBeInTheDocument();
    const current = within(screen.getByLabelText('Run 2'));
    expect(current.getByRole('button', { name: 'Fork from here' })).not.toHaveAttribute(
      'aria-disabled',
    );
    expect(current.queryByRole('button', { name: 'Edit & rewind' })).not.toBeInTheDocument();
  });
});

describe('a fork', () => {
  const copied = jobRow({
    id: 'ajob_copy',
    thread_id: 'thread-fork',
    turn_no: 1,
    state: 'succeeded',
    task_prompt: 'Find the cause',
    forked_from_job_id: 'ajob_parent',
  });
  const fork = () =>
    makeJob({ id: 'ajob_copy', threadId: 'thread-fork', forkSourceJobId: 'ajob_parent' });

  it('says in its header that it shares the workspace of the task it came from', async () => {
    vi.mocked(getAgentJob).mockResolvedValue(
      jobRow({ id: 'ajob_parent', title: 'Fix the parser', turn_no: 1 }),
    );
    render(<JobDetail job={fork()} threadJobs={[copied]} />);
    const badge = await screen.findByRole('note', { name: 'Shared workspace' });
    await waitFor(() =>
      expect(badge).toHaveAccessibleDescription(
        'This task is a fork of “Fix the parser”. Both use the same files and Git repository, so a change in one shows in the other.',
      ),
    );
    expect(getAgentJob).toHaveBeenCalledWith('ajob_parent');
    // Its steps are read only once the trajectory asks for them.
    expect(listAllAgentThreadEvents).not.toHaveBeenCalled();
  });

  it('still says so when the task it came from was deleted', async () => {
    vi.mocked(getAgentJob).mockRejectedValue(new APIError('NOT_FOUND', 'Not found', 404));
    render(<JobDetail job={fork()} threadJobs={[copied]} />);
    const badge = await screen.findByRole('note', { name: 'Shared workspace' });
    expect(badge).toHaveAccessibleDescription(/This task is a fork\./);
  });

  it('is not a fork without a parent', () => {
    render(<JobDetail job={makeJob()} />);
    expect(screen.queryByRole('note', { name: 'Shared workspace' })).not.toBeInTheDocument();
  });
});

describe('the copy’s header', () => {
  it('says which task it was forked from and links back to it', () => {
    render(
      <JobDetail
        job={makeJob({ forkedFrom: { jobId: 'ajob_source', title: 'Original task' } })}
        userId="owner"
      />,
    );

    const header = screen.getByRole('banner');
    expect(header).toHaveTextContent('Forked from Original task');
    expect(within(header).getByRole('link', { name: 'Original task' })).toHaveAttribute(
      'href',
      '/ajob_source',
    );
  });

  it('says nothing for a task that is no copy', () => {
    render(<JobDetail job={makeJob()} userId="owner" />);

    expect(screen.getByRole('banner')).not.toHaveTextContent('Forked from');
  });
});
