// @vitest-environment jsdom
import { agentConfig, offering } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { cancelAgentJob, getAgentAttemptTelemetry } from '@/lib/api/agents';
import { uploadAttachment } from '@/lib/api/attachments';
import { JobDetail } from './JobDetail';
import type { AgentEvent, AgentJob } from './types';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/job-running',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
  getAgentAttemptTelemetry: vi.fn(),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['qwen-test']),
      github_connected: true,
    }),
  ),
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

vi.mock('@/lib/api/attachments', () => ({
  uploadAttachment: vi.fn(),
  deleteAttachment: vi.fn().mockResolvedValue(undefined),
}));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn().mockResolvedValue({
    thread_id: 'thread-running',
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: 'job-running',
    latest_turn_no: 1,
    latest_job_state: 'running',
    mid_turn_input_supported: true,
  }),
}));

const job: AgentJob = {
  id: 'job-running',
  turnNo: 1,
  threadId: 'thread-running',
  title: 'Current task',
  prompt: 'Fix the issue',
  state: 'running',
  conversationState: 'running',
  repo: 'owner/repository',
  baseRef: 'dev',
  baseSha: 'abcdef1',
  branch: 'agent/task',
  runtime: 'claude-code',
  model: 'qwen-test',
  sandbox: 'container',
  attempts: [{ no: 1, status: 'live' }],
  currentAttemptNo: 1,
  events: [],
  diffFiles: [],
  diffStat: { add: 0, del: 0 },
  gates: [],
};

beforeEach(() => {
  vi.mocked(cancelAgentJob).mockResolvedValue({
    id: 'job-running',
    state: 'running',
    cancel_requested: true,
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

const messageBox = () => screen.getByLabelText('Add a follow-up');

it('stops the run on Escape in the empty message box, once', async () => {
  render(<JobDetail job={job} />);
  const box = messageBox();
  box.focus();

  fireEvent.keyDown(box, { key: 'Escape' });
  fireEvent.keyDown(box, { key: 'Escape' });

  await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledWith('job-running'));
  expect(cancelAgentJob).toHaveBeenCalledTimes(1);
});

it('leaves Escape to the message box while it holds text or an IME composition', () => {
  render(<JobDetail job={job} />);
  const box = messageBox();

  fireEvent.change(box, { target: { value: 'and also' } });
  fireEvent.keyDown(box, { key: 'Escape' });
  fireEvent.change(box, { target: { value: '' } });
  fireEvent.keyDown(box, { key: 'Escape', isComposing: true });
  fireEvent.keyDown(box, { key: 'Escape', keyCode: 229 });

  expect(cancelAgentJob).not.toHaveBeenCalled();
});

it('leaves Escape to the message box while it holds a pasted image and no text', async () => {
  vi.mocked(uploadAttachment).mockResolvedValue({
    id: 7,
    path: 'pasted-image.png',
    size_bytes: 6,
    content_type: 'image/png',
  });
  render(<JobDetail job={job} />);
  const box = messageBox();
  box.focus();

  fireEvent.paste(box, {
    clipboardData: {
      items: [],
      files: [new File(['pixels'], 'image.png', { type: 'image/png' })],
    },
  });
  const [, path] = vi.mocked(uploadAttachment).mock.calls[0];
  const remove = await screen.findByRole('button', { name: `Remove ${path!}` });
  expect(box).toHaveValue('');
  fireEvent.keyDown(box, { key: 'Escape' });
  expect(cancelAgentJob).not.toHaveBeenCalled();

  // With the image removed the box is empty again, and Escape stops the run.
  fireEvent.click(remove);
  fireEvent.keyDown(box, { key: 'Escape' });
  await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledWith('job-running'));
});

it('does not stop the run on an Escape a layer above it claimed, such as a turn preview', () => {
  // The turn rail claims Escape on the document while its preview shows.
  const claim = (event: KeyboardEvent) => {
    if (event.key === 'Escape') event.preventDefault();
  };
  document.addEventListener('keydown', claim);
  try {
    render(<JobDetail job={job} />);
    fireEvent.keyDown(messageBox(), { key: 'Escape' });
  } finally {
    document.removeEventListener('keydown', claim);
  }

  expect(cancelAgentJob).not.toHaveBeenCalled();
});

it('closes the step inspector before an Escape in the empty message box stops the run', async () => {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  );
  vi.mocked(getAgentAttemptTelemetry).mockResolvedValue({
    attempt_id: 1,
    attempt_no: 1,
    continuity_mode: null,
    context_status: null,
    duration_ms: null,
    resources: null,
  });
  const step: AgentEvent = {
    kind: 'tool_use',
    tool: 'Bash',
    id: 't1',
    detail: 'pytest -q',
    input: { command: 'pytest -q' },
    output: ['2 passed'],
    resultState: 'received',
    attemptNo: 1,
    sourceEventId: 42,
  };
  const stored = [
    {
      id: 42,
      job_id: 'job-running',
      turn_no: 1,
      attempt_id: 1,
      seq: 1,
      event_type: 'tool_use',
      payload: { id: 't1', name: 'Bash', input: { command: 'pytest -q' } },
      created_at: null,
    },
    {
      id: 43,
      job_id: 'job-running',
      turn_no: 1,
      attempt_id: 1,
      seq: 2,
      event_type: 'tool_result',
      payload: { tool_use_id: 't1', content: '2 passed', is_error: false },
      created_at: null,
    },
  ];
  render(<JobDetail job={{ ...job, events: [step] }} events={stored} />);
  fireEvent.click(screen.getByRole('button', { name: 'Inspect Bash: pytest -q' }));
  await screen.findByRole('region', { name: 'Step details' });

  fireEvent.keyDown(messageBox(), { key: 'Escape' });
  await waitFor(() =>
    expect(screen.queryByRole('region', { name: 'Step details' })).not.toBeInTheDocument(),
  );
  expect(cancelAgentJob).not.toHaveBeenCalled();

  fireEvent.keyDown(messageBox(), { key: 'Escape' });
  await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledWith('job-running'));
});

it('reads as stopping from the server, after a reload, until the turn has ended', () => {
  const view = render(<JobDetail job={{ ...job, cancelRequested: true }} />);

  // Held rather than disabled, so it keeps focus; a press does nothing.
  const stopping = screen.getByRole('button', { name: 'Stopping…' });
  expect(stopping).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(stopping);
  fireEvent.keyDown(stopping, { key: 'Escape' });
  fireEvent.keyDown(messageBox(), { key: 'Escape' });
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(cancelAgentJob).not.toHaveBeenCalled();

  view.rerender(<JobDetail job={{ ...job, state: 'cancelled', cancelRequested: true }} />);
  expect(screen.queryByRole('button', { name: 'Stopping…' })).not.toBeInTheDocument();
  expect(screen.getByText('Run stopped')).toBeInTheDocument();
  expect(messageBox()).toBeEnabled();
});
