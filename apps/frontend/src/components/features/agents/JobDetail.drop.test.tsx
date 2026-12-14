// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { terminalListing } from '@/test/terminals';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { uploadAttachment } from '@/lib/api/attachments';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

// A drop onto the follow-up box that leaves something out says so: reading one
// skips a file the browser cannot read and anything nested too deep, and the
// box used to attach the rest without a word.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/ajob_drop',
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

vi.mock('@/lib/api/attachments', () => ({
  uploadAttachment: vi.fn(),
  deleteAttachment: vi.fn().mockResolvedValue(undefined),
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
    latest_job_id: 'ajob_drop',
    latest_turn_no: 1,
    latest_job_state: 'running',
  })),
}));

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue([]) }));

const RUNNING: AgentJob = {
  id: 'ajob_drop',
  threadId: 'ajob_drop',
  turnNo: 1,
  title: 'Write the schema notes',
  prompt: 'Write the schema notes',
  state: 'running',
  conversationState: 'running',
  repo: 'owner/repository',
  baseRef: 'dev',
  baseSha: 'abcdef1',
  branch: 'agent/ajob_drop',
  runtime: 'claude-code',
  model: 'qwen-test',
  modelConnectionId: TEST_CONNECTION,
  sandbox: 'container',
  attempts: [{ no: 1, status: 'live' }],
  currentAttemptNo: 1,
  events: [],
  diffFiles: [],
  diffStat: { add: 0, del: 0 },
  gates: [],
};

function droppedFile(fullPath: string) {
  const name = fullPath.split('/').pop()!;
  return {
    isFile: true,
    isDirectory: false,
    fullPath,
    file: (ok: (file: File) => void) => ok(new File(['data'], name)),
    createReader: () => ({ readEntries: (ok: (entries: never[]) => void) => ok([]) }),
  };
}

/** A folder the browser cannot list, such as one the reader has no access to. */
function unreadableFolder(fullPath: string) {
  return {
    ...droppedFile(fullPath),
    isFile: false,
    isDirectory: true,
    createReader: () => ({
      readEntries: (_ok: unknown, fail: (error: unknown) => void) => fail(new Error('denied')),
    }),
  };
}

async function drop(...entries: unknown[]) {
  const box = screen.getByLabelText('Add a follow-up');
  await act(async () => {
    fireEvent.drop(box.closest('form')!, {
      dataTransfer: {
        types: ['Files'],
        items: entries.map((entry) => ({ kind: 'file', webkitGetAsEntry: () => entry })),
        files: [],
      },
    });
  });
}

beforeEach(() => {
  vi.mocked(uploadAttachment).mockImplementation(async (_file, path) => ({
    id: 12,
    path: path!,
    size_bytes: 4,
    content_type: 'text/plain',
  }));
});

afterEach(() => {
  cleanup();
  vi.mocked(uploadAttachment).mockReset();
  localStorage.clear();
});

describe('a drop onto the follow-up box', () => {
  it('attaches what it can read and says how many items it left out, and why', async () => {
    render(<JobDetail job={RUNNING} />);
    await drop(droppedFile('/notes.md'), unreadableFolder('/private'));

    expect(
      await screen.findByText('1 dropped item was not attached: it could not be read.'),
    ).toHaveAttribute('role', 'alert');
    await waitFor(() => expect(uploadAttachment).toHaveBeenCalledTimes(1));
    expect(vi.mocked(uploadAttachment).mock.calls[0]![1]).toBe('notes.md');
  });

  it('says nothing when it attaches everything it was given', async () => {
    render(<JobDetail job={RUNNING} />);
    await drop(droppedFile('/notes.md'));

    await waitFor(() => expect(uploadAttachment).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(/not attached/)).not.toBeInTheDocument();
  });
});
