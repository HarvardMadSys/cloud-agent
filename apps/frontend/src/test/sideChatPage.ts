import { createEvent, fireEvent, screen, waitFor } from '@testing-library/react';
import { expect, vi } from 'vitest';

import {
  cancelAgentJob,
  forkAgentJob,
  getAgentJob,
  getAgentJobGit,
  getAgentJobGitMetadata,
  getAgentJobThread,
  readTrajectoryPage,
  streamTurn,
  type AgentJobApi,
} from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { deleteAttachment, uploadAttachment } from '@/lib/api/attachments';
import {
  getThreadQueue,
  submitThreadMessage,
  type PendingMessageApi,
} from '@/lib/api/pendingMessages';
import { listThreadQuestions } from '@/lib/api/questions';
import { toDisplayJob } from '@/components/features/agents/adapt/jobAdapter';
import { installSideChatLocks } from '@/components/features/agents/conversation/sideChatTestSupport';
import type { SideChatTab } from '@/components/features/agents/workspace/useWorkspaceTabs';
import { jobRow, threadFields } from './agentJobs';
import { agentConfig, offering, TEST_CONNECTION } from './connectionConfig';
import { stopAnswer } from './stopAnswer';
import { gitStatus } from './workspace';

// The API around a side chat, for tests that render `SideChat`. Import this module before it.

vi.mock('@/lib/api/attachments', () => ({
  uploadAttachment: vi.fn(),
  deleteAttachment: vi.fn(),
}));

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn(),
  answerThreadQuestion: vi.fn(),
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
  forkAgentJob: vi.fn(),
  getAgentJob: vi.fn(),
  getAgentJobGit: vi.fn(),
  getAgentJobGitMetadata: vi.fn(),
  getAgentJobThread: vi.fn(),
  readTrajectoryPage: vi.fn(),
  streamTurn: vi.fn(),
}));
vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  submitThreadMessage: vi.fn(),
  getThreadQueue: vi.fn(),
}));

export const anchor = jobRow({
  id: 'main-2',
  thread_id: 'main',
  sandbox_id: 'shared',
  workspace_shared: true,
  native_state: 'ready',
  native_fork_available: true,
  state: 'succeeded',
  conversation_state: 'idle',
  repo: 'owner/project',
  runtime: 'codex',
  model: 'model-a',
  model_connection_id: TEST_CONNECTION,
  task_prompt: 'Inherited question',
  title: 'Main task',
  title_source: 'manual',
  turn_no: 2,
  revision: 1,
  thread_revision: 1,
  current_attempt_id: null,
  detail: null,
});
export const copied: AgentJobApi = {
  ...anchor,
  id: 'side-copy',
  thread_id: 'side',
  fork_anchor_job_id: 'main-2',
  forked_from_job_id: 'main-2',
};
export const next: AgentJobApi = {
  ...copied,
  id: 'side-3',
  turn_no: 3,
  forked_from_job_id: null,
  task_prompt: 'Why keep the files?',
  state: 'running',
  conversation_state: 'running',
  current_attempt_id: 12,
};
export const config = agentConfig({ ...offering(['model-a', 'model-b']) });
/** What the server holds of the side chat: its turns, their attempts (newest first), its queue. */
export const page = {
  jobs: [] as AgentJobApi[],
  attempts: [] as AttemptLog[],
  waiting: [] as PendingMessageApi[],
};
export const userId = 'side-test-user';
/** The tab a test's side chat opens in, where the test names none of its own. */
export const sideTab: SideChatTab = { id: 'side-chat-1', number: 1 };

/** Before each test: a finished task beside a side chat that has sent nothing. */
export function openPage() {
  vi.resetAllMocks();
  vi.mocked(uploadAttachment).mockImplementation(async () => ({ id: 42 }));
  vi.mocked(deleteAttachment).mockResolvedValue(undefined);
  vi.mocked(listThreadQuestions).mockResolvedValue({
    questions: [],
    job_id: 'side-3',
    attempt_id: 12,
  });
  sessionStorage.clear();
  localStorage.clear();
  installSideChatLocks();
  page.jobs = [copied];
  page.attempts = [];
  page.waiting = [];
  vi.mocked(forkAgentJob).mockResolvedValue(copied);
  vi.mocked(getAgentJob).mockImplementation(async (id) => {
    const job = id === anchor.id ? anchor : page.jobs.find((job) => job.id === id);
    if (!job) throw new Error(`Unknown fixture job ${id}`);
    return job;
  });
  vi.mocked(getAgentJobThread).mockImplementation(async () => ({
    ...threadFields('side'),
    jobs: [...page.jobs],
    messages: [
      { id: 1, role: 'user', content: 'Inherited question', job_id: copied.id, created_at: null },
      {
        id: 2,
        role: 'assistant',
        content: 'Inherited answer',
        job_id: copied.id,
        created_at: null,
      },
    ],
  }));
  vi.mocked(readTrajectoryPage).mockImplementation(async () => ({
    attempts: page.attempts,
    next: null,
  }));
  vi.mocked(getAgentJobGit).mockResolvedValue({ available: false } as Awaited<
    ReturnType<typeof getAgentJobGit>
  >);
  vi.mocked(getAgentJobGitMetadata).mockResolvedValue(gitStatus({ available: false }));
  vi.mocked(streamTurn).mockReturnValue(new Promise(() => undefined));
  vi.mocked(submitThreadMessage).mockImplementation(async (threadId, body) => {
    const live = page.jobs.some(
      (job) => job.thread_id === threadId && (job.state === 'running' || job.state === 'queued'),
    );
    if (live) {
      const pending: PendingMessageApi = {
        id: `apmsg-${page.waiting.length + 1}`,
        thread_id: threadId,
        position: page.waiting.length + 1,
        state: 'queued',
        revision: 1,
        prompt: body.prompt,
      };
      page.waiting.push(pending);
      return { pending, job: null };
    }
    const created = { ...next, task_prompt: body.prompt, model: body.model ?? next.model };
    page.jobs.push(created);
    return { pending: null, job: created };
  });
  vi.mocked(getThreadQueue).mockImplementation(async (threadId) => ({
    thread_id: threadId,
    pending_messages: page.waiting.filter((row) => row.thread_id === threadId),
    queue_paused_reason: null,
    latest_job_id: page.jobs.at(-1)?.id ?? null,
    latest_turn_no: page.jobs.at(-1)?.turn_no ?? null,
    latest_job_state: page.jobs.at(-1)?.state ?? null,
    mid_turn_input_supported: false,
  }));
  vi.mocked(cancelAgentJob).mockImplementation(async (id) => {
    page.jobs = page.jobs.map((job) =>
      job.id === id
        ? { ...job, state: 'cancelled', conversation_state: 'failed', native_state: 'lost' }
        : job,
    );
    return stopAnswer(id);
  });
}

export function props(active = true) {
  return {
    sourceJob: toDisplayJob(anchor),
    sourceJobs: [anchor],
    userId,
    config,
    active,
    tab: sideTab,
  };
}
export async function ready() {
  await waitFor(() =>
    expect(getAgentJobThread).toHaveBeenCalledWith('side-copy', { anchor: true }),
  );
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  fireEvent.change(screen.getByRole('textbox', { name: 'Message side chat' }), {
    target: { value: 'Why keep the files?' },
  });
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Send side chat message' })).toBeEnabled(),
  );
}
export async function send() {
  await ready();
  fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
  await screen.findByRole('button', { name: 'Stop side chat' });
}

export function pasteImage() {
  const image = new File(['image bytes'], 'image.png', { type: 'image/png' });
  const event = createEvent.paste(screen.getByRole('textbox', { name: 'Message side chat' }), {
    clipboardData: {
      items: [{ kind: 'file', type: image.type, getAsFile: () => image }],
      files: [image],
    },
  });
  fireEvent(screen.getByRole('textbox', { name: 'Message side chat' }), event);
  return event;
}
