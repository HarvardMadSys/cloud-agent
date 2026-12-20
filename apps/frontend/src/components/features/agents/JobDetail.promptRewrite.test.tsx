// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentConfig } from '@/lib/api/agents';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { rewritePrompt, type RewritePromptResult } from '@/lib/api/promptRewrite';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { soleTurnConversationState } from '@/test/conversationState';

// Automatic prompt optimization in a conversation: the result is offered
// beside the follow-up, and Send keeps sending the draft in the box while the
// optimization runs. Send used to stay disabled until it finished.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/ajob_1',
}));
vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentConfig: vi.fn(),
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
vi.mock('@/lib/api/promptRewrite', () => ({ rewritePrompt: vi.fn() }));
vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  submitThreadMessage: vi.fn(),
  getThreadQueue: vi.fn().mockResolvedValue({
    thread_id: 'ajob_1',
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: 'ajob_1',
    latest_turn_no: 1,
    latest_job_state: 'succeeded',
  }),
}));

const DRAFT = 'Also cover the logout path';
const PR_URL = 'https://github.com/owner/repository/pull/7';
const OPTIMIZED = 'Extend the fix to the logout path.\n\n- Add a test for logging out twice.';

const JOB: AgentJob = {
  id: 'ajob_1',
  threadId: 'ajob_1',
  turnNo: 1,
  title: 'Fix the login bug',
  prompt: 'Fix the login bug',
  state: 'done',
  conversationState: soleTurnConversationState('done'),
  repo: 'owner/repository',
  baseRef: 'dev',
  baseSha: 'abcdef1',
  branch: 'agent/ajob_1',
  runtime: 'claude-code',
  model: 'model-a',
  modelConnectionId: TEST_CONNECTION,
  sandbox: 'container',
  attempts: [{ no: 1, status: 'finished' }],
  currentAttemptNo: 1,
  events: [],
  diffFiles: [],
  diffStat: { add: 0, del: 0 },
  gates: [],
};

function deferred() {
  let resolve!: (result: RewritePromptResult) => void;
  const promise = new Promise<RewritePromptResult>((yes) => {
    resolve = yes;
  });
  return { promise, resolve };
}

function followUp() {
  return screen.getByLabelText('Add a follow-up');
}

function sendButton() {
  return screen.getByRole('button', { name: 'Send' });
}

function preview() {
  return screen.queryByRole('region', { name: 'Optimized prompt' });
}

/** A draft typed, then its optimization started from the prompt options. */
async function optimizeDraft({
  clarify = false,
  ...props
}: Partial<ComponentProps<typeof JobDetail>> & { clarify?: boolean } = {}) {
  render(<JobDetail job={JOB} {...props} />);
  await waitFor(() => expect(getAgentConfig).toHaveBeenCalled());
  fireEvent.change(followUp(), { target: { value: DRAFT } });
  fireEvent.click(screen.getByRole('button', { name: 'Prompt options' }));
  const trigger = await screen.findByRole('button', { name: 'Automatic prompt optimization' });
  await waitFor(() => expect(trigger).toBeEnabled());
  if (clarify) {
    fireEvent.click(screen.getByRole('checkbox', { name: 'Ask clarification questions first' }));
  }
  await act(async () => fireEvent.click(trigger));
}

/**
 * Watch PR pressed, with its request held open: the page is busy sending its
 * own message, and the draft stays for the owner's next one.
 */
async function startWatchingPr() {
  let finish!: (value: unknown) => void;
  vi.mocked(submitThreadMessage).mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve;
    }) as never,
  );
  const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
  await waitFor(() => expect(watch).toBeEnabled());
  fireEvent.click(watch);
  await waitFor(() =>
    expect(submitThreadMessage).toHaveBeenCalledWith(
      'ajob_1',
      expect.objectContaining({ require_idle: true, expected_latest_job_id: 'ajob_1' }),
      expect.anything(),
    ),
  );
  return async () => act(async () => finish({ pending: null, job: { id: 'ajob_child' } }));
}

beforeEach(() => {
  vi.mocked(getAgentConfig)
    .mockReset()
    .mockResolvedValue(
      agentConfig({
        repos: ['owner/repository'],
        runtimes: ['claude-code'],
        ...offering(['model-a']),
        github_connected: true,
        github_install_url: null,
      }),
    );
  vi.mocked(submitThreadMessage)
    .mockReset()
    .mockResolvedValue({ pending: null, job: { id: 'ajob_child' } } as never);
  vi.mocked(rewritePrompt).mockReset();
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('automatic prompt optimization in a conversation', () => {
  it('keeps Send enabled while it works, and Send sends the draft as it is', async () => {
    const request = deferred();
    vi.mocked(rewritePrompt).mockReturnValueOnce(request.promise);
    await optimizeDraft();
    expect(screen.getByText('Optimizing…')).toHaveAttribute('role', 'status');
    expect(sendButton()).toBeEnabled();
    const signal = vi.mocked(rewritePrompt).mock.calls[0][1];

    fireEvent.click(sendButton());
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', { prompt: DRAFT }),
    );
    expect(signal?.aborted).toBe(true);
    await act(async () => request.resolve({ kind: 'prompt', prompt: OPTIMIZED }));
    expect(preview()).not.toBeInTheDocument();
  });

  it('offers the result beside the follow-up; Use this puts it in the box and Revert puts the draft back', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
    await optimizeDraft();
    expect(preview()!.textContent).toBe(OPTIMIZED);
    expect(followUp()).toHaveValue(DRAFT);
    expect(sendButton()).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
    expect(followUp()).toHaveValue(OPTIMIZED);
    expect(followUp()).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Revert' }));
    expect(followUp()).toHaveValue(DRAFT);
    expect(followUp()).toHaveFocus();
    expect(screen.queryByRole('button', { name: 'Revert' })).not.toBeInTheDocument();
  });

  it('sends the optimized prompt once it is used', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
    await optimizeDraft();
    fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
    fireEvent.click(sendButton());
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', { prompt: OPTIMIZED }),
    );
    // Sent: the box is empty, and there is nothing left to revert.
    await waitFor(() => expect(followUp()).toHaveValue(''));
    expect(screen.queryByRole('button', { name: 'Revert' })).not.toBeInTheDocument();
  });

  it('keeps the result on offer while Watch PR sends its own message', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
    await optimizeDraft({ job: { ...JOB, prUrl: PR_URL }, userId: 'alice' });
    expect(preview()!.textContent).toBe(OPTIMIZED);

    const finish = await startWatchingPr();
    expect(preview()!.textContent).toBe(OPTIMIZED);
    expect(followUp()).toHaveValue(DRAFT);
    await finish();
    expect(preview()!.textContent).toBe(OPTIMIZED);
    fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
    expect(followUp()).toHaveValue(OPTIMIZED);
  });

  it('keeps the clarification questions and the typed answers while Watch PR sends its own message', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({
      kind: 'questions',
      questions: ['Which logout paths?', 'Should the session survive?'],
    });
    await optimizeDraft({ job: { ...JOB, prUrl: PR_URL }, userId: 'alice', clarify: true });
    fireEvent.change(screen.getByLabelText('Which logout paths?'), {
      target: { value: 'The menu and the expired token' },
    });

    const finish = await startWatchingPr();
    expect(screen.getByLabelText('Which logout paths?')).toHaveValue(
      'The menu and the expired token',
    );
    await finish();
    expect(screen.getByLabelText('Which logout paths?')).toHaveValue(
      'The menu and the expired token',
    );
    expect(screen.getByLabelText('Should the session survive?')).toBeEnabled();
    expect(followUp()).toHaveValue(DRAFT);
    expect(rewritePrompt).toHaveBeenCalledTimes(1);
  });
});
