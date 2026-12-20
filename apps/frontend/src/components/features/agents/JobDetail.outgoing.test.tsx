// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { terminalListing } from '@/test/terminals';
import { soleTurnConversationState } from '@/test/conversationState';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentConfig } from '@/lib/api/agents';
import {
  getThreadQueue,
  submitThreadMessage,
  type PendingMessageApi,
  type ThreadMessageResultApi,
  type ThreadQueueApi,
} from '@/lib/api/pendingMessages';

import { composerDraftStorageKey } from './composer/useComposerDraft';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/job-1',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentConfig: vi.fn(),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
  listAgentTerminals: vi.fn().mockResolvedValue(terminalListing()),
  getAgentJobFiles: vi.fn().mockResolvedValue({ path: '', kind: 'directory', entries: [] }),
  getAgentJobGit: vi.fn().mockResolvedValue({ available: false }),
  getAgentJobGitMetadata: vi.fn().mockResolvedValue({ available: false, changes: [] }),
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

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue({ skills: [] }) }));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn(),
  submitThreadMessage: vi.fn(),
}));

const PROMPT = 'Now handle empty input';

function turn(no: number, overrides: Partial<AgentJob> = {}): AgentJob {
  return {
    id: `job-${no}`,
    turnNo: no,
    threadId: 'thread',
    title: 'Parser',
    prompt: 'Write the parser',
    state: 'done',
    conversationState: soleTurnConversationState(overrides.state ?? 'done'),
    repo: 'owner/repository',
    baseRef: 'dev',
    baseSha: 'abcdef1',
    branch: 'agent/task',
    runtime: 'claude-code',
    model: 'qwen-test',
    modelConnectionId: TEST_CONNECTION,
    sandbox: 'container',
    attempts: [{ no: 1, status: 'finished' }],
    currentAttemptNo: 1,
    events: [],
    diffFiles: [],
    diffStat: { add: 0, del: 0 },
    gates: [],
    ...overrides,
  };
}

function queue(state: string): ThreadQueueApi {
  return {
    thread_id: 'thread',
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: 'job-1',
    latest_turn_no: 1,
    latest_job_state: state,
    mid_turn_input_supported: false,
  };
}

/** A send the test answers when it chooses. */
function heldSend() {
  let answer!: (result: ThreadMessageResultApi) => void;
  let refuse!: (cause: Error) => void;
  vi.mocked(submitThreadMessage).mockImplementationOnce(
    () =>
      new Promise((resolve, reject) => {
        answer = resolve;
        refuse = reject;
      }),
  );
  return {
    answer: (result: ThreadMessageResultApi) => act(async () => answer(result)),
    refuse: (cause: Error) => act(async () => refuse(cause)),
  };
}

const nextTurn = { id: 'job-2', turn_no: 2 } as NonNullable<ThreadMessageResultApi['job']>;
const transcript = () => screen.getByRole('region', { name: 'Task progress' });
const savedDraft = () =>
  JSON.parse(localStorage.getItem(composerDraftStorageKey('alice', 'thread')) ?? 'null')?.value;

async function send(text: string) {
  const box = screen.getByLabelText('Add a follow-up');
  fireEvent.change(box, { target: { value: text } });
  await waitFor(() => expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeEnabled());
  fireEvent.keyDown(box, { key: 'Enter' });
  await waitFor(() => expect(submitThreadMessage).toHaveBeenCalled());
  return box;
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['qwen-test']),
      github_connected: true,
      github_install_url: null,
    }),
  );
  vi.mocked(getThreadQueue).mockReset();
  vi.mocked(submitThreadMessage).mockReset();
  window.history.replaceState(null, '', '/job-1');
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('a follow-up that starts the next turn', () => {
  it('shows at once as sending, then as sent, and once when its turn is on the page', async () => {
    vi.mocked(getThreadQueue).mockResolvedValue(queue('succeeded'));
    const request = heldSend();
    const { rerender } = render(<JobDetail job={turn(1)} userId="alice" />);
    // Empty before the send, so a screen reader announces "Sending…" when it fills.
    expect(within(transcript()).getByRole('status')).toBeEmptyDOMElement();

    const box = await send(PROMPT);
    expect(box).toHaveValue('');
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(within(transcript()).getByRole('status')).toHaveTextContent('Sending…');
    // Storage keeps the text until the server has it, for a reload meanwhile.
    expect(savedDraft()).toBe(PROMPT);

    await request.answer({ pending: null, job: nextTurn });
    await waitFor(() => expect(window.location.pathname).toBe('/job-2'));
    expect(within(transcript()).queryByText('Sending…')).not.toBeInTheDocument();
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(box).toHaveValue('');
    expect(savedDraft()).toBe('');

    // The page has read the new turn: its own message replaces this one.
    rerender(
      <JobDetail job={turn(2, { prompt: PROMPT, state: 'queued', attempts: [] })} userId="alice" />,
    );
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(transcript().querySelector('[data-outgoing-message]')).toBeNull();
  });

  it('puts a failed send back in the box with the reason, and sends it as it was', async () => {
    vi.mocked(getThreadQueue).mockResolvedValue(queue('succeeded'));
    const first = heldSend();
    render(<JobDetail job={turn(1)} userId="alice" />);

    const box = await send(PROMPT);
    expect(box).toHaveValue('');
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);

    await first.refuse(new Error('The server did not answer'));
    expect(await screen.findByRole('alert')).toHaveTextContent('The server did not answer');
    expect(box).toHaveValue(PROMPT);
    expect(within(transcript()).queryByText(PROMPT)).not.toBeInTheDocument();

    const retry = heldSend();
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(2));
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    await retry.answer({ pending: null, job: nextTurn });
    expect(vi.mocked(submitThreadMessage).mock.calls).toEqual([
      ['thread', { prompt: PROMPT }],
      ['thread', { prompt: PROMPT }],
    ]);
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(box).toHaveValue('');
  });
});

describe('a follow-up sent while a turn runs', () => {
  it('stays in the box until the queue shows it, and only there', async () => {
    vi.mocked(getThreadQueue).mockResolvedValue(queue('running'));
    const request = heldSend();
    render(<JobDetail job={turn(1, { state: 'running' })} userId="alice" />);

    const box = await send(PROMPT);
    expect(box).toHaveValue(PROMPT);
    expect(within(transcript()).queryByText(PROMPT)).not.toBeInTheDocument();
    expect(screen.queryByText('Sending…')).not.toBeInTheDocument();

    const pending: PendingMessageApi = {
      id: 'message-1',
      thread_id: 'thread',
      position: 1,
      state: 'queued',
      revision: 1,
      prompt: PROMPT,
    };
    await request.answer({ pending, job: null });
    await waitFor(() => expect(box).toHaveValue(''));
    expect(
      within(screen.getByRole('region', { name: 'Queued messages' })).getByText(PROMPT),
    ).toBeInTheDocument();
    expect(within(transcript()).getAllByText(PROMPT)).toHaveLength(1);
    expect(document.querySelector('[data-outgoing-message]')).toBeNull();
  });
});
