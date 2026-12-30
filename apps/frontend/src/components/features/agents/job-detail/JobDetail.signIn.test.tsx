// @vitest-environment jsdom
import { answerQueue, laterTurn, pageConfig } from '@/test/jobDetailPage';
import { answerConversation, ReadTaskPage } from '@/test/readTaskPage';
import { deferred } from '@/test/deferred';
import { displayJob } from '@/test/displayJob';
import { terminal, openedTerminal } from '@/test/terminals';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentConfig, openAgentTerminal, streamAgentTerminal } from '@/lib/api/agents';
import { submitThreadMessage, type ThreadMessageResultApi } from '@/lib/api/pendingMessages';
import { jobRow } from '@/test/agentJobs';
import { JobDetail } from './JobDetail';
import type { AgentJob } from '@/components/features/agents/types';

answerQueue('ajob_sign', 'failed');
vi.mocked(getAgentConfig).mockResolvedValue(
  pageConfig({
    runtimes: ['codex'],
    model_connections: [],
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
);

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

const DETAIL =
  "Codex is not signed in to ChatGPT in this chat. Open this chat's Terminal tab, choose " +
  'Sign in to ChatGPT, finish signing in there, and send your message again. A sign-in ' +
  "lasts while this chat's sandbox runs. (subscription_sign_in_required)";

const FAILED = displayJob({
  id: 'ajob_sign',
  threadId: 'athr_sign',
  title: 'Write the schema notes',
  prompt: 'Write the schema notes',
  state: 'failed',
  stateNote: DETAIL,
  failureCause: 'subscription_sign_in_required',
  runtime: 'codex',
  model: 'gpt-5.5',
  modelConnectionId: 'sub_codex',
});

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
      await screen.findByText('Your task starts automatically once you sign in.'),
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

  it('moves the page to the new turn, also when it was left meanwhile and opened again', async () => {
    const failed = jobRow({
      id: 'ajob_sign',
      thread_id: 'athr_sign',
      task_prompt: 'Write the schema notes',
      state: 'failed',
      conversation_state: 'failed',
      detail: DETAIL,
      runtime: 'codex',
      model: 'gpt-5.5',
      model_connection_id: 'sub_codex',
    });
    const jobs = [failed];
    answerConversation(jobs);
    const sent = deferred<ThreadMessageResultApi>();
    vi.mocked(submitThreadMessage).mockReturnValue(sent.promise);
    const onNewerTurn = vi.fn();
    const page = <ReadTaskPage jobId="ajob_sign" onNewerTurn={onNewerTurn} />;
    const view = render(page);
    await screen.findByText('Your message will be sent again automatically after sign-in.');
    fireEvent.click(screen.getByRole('button', { name: 'Sign in to ChatGPT' }));
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledOnce());
    view.unmount();

    render(page);
    await screen.findByText('Your message will be sent again automatically after sign-in.');
    const next = laterTurn({ thread_id: 'athr_sign', state: 'running' });
    jobs.push(next);
    await act(async () => sent.resolve({ pending: null, job: next }));
    await waitFor(() => expect(onNewerTurn).toHaveBeenCalledWith(next.id));
  });
});

describe('the sign-in a running turn waits for', () => {
  const RUNNING: AgentJob = {
    ...FAILED,
    state: 'running',
    conversationState: 'running',
    stateNote: undefined,
    failureCause: undefined,
    currentAttemptId: 1,
    currentAttemptNo: 1,
    events: [
      {
        kind: 'lifecycle',
        text: 'workspace_preparing',
        at: '2026-12-25T10:00:00Z',
        endedAt: '2026-12-25T10:00:05Z',
        attemptNo: 1,
      },
    ],
  };
  const WAITING: AgentJob = { ...RUNNING, signInWait: true };
  const pill = () => screen.getByRole('group', { name: 'Run status' });
  const button = () => screen.queryByRole('button', { name: 'Sign in to ChatGPT' });

  it('opens the Terminal with the login running, and leaves the message to the turn', async () => {
    const { rerender } = render(<JobDetail userId="alice" job={RUNNING} />);
    await waitFor(() => expect(getAgentConfig).toHaveBeenCalled());
    rerender(<JobDetail userId="alice" job={WAITING} />);
    expect(await screen.findByText('Sign in to ChatGPT to start Codex')).toBeInTheDocument();
    await waitFor(() => expect(pill()).toHaveTextContent(/^Waiting for sign-in/));
    await waitFor(() =>
      expect(openAgentTerminal).toHaveBeenCalledWith('ajob_sign', expect.anything(), {
        signIn: true,
      }),
    );
    rerender(<JobDetail userId="alice" job={RUNNING} />);
    await waitFor(() =>
      expect(screen.queryByText('Sign in to ChatGPT to start Codex')).not.toBeInTheDocument(),
    );
    expect(openAgentTerminal).toHaveBeenCalledOnce();
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('leaves the caret in the follow-up box when the login opens by itself', async () => {
    const { rerender } = render(<JobDetail userId="alice" job={RUNNING} />);
    await waitFor(() => expect(getAgentConfig).toHaveBeenCalled());
    const box = screen.getByRole('textbox');
    box.focus();
    rerender(<JobDetail userId="alice" job={WAITING} />);
    await waitFor(() => expect(openAgentTerminal).toHaveBeenCalledOnce());
    expect(screen.getByRole('tab', { name: 'Terminal' })).toBeVisible();
    expect(box).toHaveFocus();
  });

  it('shows the card after a reload, and its button opens the login', async () => {
    render(<JobDetail userId="alice" job={WAITING} />);
    await waitFor(() => expect(button()).toBeInTheDocument());
    expect(openAgentTerminal).not.toHaveBeenCalled();
    fireEvent.click(button()!);
    await waitFor(() => expect(openAgentTerminal).toHaveBeenCalledOnce());
    expect(screen.getByRole('tab', { name: 'Terminal' })).toHaveFocus();
  });
});

// Only the conversation's latest turn waits for a sign-in.
describe('the header’s status pill after a turn failed for want of a sign-in', () => {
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
