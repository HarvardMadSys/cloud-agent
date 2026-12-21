// @vitest-environment jsdom
import { agentConfig } from '@/test/connectionConfig';
import { terminal, terminalListing, openedTerminal } from '@/test/terminals';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openAgentTerminal, streamAgentTerminal } from '@/lib/api/agents';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { jobRow } from '@/test/agentJobs';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

// The whole path of the one-click sign-in on a turn that failed because the
// chat's agent was not signed in: the card's button opens the chat's Terminal
// tab with the agent's login running, and the login's success sends the failed
// message again. Each part has its own tests beside it.

vi.mock('@xterm/xterm', () => ({
  Terminal: class MockTerminal {
    options: Record<string, unknown>;
    rows = 24;
    cols = 80;
    write = vi.fn((_data: unknown, callback?: () => void) => callback?.());
    writeln = vi.fn();
    reset = vi.fn();
    focus = vi.fn();
    dispose = vi.fn();

    constructor(options: Record<string, unknown>) {
      this.options = options;
    }

    loadAddon() {}
    open() {}
    onData() {
      return { dispose: vi.fn() };
    }
    onBinary() {
      return { dispose: vi.fn() };
    }
  },
}));

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class MockFitAddon {
    fit = vi.fn();
  },
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/ajob_sign',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['codex'],
      github_connected: true,
      subscription_sources: [
        {
          id: 'sub_codex',
          name: 'ChatGPT',
          agent: 'Codex',
          models: ['gpt-5.5'],
          model_runtimes: { 'gpt-5.5': ['codex'] },
          model_efforts: {},
        },
      ],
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
  getAgentJobFiles: vi.fn().mockResolvedValue({ path: '', kind: 'directory', entries: [] }),
  listAgentTerminals: vi.fn().mockResolvedValue(terminalListing()),
  openAgentTerminal: vi.fn(),
  deleteAgentTerminal: vi.fn().mockResolvedValue(undefined),
  resizeAgentTerminal: vi.fn().mockResolvedValue(undefined),
  writeAgentTerminalInput: vi.fn().mockResolvedValue(undefined),
  streamAgentTerminal: vi.fn(),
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
    latest_job_id: 'ajob_sign',
    latest_turn_no: 1,
    latest_job_state: 'failed',
  })),
  submitThreadMessage: vi.fn(),
}));

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue([]) }));

const DETAIL =
  "Codex is not signed in to ChatGPT in this chat. Open this chat's Terminal tab, choose " +
  'Sign in to ChatGPT, finish signing in there, and send your message again. A sign-in ' +
  "lasts while this chat's sandbox runs. (subscription_sign_in_required)";

/** A chat's first turn, failed before its agent started: not signed in. */
const FAILED: AgentJob = {
  id: 'ajob_sign',
  threadId: 'athr_sign',
  turnNo: 1,
  title: 'Write the schema notes',
  prompt: 'Write the schema notes',
  state: 'failed',
  conversationState: 'failed',
  stateNote: DETAIL,
  failureCause: 'subscription_sign_in_required',
  repo: 'owner/repository',
  baseRef: 'dev',
  baseSha: 'abcdef1',
  branch: 'agent/athr_sign',
  runtime: 'codex',
  model: 'gpt-5.5',
  modelConnectionId: 'sub_codex',
  sandbox: 'container',
  attempts: [{ no: 1, status: 'finished' }],
  currentAttemptNo: 1,
  events: [],
  diffFiles: [],
  diffStat: { add: 0, del: 0 },
  gates: [],
};

beforeEach(() => {
  vi.mocked(openAgentTerminal)
    .mockReset()
    .mockResolvedValue(openedTerminal(terminal('term-sign-in')));
  // The login succeeds as soon as its terminal is attached.
  vi.mocked(streamAgentTerminal)
    .mockReset()
    .mockImplementation(async (_job, _terminal, opts) => {
      opts.onAttached({ seq: 0 });
      opts.onExit({ seq: 1, exit_code: 0 });
    });
  vi.mocked(submitThreadMessage).mockReset().mockResolvedValue({ pending: null, job: null });
});

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('the sign-in on a turn that failed for want of it', () => {
  it('opens the Terminal with the login running, then sends the message again', async () => {
    render(<JobDetail userId="alice" job={FAILED} />);
    expect(
      await screen.findByText(
        'Finish signing in in the Terminal tab: your message runs as soon as you are signed in.',
      ),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Sign in to ChatGPT' }));

    const workspace = screen.getByRole('region', { name: 'Task workspace' });
    const views = within(workspace).getByRole('tablist', { name: 'Workspace views' });
    expect(within(views).getByRole('tab', { name: 'Terminal' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await waitFor(() =>
      expect(openAgentTerminal).toHaveBeenCalledWith('ajob_sign', expect.anything(), {
        signIn: true,
      }),
    );
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith(
        'athr_sign',
        {
          prompt: 'Write the schema notes',
          require_idle: true,
          expected_latest_job_id: 'ajob_sign',
        },
        { requestId: 'sign-in-again:v1:athr_sign:ajob_sign' },
      ),
    );
    expect(openAgentTerminal).toHaveBeenCalledOnce();
    expect(submitThreadMessage).toHaveBeenCalledOnce();
  });
});

// The header's pill reads the turn on screen, with what the page knows of the
// conversation's later turns: only its latest turn waits for a sign-in.
describe('the header’s status pill after a turn failed for want of a sign-in', () => {
  /** A turn of the conversation, as the thread read returns it, failed with `detail`. */
  const row = (id: string, turnNo: number, detail: string) =>
    jobRow({
      id,
      thread_id: 'athr_sign',
      turn_no: turnNo,
      state: 'failed',
      conversation_state: 'failed',
      detail,
    });
  const pill = () => screen.getByRole('group', { name: 'Run status' });

  it('waits for the sign-in on the latest turn, after an earlier one failed the same way', () => {
    const second: AgentJob = { ...FAILED, id: 'ajob_sign_2', turnNo: 2 };
    const threadJobs = [row('ajob_sign', 1, DETAIL), row('ajob_sign_2', 2, DETAIL)];
    render(<JobDetail userId="alice" job={second} threadJobs={threadJobs} />);
    expect(pill()).toHaveTextContent(/^Waiting for sign-in/);
  });

  it('says the earlier turn failed once a later turn has failed another way', () => {
    const threadJobs = [row('ajob_sign', 1, DETAIL), row('ajob_later', 2, 'agent exited 1')];
    render(<JobDetail userId="alice" job={FAILED} threadJobs={threadJobs} />);
    expect(pill()).toHaveTextContent(/^Failed/);
  });
});
