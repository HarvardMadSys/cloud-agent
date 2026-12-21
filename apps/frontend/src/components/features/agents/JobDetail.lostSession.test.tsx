// @vitest-environment jsdom
import { agentConfig, offering } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { composerDraftStorageKey } from './composer/useComposerDraft';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

// What a settled task says, and what its message box offers, in each of the
// three ways it can be found after a while: stopped by its owner with its
// session kept, with its sandbox stopped for inactivity (the next message
// wakes it), and with its agent's session lost (only a new task goes on).

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/ajob_idle',
}));

vi.mock('@/components/providers', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers')>()),
  useSignedInAccount: () => 'alice',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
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
    thread_id: 'thread-idle',
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: 'ajob_idle',
    latest_turn_no: 1,
    latest_job_state: 'succeeded',
  }),
}));

const STOPPED_BY_OWNER = 'This response was stopped at your request.';

/** A settled turn whose session and sandbox are live, as after a finished run. */
function task(overrides: Partial<AgentJob> = {}): AgentJob {
  return {
    id: 'ajob_idle',
    turnNo: 1,
    threadId: 'thread-idle',
    title: 'Idle task',
    prompt: 'Fix the issue',
    state: 'needs_review',
    conversationState: 'idle',
    repo: 'owner/repository',
    baseRef: 'dev',
    baseSha: 'abcdef1',
    branch: 'agent/thread-idle',
    runtime: 'claude-code',
    model: 'qwen-test',
    modelConnectionId: 'mconn_owner',
    reasoningEffort: 'high',
    sandbox: 'container',
    sandboxId: 'asbx_idle',
    contextStatus: 'live',
    nativeState: 'ready',
    residentState: 'live',
    attempts: [{ no: 1, status: 'finished' }],
    currentAttemptNo: 1,
    events: [{ kind: 'message', text: 'Done for now.', attemptNo: 1 }],
    diffFiles: [],
    diffStat: { add: 0, del: 0 },
    gates: [],
    ...overrides,
  };
}

/** A turn its owner stopped, with the note the job's `cancelled by owner` detail gives. */
function stopped(overrides: Partial<AgentJob> = {}): AgentJob {
  return task({ state: 'cancelled', stateNote: STOPPED_BY_OWNER, ...overrides });
}

const outcome = () => screen.getByRole('region', { name: 'Task progress' });
const messageBox = () => screen.queryByRole('textbox', { name: 'Add a follow-up' });
const continueLink = () => screen.queryByRole('link', { name: 'Continue in a new task' });
const ASLEEP = /sandbox stopped after a period of inactivity/;

beforeEach(() => localStorage.clear());

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('a run its owner stopped, with the session kept', () => {
  it('says the owner stopped it and keeps the message box', () => {
    render(<JobDetail job={stopped()} userId="alice" />);

    expect(within(outcome()).getByText('Run stopped')).toBeInTheDocument();
    expect(within(outcome()).getAllByText(STOPPED_BY_OWNER)[0]).toBeInTheDocument();
    expect(within(outcome()).getByText(/Send a follow-up to continue/)).toBeInTheDocument();
    expect(within(outcome()).queryByText(/can’t continue/)).toBeNull();
    expect(messageBox()).toBeEnabled();
    expect(continueLink()).toBeNull();
    expect(screen.queryByText(ASLEEP)).toBeNull();
  });

  it('says why it stopped once, in the Run stopped card', () => {
    render(<JobDetail job={stopped()} userId="alice" />);

    const [note, ...repeated] = screen.getAllByText(STOPPED_BY_OWNER);
    expect(repeated).toEqual([]);
    expect(note.parentElement).toHaveTextContent(/^Run stopped/);
  });
});

describe('a task whose sandbox stopped for inactivity', () => {
  it('says the next message wakes it, files and conversation included', () => {
    render(<JobDetail job={task({ residentState: 'stopped' })} userId="alice" />);

    const note = screen.getByText(ASLEEP);
    expect(note).toHaveTextContent(/Your next message restarts it with its files and conversation/);
    expect(messageBox()).toBeEnabled();
    expect(messageBox()).toHaveAccessibleDescription(expect.stringContaining(note.textContent!));
    // Shown once the reader starts writing; until then it only describes the box.
    expect(note).toHaveClass('sr-only');
    // Spaces are not writing.
    fireEvent.change(messageBox()!, { target: { value: '  ' } });
    expect(screen.getByText(ASLEEP)).toHaveClass('sr-only');
    fireEvent.change(messageBox()!, { target: { value: 'Carry on' } });
    expect(screen.getByText(ASLEEP)).not.toHaveClass('sr-only');
    // Once shown it stays, so clearing the draft does not move the transcript.
    fireEvent.change(messageBox()!, { target: { value: '' } });
    expect(screen.getByText(ASLEEP)).not.toHaveClass('sr-only');
    expect(screen.queryByText('Run stopped')).toBeNull();
    expect(continueLink()).toBeNull();
  });

  it('keeps a stopped run’s own note beside it, which blames nothing else', () => {
    render(<JobDetail job={stopped({ residentState: 'stopped' })} userId="alice" />);

    expect(within(outcome()).getAllByText(STOPPED_BY_OWNER)[0]).toBeInTheDocument();
    expect(screen.getByText(ASLEEP)).toBeInTheDocument();
    expect(messageBox()).toBeEnabled();
  });

  it('is not said while a turn wakes it, or once the session is lost', () => {
    const { rerender } = render(
      <JobDetail
        job={task({ residentState: 'stopped', conversationState: 'queued' })}
        userId="alice"
      />,
    );
    expect(screen.queryByText(ASLEEP)).toBeNull();
    rerender(
      <JobDetail job={task({ residentState: 'stopped', nativeState: 'lost' })} userId="alice" />,
    );
    expect(screen.queryByText(ASLEEP)).toBeNull();
  });
});

describe('a task whose agent session is lost', () => {
  it('says its sandbox was lost after a run that kept the session', () => {
    render(<JobDetail job={stopped({ nativeState: 'lost' })} userId="alice" />);

    // The card keeps the stop message and adds a separate line for the lost sandbox.
    expect(within(outcome()).getAllByText(STOPPED_BY_OWNER)[0]).toBeInTheDocument();
    expect(
      within(outcome()).getByText(
        'This task’s sandbox was deleted, or lost with the server it ran on, so this task can’t continue.',
      ),
    ).toBeInTheDocument();
  });

  it('says a stop lost it only when the stop did', () => {
    render(<JobDetail job={stopped({ contextStatus: 'lost', nativeState: 'lost' })} />);

    expect(
      within(outcome()).getByText(
        'The agent was stopped before it could save its session, so this task can’t continue.',
      ),
    ).toBeInTheDocument();
    expect(within(outcome()).queryByText(/sandbox was deleted/)).toBeNull();
  });

  it('says a run that failed before saving lost it, with no stop message', () => {
    render(
      <JobDetail
        job={task({
          state: 'failed',
          conversationState: 'failed',
          stateNote: 'The connection was interrupted before this response could be confirmed.',
          contextStatus: 'lost',
          nativeState: 'lost',
        })}
      />,
    );

    expect(within(outcome()).getByText('Run failed')).toBeInTheDocument();
    expect(
      within(outcome()).getByText(/This run ended before the agent could save its session/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/stopped at your request/)).toBeNull();
  });

  it('replaces the message box with one way on, a new task in the same repository', () => {
    render(<JobDetail job={stopped({ nativeState: 'lost' })} userId="alice" />);

    expect(messageBox()).toBeNull();
    expect(screen.queryByRole('button', { name: /^(Send|Queue)$/ })).toBeNull();
    expect(
      screen.getByText(
        'This task can’t take more messages. A new task keeps its repository, agent and model, but not this conversation or changes that weren’t pushed.',
      ),
    ).toBeInTheDocument();
    expect(continueLink()).toHaveAttribute('href', '/?repo=owner%2Frepository');
  });

  it('opens New task with this task’s repository, branch, agent and model, keeping unsent text', () => {
    localStorage.setItem(
      composerDraftStorageKey('alice', 'new-task'),
      JSON.stringify({
        version: 1,
        revision: 4,
        value: JSON.stringify({
          task: 'Something I was writing',
          repo: 'other/repository',
          mode: 'subscription',
          runtime: 'codex',
          chosenModel: 'gpt-5.5',
          chosenModelConnectionId: 'sub_codex',
          effort: '',
          branch: 'main',
          plugins: [{ plugin: '@example/review' }],
        }),
      }),
    );
    render(
      <JobDetail
        job={stopped({
          nativeState: 'lost',
          workspacePrUrl: 'https://github.com/owner/repository/pull/9',
        })}
        userId="alice"
      />,
    );

    fireEvent.click(continueLink()!);

    const stored = JSON.parse(localStorage.getItem(composerDraftStorageKey('alice', 'new-task'))!);
    expect(stored.revision).toBe(5);
    expect(JSON.parse(stored.value)).toEqual({
      task: 'Something I was writing',
      plugins: [{ plugin: '@example/review' }],
      repo: 'owner/repository',
      runtime: 'claude-code',
      chosenModel: 'qwen-test',
      chosenModelConnectionId: 'mconn_owner',
      effort: 'high',
      // The agent opened a pull request from the conversation's branch, so it is on GitHub.
      branch: 'agent/thread-idle',
    });
  });

  it('starts from the task’s own base branch when nothing was pushed', () => {
    render(<JobDetail job={stopped({ nativeState: 'lost' })} userId="alice" />);

    fireEvent.click(continueLink()!);

    const stored = JSON.parse(localStorage.getItem(composerDraftStorageKey('alice', 'new-task'))!);
    expect(JSON.parse(stored.value)).toMatchObject({ task: '', branch: 'dev', plugins: [] });
  });

  it('carries the task into a tab opened with a middle click', () => {
    render(<JobDetail job={stopped({ nativeState: 'lost' })} userId="alice" />);

    fireEvent(continueLink()!, new MouseEvent('auxclick', { bubbles: true, button: 1 }));

    const stored = JSON.parse(localStorage.getItem(composerDraftStorageKey('alice', 'new-task'))!);
    expect(JSON.parse(stored.value)).toMatchObject({ branch: 'dev' });
  });

  it('says a temporary workspace’s files stay behind', () => {
    render(
      <JobDetail
        job={stopped({ nativeState: 'lost', repo: TEMPORARY_WORKSPACE, branch: '' })}
        userId="alice"
      />,
    );

    expect(
      screen.getByText(
        'This task can’t take more messages. A new task in Scratch keeps its agent and model, but not this conversation or these files.',
      ),
    ).toBeInTheDocument();
    expect(continueLink()).toHaveAttribute('href', '/?repo=%3Atemporary');
  });
});
