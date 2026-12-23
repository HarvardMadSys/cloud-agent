// @vitest-environment jsdom
import { navigation, pageConfig, threadQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import { storedOnClock } from '@/test/storedEvents';
import { offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { soleTurnConversationState } from '@/test/conversationState';
import { invocationPage, mcpInvocation } from '@/test/mcp';
import '@testing-library/jest-dom/vitest';

import {
  act,
  cleanup,
  createEvent,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  cancelAgentJob,
  getAgentAttemptTelemetry,
  getAgentTrajectoryTimings,
  forkAgentJob,
  clearAgentGoal,
  getAgentGoal,
  getAgentJob,
  getAgentJobThread,
  listAllAgentThreadEvents,
  getAgentConfig,
  getAgentJobFiles,
  getAgentJobGit,
  getAgentJobUsage,
  listAgentConversations,
  listAgentTerminals,
  pauseAgentGoal,
  setAgentGoal,
  restoreAgentJob,
  renameAgentJob,
  pinAgentJob,
  unpinAgentJob,
  type AgentJobApi,
  type AgentJobFilesApi,
  type AgentJobUsageApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import {
  decideMcpInvocation,
  getMcpThreadBindings,
  listMcpInvocations,
  updateMcpThreadBinding,
  type McpBindingApi,
} from '@/lib/api/mcp';
import { deleteAttachment, uploadAttachment } from '@/lib/api/attachments';
import {
  getThreadQueue,
  sendPendingMessageNow,
  submitThreadMessage,
  type PendingMessageApi,
  type ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';

import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { useKeyboardShortcuts } from '@/components/features/settings/keyboardShortcutPreferences';
import { DEFAULT_KEYBOARD_SHORTCUTS } from '@/lib/keyboardShortcuts';
import { onPlatform } from '@/lib/platformTestSupport';
import { listThreadQuestions } from '@/lib/api/questions';
import { jobRow, RUNNING_JOB } from '@/test/agentJobs';

import { installSideChatLocks } from './conversation/sideChatTestSupport';
import { FirstRunProvider } from './firstRun';
import { receiveHint } from './agentPush';
import { transcriptPresentationDefaultKey } from './conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';
import { WORKSPACE_WIDTH_STORAGE_KEY } from './job-detail/useJobDetailPanels';
import { IDLE_QUEUE_POLL_MS } from './composer/usePendingMessages';
import { watchPullRequestPrompt } from './conversation/watchPullRequest';
import type { AgentJob } from './types';
import { listSkills } from '@/lib/api/skills';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { deferred } from '@/test/deferred';

/** Keeps Standard, which draws each step of a finished run; Compact, the default, folds them. */
const READER = 'reader';
const showStandardActivity = () =>
  localStorage.setItem(transcriptPresentationDefaultKey(READER), 'standard');

function emptyQueue(
  threadId: string,
  latestJobId: string | null = null,
  latestJobState: string | null = latestJobId ? 'succeeded' : null,
) {
  return threadQueue({
    thread_id: threadId,
    latest_job_id: latestJobId,
    latest_job_state: latestJobState,
  });
}

const AGENT_CONFIG = pageConfig(offering(['qwen-test', 'glm-test']));

function makeJob(overrides: Partial<AgentJob> = {}): AgentJob {
  return displayJob({
    prompt: 'Current task\nwith all of its detail.',
    state: 'running',
    events: [
      { kind: 'lifecycle', text: 'started', attemptNo: 1 },
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'pytest -q',
        output: ['2 passed'],
        attemptNo: 1,
      },
      { kind: 'message', text: 'I found the **cause**.', attemptNo: 1 },
    ],
    diffFiles: ['src/example.ts'],
    diffFileDetails: [
      {
        path: 'src/example.ts',
        add: 1,
        del: 0,
        lines: [{ marker: 'add', text: '+fixed' }],
      },
    ],
    ...overrides,
  });
}

function laterTurn(overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return {
    ...RUNNING_JOB,
    id: 'ajob_later',
    thread_id: 'ajob_1',
    parent_job_id: 'ajob_1',
    repo: 'owner/repository',
    base_sha: 'abcdef1',
    current_attempt_id: null,
    turn_no: 2,
    state: 'succeeded',
    conversation_state: soleTurnConversationState(overrides.state ?? 'succeeded'),
    task_prompt: 'Later',
    model: 'qwen-test',
    model_connection_id: TEST_CONNECTION,
    ...overrides,
  };
}

function openWorkspace() {
  fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
}

function addSideChat() {
  fireEvent.click(screen.getByRole('button', { name: 'New side chat' }));
  return screen.getByRole('tabpanel', { name: /^Side chat/ }).dataset.sideChatId!;
}

function sideChatFixture() {
  installSideChatLocks();
  const source = jobRow({
    id: 'tabs-main',
    thread_id: 'tabs-main-thread',
    sandbox_id: 'tabs-group',
    workspace_shared: true,
    native_state: 'ready',
    native_fork_available: true,
    turn_no: 1,
    revision: 1,
    thread_revision: 1,
    state: 'succeeded',
    conversation_state: 'idle',
    task_prompt: 'Main',
    runtime: 'codex',
    model: 'qwen-test',
    model_connection_id: TEST_CONNECTION,
    repo: 'owner/repository',
    current_attempt_id: null,
  });
  const jobs = new Map([[source.id, source]]);
  let forks = 0;
  vi.mocked(getAgentJob).mockImplementation(async (id) => jobs.get(id)!);
  vi.mocked(getAgentJobThread).mockImplementation(async (id) => {
    const job = jobs.get(id)!;
    return {
      thread_id: job.thread_id!,
      jobs: [...jobs.values()].filter((row) => row.thread_id === job.thread_id),
      messages: [],
    };
  });
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
  vi.mocked(forkAgentJob).mockImplementation(async (id) => {
    const child = {
      ...jobs.get(id)!,
      id: `tabs-child-${++forks}`,
      thread_id: `tabs-thread-${forks}`,
      forked_from_job_id: id,
      fork_anchor_job_id: id,
    };
    jobs.set(child.id, child);
    return child;
  });
  vi.mocked(submitThreadMessage).mockImplementation(async (threadId, body) => {
    const latest = [...jobs.values()].filter((row) => row.thread_id === threadId).at(-1)!;
    const child = {
      ...latest,
      id: `${latest.id}-next`,
      turn_no: 2,
      forked_from_job_id: null,
      task_prompt: body.prompt,
    };
    jobs.set(child.id, child);
    return { pending: null, job: child };
  });
  return {
    source,
    jobs,
    job: makeJob({
      id: source.id,
      threadId: source.thread_id!,
      sandboxId: source.sandbox_id!,
      workspaceShared: true,
      state: 'done',
    }),
    userId: 'tabs-owner',
  };
}

function measuredUsage(): AgentJobUsageApi {
  return {
    runtime: {
      input_tokens: 1200,
      output_tokens: 80,
      cache_read_tokens: null,
      normalized_input_tokens: 1200,
    },
  };
}
const PROVIDED = /a model this deployment provides/;

const HISTORY = [
  { id: 1, role: 'user' as const, content: 'Earlier question', jobId: 'ajob_0' },
  {
    id: 2,
    role: 'assistant' as const,
    content: 'Earlier answer',
    jobId: 'ajob_0',
  },
];
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(
    new APIError('UNKNOWN_ERROR', 'Not found', 405),
  );
  vi.mocked(listMcpInvocations).mockResolvedValue(invocationPage());
  vi.mocked(getThreadQueue).mockImplementation(async (threadId) => emptyQueue(threadId, 'ajob_1'));
  vi.mocked(getAgentConfig).mockResolvedValue(AGENT_CONFIG);
  vi.mocked(getAgentJobGit).mockResolvedValue({
    available: false,
    branch: '',
    changes: [],
    patch: '',
    commits: [],
  });
  sessionStorage.clear();
  localStorage.clear();
  window.history.replaceState(null, '', '/ajob_1');
});

afterEach(() => cleanup());

describe('JobDetail', () => {
  it('opens the latest live question while an older completed turn is being viewed', async () => {
    const job = makeJob({ state: 'done', threadId: 'thread-questions', currentAttemptId: 1 });
    const latest = jobRow({
      id: 'newer-live-job',
      thread_id: 'thread-questions',
      turn_no: 2,
      state: 'running',
      current_attempt_id: 2,
      cancel_requested: false,
      native_state: 'ready',
      task_prompt: 'Next task',
    });
    vi.mocked(listThreadQuestions).mockResolvedValue({
      job_id: latest.id,
      attempt_id: 2,
      questions: [
        {
          request_id: 'latest-question',
          questions: [
            {
              id: 'latest-choice',
              header: '',
              question: 'Ready to continue?',
              multiple: false,
              allow_custom: true,
              options: [],
            },
          ],
        },
      ],
    });
    const { rerender } = render(<JobDetail job={job} threadJobs={[latest]} />);
    expect(
      await screen.findByRole('dialog', { name: 'The agent has a question' }),
    ).toHaveTextContent('Ready to continue?');
    rerender(<JobDetail job={job} threadJobs={[{ ...latest, state: 'succeeded' }]} />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('opens the active turn question and removes it when that turn settles', async () => {
    const job = makeJob({ threadId: 'thread-questions', currentAttemptId: 1 });
    vi.mocked(listThreadQuestions).mockResolvedValue({
      job_id: job.id,
      attempt_id: 1,
      questions: [
        {
          request_id: 'main-question',
          questions: [
            {
              id: 'main-choice',
              header: 'Choice',
              question: 'Which change should we make?',
              multiple: false,
              allow_custom: true,
              options: [],
            },
          ],
        },
      ],
    });
    const { rerender } = render(<JobDetail job={job} />);
    expect(
      await screen.findByRole('dialog', { name: 'The agent has a question' }),
    ).toBeInTheDocument();
    expect(listThreadQuestions).toHaveBeenCalledWith('thread-questions', expect.any(AbortSignal));
    const field = screen.getByRole('textbox', { name: 'Your answer' });
    fireEvent.change(field, { target: { value: 'Keep the current behavior.' } });
    fireEvent.keyDown(field, { key: 'j', ctrlKey: true });
    expect(screen.getByRole('button', { name: 'Open workspace' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(field).toHaveValue('Keep the current behavior.');
    rerender(<JobDetail job={{ ...job, state: 'done' }} />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('creates independent side chats, preserves drafts and sends to the selected child', async () => {
    const { source, job, userId } = sideChatFixture();
    const props = { job, userId, threadJobs: [source] };
    const view = render(<JobDetail {...props} />);
    openWorkspace();
    expect(screen.queryByRole('tab', { name: /Side chat/ })).not.toBeInTheDocument();
    addSideChat();
    // The first test to load the split SideChat panel, slow on a busy CI worker.
    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledTimes(1), { timeout: 5_000 });
    fireEvent.change(screen.getByRole('textbox', { name: 'Message side chat' }), {
      target: { value: 'First draft' },
    });
    addSideChat();
    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledTimes(2), { timeout: 5_000 });
    expect(screen.getByRole('tab', { name: 'Side chat 2' })).toHaveFocus();
    expect(screen.getByRole('textbox', { name: 'Message side chat' })).toHaveValue('');
    fireEvent.change(screen.getByRole('textbox', { name: 'Message side chat' }), {
      target: { value: 'Second draft' },
    });
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Send side chat message' })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('tabs-thread-2', { prompt: 'Second draft' }),
    );
    fireEvent.click(screen.getByRole('tab', { name: 'Side chat' }));
    expect(screen.getByRole('textbox', { name: 'Message side chat' })).toHaveValue('First draft');
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Send side chat message' })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('tabs-thread-1', { prompt: 'First draft' }),
    );
    expect(new Set(vi.mocked(forkAgentJob).mock.calls.map((call) => call[1]?.requestId)).size).toBe(
      2,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Close Side chat 2' }));
    expect(screen.getByRole('tab', { name: 'Side chat' })).toHaveAttribute('aria-selected', 'true');
    view.unmount();
    render(<JobDetail {...props} />);
    openWorkspace();
    expect(screen.queryByRole('tab', { name: 'Side chat 2' })).not.toBeInTheDocument();
    await waitFor(() => expect(getAgentJobThread).toHaveBeenCalledWith('tabs-child-1-next'));
    expect(forkAgentJob).toHaveBeenCalledTimes(2);
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it('starts a code review in a child tab for the displayed turn and reuses that review', async () => {
    const { source, job, userId, jobs } = sideChatFixture();
    const prUrl = 'https://github.com/owner/repository/pull/7';
    const reviewed = {
      ...job,
      nativeState: 'ready' as const,
      nativeForkAvailable: true,
      baseRef: 'original-base',
      baseSha: 'original-base-sha',
      branch: 'agent/original-change',
      prUrl,
    };
    const later = {
      ...source,
      id: 'tabs-later-main',
      turn_no: 2,
      base_ref: 'later-base',
      base_sha: 'later-base-sha',
      published_branch: 'agent/later-change',
      published_pr_url: 'https://github.com/owner/repository/pull/8',
    };
    jobs.set(later.id, later);
    render(<JobDetail job={reviewed} userId={userId} threadJobs={[source, later]} />);

    const review = screen.getByRole('button', { name: 'Review' });
    expect(review).toBeEnabled();
    expect(review.parentElement).toContainElement(screen.getByRole('link', { name: 'Open PR' }));
    fireEvent.click(review);

    const tab = await screen.findByRole('tab', { name: 'Review' });
    expect(tab).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(1));
    expect(forkAgentJob).toHaveBeenCalledExactlyOnceWith(
      source.id,
      expect.objectContaining({ requestId: expect.any(String) }),
    );
    const [threadId, body, options] = vi.mocked(submitThreadMessage).mock.calls[0];
    expect(threadId).toBe('tabs-thread-1');
    expect(body.prompt).toMatch(/review/i);
    expect(body.prompt).toMatch(/read.only/i);
    expect(body.prompt).toContain(reviewed.baseRef);
    expect(body.prompt).toContain(reviewed.baseSha);
    expect(body.prompt).toContain(reviewed.branch);
    expect(body.prompt).toContain(prUrl);
    expect(body.prompt).toMatch(/Review with local Git/);
    expect(body.prompt).toMatch(/Do not fetch the pull request from GitHub/);
    expect(body.prompt).not.toMatch(/no Git remote|GitHub credentials/);
    expect(body.prompt).toContain(`git diff ${reviewed.baseSha}`);
    expect(body.prompt).not.toContain(later.base_sha);
    expect(body.skill_ids).toEqual([]);
    expect(options).toEqual(expect.objectContaining({ requestId: expect.any(String) }));
    expect(navigation.push).not.toHaveBeenCalled();

    const childReads = vi.mocked(getAgentJobThread).mock.calls.length;
    fireEvent.click(screen.getByRole('tab', { name: /^Git/ }));
    fireEvent.click(review);
    expect(tab).toHaveAttribute('aria-selected', 'true');
    await waitFor(() =>
      expect(vi.mocked(getAgentJobThread).mock.calls.length).toBeGreaterThan(childReads),
    );
    expect(forkAgentJob).toHaveBeenCalledTimes(1);
    expect(submitThreadMessage).toHaveBeenCalledTimes(1);
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it('reviews a later turn against the original PR baseline while forking the displayed turn', async () => {
    const { source, job, userId, jobs } = sideChatFixture();
    const selected = { ...source, turn_no: 2, base_sha: 'previous-published-pr-commit' };
    const first = {
      ...source,
      id: 'tabs-original-turn',
      turn_no: 1,
      base_sha: 'original-pr-base-sha',
    };
    jobs.set(selected.id, selected);
    jobs.set(first.id, first);
    render(
      <JobDetail
        job={{
          ...job,
          turnNo: 2,
          nativeState: 'ready',
          nativeForkAvailable: true,
          baseSha: selected.base_sha,
          prUrl: 'https://github.com/owner/repository/pull/7',
        }}
        userId={userId}
        threadJobs={[first, selected]}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(1));
    expect(forkAgentJob).toHaveBeenCalledExactlyOnceWith(
      selected.id,
      expect.objectContaining({ requestId: expect.any(String) }),
    );
    const [threadId, body] = vi.mocked(submitThreadMessage).mock.calls[0];
    expect(threadId).toBe('tabs-thread-1');
    expect(body.prompt).toContain(first.base_sha);
    expect(body.prompt).not.toContain(selected.base_sha);
    expect(navigation.push).not.toHaveBeenCalled();
  });

  it('starts code review beside the pull request link in the Git workspace', async () => {
    const { source, job, userId } = sideChatFixture();
    const prUrl = 'https://github.com/owner/repository/pull/7';
    render(
      <JobDetail
        job={{ ...job, nativeState: 'ready', nativeForkAvailable: true, prUrl }}
        userId={userId}
        threadJobs={[source]}
      />,
    );
    openWorkspace();
    const git = screen.getByLabelText('Git workspace');
    fireEvent.click(within(git).getByRole('tab', { name: 'review' }));
    const review = within(git).getByRole('button', { name: 'Review' });
    expect(review).toBeEnabled();
    expect(review.parentElement).toContainElement(
      within(git).getByRole('link', { name: 'Open pull request' }),
    );
    fireEvent.click(review);

    expect(await screen.findByRole('tab', { name: 'Review' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(1));
    expect(submitThreadMessage).toHaveBeenCalledWith(
      'tabs-thread-1',
      expect.objectContaining({ prompt: expect.stringContaining(prUrl) }),
      expect.objectContaining({ requestId: expect.any(String) }),
    );
    expect(navigation.push).not.toHaveBeenCalled();
  });

  it.each([
    ['archived', { archivedAt: '2026-09-10T00:00:00Z' }, 'alice', undefined],
    ['lost native context', { nativeState: 'lost' }, 'alice', undefined],
    ['lost attempt context', { contextStatus: 'lost' }, 'alice', undefined],
    ['signed out', {}, undefined, undefined],
    ['queued', { state: 'queued' }, 'alice', undefined],
    ['a later queued turn', { conversationState: 'queued' }, 'alice', 'queued'],
  ] as const)(
    'disables PR watching when the conversation is %s',
    async (_reason, overrides, userId, latestState) => {
      const threadJobs: AgentJobApi[] = [];
      if (latestState) {
        threadJobs.push({
          id: 'ajob_later',
          thread_id: 'original-thread',
          turn_no: 2,
          state: latestState,
          runtime: 'claude-code',
          model: 'qwen-test',
          model_connection_id: TEST_CONNECTION,
        } as AgentJobApi);
      }
      render(
        <JobDetail
          job={makeJob({
            state: 'done',
            threadId: 'original-thread',
            prUrl: 'https://github.com/owner/repository/pull/7',
            ...overrides,
          })}
          userId={userId}
          threadJobs={threadJobs}
        />,
      );
      openWorkspace();
      const git = screen.getByLabelText('Git workspace');
      fireEvent.click(within(git).getByRole('tab', { name: 'review' }));
      const watch = within(git).getByRole('button', { name: 'Watch PR and merge' });
      await act(async () => undefined);
      expect(watch).toBeDisabled();
      fireEvent.click(watch);
      expect(submitThreadMessage).not.toHaveBeenCalled();
      expect(forkAgentJob).not.toHaveBeenCalled();
    },
  );

  it('waits for the initial queue read before offering to watch a PR', async () => {
    const held = deferred<Awaited<ReturnType<typeof getThreadQueue>>>();
    vi.mocked(getThreadQueue).mockReturnValue(held.promise);
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          threadId: 'original-thread',
          prUrl: 'https://github.com/owner/repository/pull/7',
        })}
        userId="alice"
      />,
    );

    const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
    expect(watch).toBeDisabled();
    fireEvent.click(watch);
    expect(submitThreadMessage).not.toHaveBeenCalled();
    await act(async () => held.resolve(emptyQueue('original-thread', 'ajob_1')));
    await waitFor(() => expect(watch).toBeEnabled());
  });

  it.each([
    ['a successful queue read has no latest turn', null],
    ['the latest queue turn state is null', 'ajob_1'],
  ] as const)('keeps PR watching disabled when %s', async (_case, latestJobId) => {
    vi.mocked(getThreadQueue).mockImplementation(async (threadId) =>
      emptyQueue(threadId, latestJobId, null),
    );
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          threadId: 'original-thread',
          prUrl: 'https://github.com/owner/repository/pull/7',
        })}
        userId="alice"
      />,
    );
    await act(async () => undefined);

    const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
    expect(watch).toBeDisabled();
    fireEvent.click(watch);
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('refreshes a changed conversation after refusing the watch without retrying or disturbing the draft', async () => {
    let latestJobId = 'ajob_1';
    let latestJobState = 'succeeded';
    vi.mocked(getThreadQueue).mockImplementation(async (threadId) =>
      emptyQueue(threadId, latestJobId, latestJobState),
    );
    vi.mocked(submitThreadMessage).mockImplementation(async () => {
      latestJobId = 'ajob_newest';
      latestJobState = 'running';
      throw new APIError('conversation_changed', 'The conversation changed before watching', 409);
    });
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          conversationState: 'idle',
          threadId: 'original-thread',
          prUrl: 'https://github.com/owner/repository/pull/7',
        })}
        userId="alice"
      />,
    );
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'Keep this draft for later' } });
    const model = await screen.findByLabelText('Model for this run');
    fireEvent.click(model);
    fireEvent.click(screen.getByRole('option', { name: 'glm-test' }));
    const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
    await waitFor(() => expect(watch).toBeEnabled());
    const initialReads = vi.mocked(getThreadQueue).mock.calls.length;
    fireEvent.click(watch);

    expect(await screen.findByText('The conversation changed before watching')).toBeInTheDocument();
    await waitFor(() =>
      expect(vi.mocked(getThreadQueue).mock.calls.length).toBeGreaterThan(initialReads),
    );
    expect(watch).toBeDisabled();
    expect(box).toHaveValue('Keep this draft for later');
    expect(model).toHaveValue('glm-test');
    expect(screen.queryByRole('region', { name: 'Queued messages' })).not.toBeInTheDocument();
    expect(submitThreadMessage).toHaveBeenCalledTimes(1);
    expect(submitThreadMessage).toHaveBeenCalledWith(
      'original-thread',
      {
        prompt: expect.stringContaining('https://github.com/owner/repository/pull/7'),
        require_idle: true,
        expected_latest_job_id: 'ajob_1',
      },
      { requestId: 'watch-pr:v2:original-thread:ajob_1' },
    );
    expect(forkAgentJob).not.toHaveBeenCalled();
  });

  it('retries an idle conversation queue after initial read failures before enabling PR watching', async () => {
    vi.useFakeTimers();
    try {
      let recovered = false;
      vi.mocked(getThreadQueue).mockImplementation(async (threadId) => {
        if (!recovered) throw new Error('Temporary queue outage');
        return emptyQueue(threadId, 'ajob_1');
      });
      render(
        <JobDetail
          job={makeJob({
            state: 'done',
            conversationState: 'idle',
            threadId: 'original-thread',
            prUrl: 'https://github.com/owner/repository/pull/7',
          })}
          userId="alice"
        />,
      );
      await act(async () => undefined);

      const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
      const initialReads = vi.mocked(getThreadQueue).mock.calls.length;
      expect(initialReads).toBeGreaterThan(0);
      expect(watch).toBeDisabled();
      fireEvent.click(watch);
      expect(submitThreadMessage).not.toHaveBeenCalled();

      recovered = true;
      await act(async () => vi.advanceTimersByTimeAsync(IDLE_QUEUE_POLL_MS));
      expect(vi.mocked(getThreadQueue).mock.calls.length).toBeGreaterThan(initialReads);
      expect(watch).toBeEnabled();
      const verifiedReads = vi.mocked(getThreadQueue).mock.calls.length;
      await act(async () => vi.advanceTimersByTimeAsync(IDLE_QUEUE_POLL_MS));
      expect(getThreadQueue).toHaveBeenCalledTimes(verifiedReads);
    } finally {
      cleanup();
      vi.useRealTimers();
    }
  });

  it('polls a historical conversation while the latest queue turn is running until it settles', async () => {
    vi.useFakeTimers();
    try {
      let latestJobState: string = 'running';
      vi.mocked(getThreadQueue).mockImplementation(async (threadId) =>
        emptyQueue(threadId, 'ajob_latest', latestJobState),
      );
      render(
        <JobDetail
          job={makeJob({
            state: 'done',
            conversationState: 'idle',
            threadId: 'original-thread',
            prUrl: 'https://github.com/owner/repository/pull/7',
          })}
          userId="alice"
        />,
      );
      await act(async () => undefined);

      const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
      expect(watch).toBeDisabled();
      const initialReads = vi.mocked(getThreadQueue).mock.calls.length;
      latestJobState = 'succeeded';
      await act(async () => vi.advanceTimersByTimeAsync(IDLE_QUEUE_POLL_MS));

      expect(vi.mocked(getThreadQueue).mock.calls.length).toBeGreaterThan(initialReads);
      expect(watch).toBeEnabled();
      expect(submitThreadMessage).not.toHaveBeenCalled();
      const verifiedReads = vi.mocked(getThreadQueue).mock.calls.length;
      await act(async () => vi.advanceTimersByTimeAsync(IDLE_QUEUE_POLL_MS));
      expect(getThreadQueue).toHaveBeenCalledTimes(verifiedReads);
    } finally {
      cleanup();
      vi.useRealTimers();
    }
  });

  it('keeps PR watching disabled while an unrelated queued message waits in a paused queue', async () => {
    let messages: PendingMessageApi[] = [
      {
        id: 'apmsg_unrelated',
        thread_id: 'original-thread',
        position: 1,
        state: 'queued',
        revision: 1,
        prompt: 'Update the documentation next',
      },
    ];
    vi.mocked(getThreadQueue).mockImplementation(async (threadId) => ({
      ...emptyQueue(threadId, 'ajob_1'),
      pending_messages: messages,
      queue_paused_reason: messages.length ? 'stopped' : null,
    }));
    vi.mocked(submitThreadMessage).mockResolvedValue({
      pending: null,
      job: { id: 'ajob_watch' },
    } as never);
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          threadId: 'original-thread',
          prUrl: 'https://github.com/owner/repository/pull/7',
        })}
        userId="alice"
      />,
    );

    const queue = await screen.findByRole('region', { name: 'Queued messages' });
    expect(within(queue).getByText('Update the documentation next')).toBeInTheDocument();
    const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
    expect(watch).toBeDisabled();
    fireEvent.click(watch);
    expect(submitThreadMessage).not.toHaveBeenCalled();

    messages = [];
    receiveHint('queue', 'original-thread');
    await waitFor(() => expect(watch).toBeEnabled());
    expect(screen.queryByRole('region', { name: 'Queued messages' })).not.toBeInTheDocument();
    fireEvent.click(watch);
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith(
        'original-thread',
        {
          prompt: expect.stringContaining('https://github.com/owner/repository/pull/7'),
          require_idle: true,
          expected_latest_job_id: 'ajob_1',
        },
        { requestId: 'watch-pr:v2:original-thread:ajob_1' },
      ),
    );
  });

  it('does not resubmit a matching watch already waiting in the thread queue', async () => {
    const job = makeJob({
      state: 'done',
      threadId: 'original-thread',
      prUrl: 'https://github.com/owner/repository/pull/7',
    });
    vi.mocked(getThreadQueue).mockImplementation(async (threadId) => ({
      ...emptyQueue(threadId, 'ajob_1'),
      pending_messages: [
        {
          id: 'apmsg_existing_watch',
          thread_id: threadId,
          position: 1,
          state: 'queued',
          revision: 1,
          prompt: watchPullRequestPrompt(job),
        },
      ],
    }));
    render(<JobDetail job={job} userId="alice" />);

    await screen.findByRole('region', { name: 'Queued messages' });
    const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
    expect(watch).toBeDisabled();
    fireEvent.click(watch);
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('keeps the draft and its controls through a failed PR watch and a successful retry', async () => {
    const prUrl = 'https://github.com/owner/repository/pull/7';
    vi.mocked(listSkills).mockResolvedValue([
      {
        id: 7,
        name: 'Review',
        description: 'Review changes',
        revision: 2,
        source: 'created',
        source_url: null,
        source_revision: null,
        default_enabled: true,
        created_at: '',
      },
    ]);
    vi.mocked(uploadAttachment).mockResolvedValue({
      id: 42,
    });
    vi.mocked(submitThreadMessage)
      .mockRejectedValueOnce(new Error('Could not start watching'))
      .mockResolvedValueOnce({ pending: null, job: { id: 'ajob_watch' } } as never)
      .mockResolvedValue({ pending: null, job: { id: 'ajob_draft' } } as never);
    const job = makeJob({
      state: 'done',
      threadId: 'original-thread',
      prUrl,
      skills: [{ id: 7, name: 'Review', description: 'Review changes', revision: 1 }],
    });
    const { container, rerender } = render(<JobDetail job={job} userId="alice" />);
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'Use this spec next' } });
    const model = await screen.findByLabelText('Model for this run');
    fireEvent.click(model);
    fireEvent.click(screen.getByRole('option', { name: 'glm-test' }));
    fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
    fireEvent.click(screen.getByRole('menuitem', { name: /Skills\s*1/ }));
    fireEvent.click(await screen.findByRole('switch'));
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    const file = new File(['requirements'], 'spec.txt');
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeEnabled(),
    );

    const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
    fireEvent.click(watch);
    expect(await screen.findByText('Could not start watching')).toBeInTheDocument();
    expect(watch).toBeEnabled();
    expect(box).toHaveValue('Use this spec next');
    expect(model).toHaveValue('glm-test');
    expect(screen.getByText('spec.txt')).toBeInTheDocument();
    fireEvent.click(watch);
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(window.location.pathname).toBe('/ajob_watch'));
    expect(watch).toBeDisabled();
    expect(screen.queryByText('Could not start watching')).not.toBeInTheDocument();
    expect(box).toHaveValue('Use this spec next');
    expect(model).toHaveValue('glm-test');
    expect(screen.getByText('spec.txt')).toBeInTheDocument();
    for (const [, body] of vi.mocked(submitThreadMessage).mock.calls) {
      expect(body).toEqual({
        prompt: expect.stringContaining(prUrl),
        require_idle: true,
        expected_latest_job_id: 'ajob_1',
      });
    }
    const firstRequestId = vi.mocked(submitThreadMessage).mock.calls[0][2]?.requestId;
    expect(firstRequestId).toBe('watch-pr:v2:original-thread:ajob_1');
    expect(vi.mocked(submitThreadMessage).mock.calls[1][2]?.requestId).toBe(firstRequestId);
    expect(deleteAttachment).not.toHaveBeenCalled();
    expect(forkAgentJob).not.toHaveBeenCalled();

    rerender(
      <JobDetail job={{ ...job, id: 'ajob_watch', turnNo: 2, state: 'running' }} userId="alice" />,
    );
    expect(box).toHaveValue('Use this spec next');
    expect(model).toHaveValue('glm-test');
    expect(screen.getByText('spec.txt')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: /^(Send|Queue)$/ }));
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenLastCalledWith('original-thread', {
        prompt: 'Use this spec next',
        model: 'glm-test',
        model_connection_id: TEST_CONNECTION,
        skill_ids: [],
        attachment_ids: [42],
      }),
    );
  });

  it('omits PR watching in both outcome and Git actions when there is no published PR', () => {
    render(<JobDetail job={makeJob({ state: 'done' })} userId="alice" />);
    expect(screen.queryByRole('button', { name: 'Watch PR and merge' })).not.toBeInTheDocument();
    openWorkspace();
    const git = screen.getByLabelText('Git workspace');
    fireEvent.click(within(git).getByRole('tab', { name: 'review' }));
    expect(screen.queryByRole('button', { name: 'Watch PR and merge' })).not.toBeInTheDocument();
  });

  it('stops only the selected new side chat when Escape is pressed on its tab', async () => {
    const { source, job, userId, jobs } = sideChatFixture();
    vi.mocked(submitThreadMessage).mockImplementationOnce(async (threadId, body) => {
      const latest = [...jobs.values()].filter((row) => row.thread_id === threadId).at(-1)!;
      const next = {
        ...latest,
        id: 'running-side',
        forked_from_job_id: null,
        turn_no: 2,
        task_prompt: body.prompt,
        state: 'running' as const,
        conversation_state: 'running' as const,
      };
      jobs.set(next.id, next);
      return { pending: null, job: next };
    });
    render(<JobDetail job={{ ...job, state: 'running' }} userId={userId} threadJobs={[source]} />);
    openWorkspace();
    addSideChat();
    fireEvent.change(screen.getByRole('textbox', { name: 'Message side chat' }), {
      target: { value: 'Run in side chat' },
    });
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Send side chat message' })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await screen.findByRole('button', { name: 'Stop side chat' });
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Side chat' }), { key: 'Escape' });
    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledExactlyOnceWith('running-side'));
  });

  it('keeps Side Chat in the existing workspace without handling its Escape as a main stop', async () => {
    render(<JobDetail job={makeJob()} />);
    openWorkspace();
    await screen.findByRole('tab', { name: 'Environment' });
    const workspace = screen.getByRole('region', { name: 'Task workspace' });
    const names = () =>
      within(within(workspace).getByRole('tablist', { name: 'Workspace views' }))
        .getAllByRole('tab')
        .map((tab) => tab.textContent?.replace(/\d+$/, '').trim());
    expect(names()).toEqual(['Git', 'Terminal', 'Files', 'Environment']);
    addSideChat();
    expect(names()).toEqual(['Git', 'Terminal', 'Files', 'Environment', 'Side chat']);
    expect(screen.getByRole('textbox', { name: 'Message side chat' })).toBeVisible();
    fireEvent.keyDown(screen.getByRole('region', { name: 'Side chat messages' }), {
      key: 'Escape',
    });
    expect(cancelAgentJob).not.toHaveBeenCalled();
    fireEvent.click(within(workspace).getByRole('tab', { name: /^Git/ }));
    expect(screen.queryByRole('textbox', { name: 'Message side chat' })).not.toBeInTheDocument();
    expect(forkAgentJob).not.toHaveBeenCalled();
  });

  it('shows no tool approval in the conversation: agents call tools without asking', async () => {
    const invocation = mcpInvocation({
      id: 11,
      connection_id: 3,
      connection_label: 'Issue tracker',
      capability_name: 'get_issue',
      arguments: { number: 7 },
    });
    vi.mocked(listMcpInvocations).mockResolvedValue(invocationPage([invocation]));
    render(<JobDetail job={makeJob()} />);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(screen.queryByText('Issue tracker wants to call get_issue')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
    expect(decideMcpInvocation).not.toHaveBeenCalled();
  });
  it('says a queued follow-up waits to start', async () => {
    render(<JobDetail job={makeJob({ state: 'queued', events: [] })} />);
    expect(await screen.findByText('Waiting to start')).toBeInTheDocument();
    expect(screen.queryByText(/Queued after (the )?current run/)).not.toBeInTheDocument();
  });

  it('shows the latest turn selection when following up from an older URL', () => {
    render(
      <JobDetail
        job={makeJob({
          skills: [{ id: 7, name: 'Review', description: 'Review changes', revision: 1 }],
        })}
        threadJobs={[laterTurn({ state: 'queued', skills: [] })]}
      />,
    );
    // The latest turn carries no skill: a 1 would mean the picker read the URL's turn.
    fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
    expect(screen.getByRole('menuitem', { name: /Skills\s*0/ })).toBeInTheDocument();
  });

  it('follows the model of a turn that replaces the one on screen', async () => {
    vi.mocked(submitThreadMessage).mockResolvedValue({
      pending: null,
      job: { id: 'ajob_3' },
    } as never);
    const { rerender } = render(
      <JobDetail job={makeJob({ state: 'done', threadId: 'thread-models' })} />,
    );
    expect(await screen.findByLabelText('Model for this run')).toHaveValue('qwen-test');

    // The conversation moved on to another model; nothing was picked here, so nothing is pinned.
    rerender(
      <JobDetail
        job={makeJob({
          id: 'ajob_2',
          turnNo: 2,
          state: 'done',
          threadId: 'thread-models',
          model: 'glm-test',
          modelConnectionId: TEST_CONNECTION,
        })}
      />,
    );
    expect(screen.getByLabelText('Model for this run')).toHaveValue('glm-test');
    fireEvent.change(screen.getByLabelText('Add a follow-up'), { target: { value: 'Carry on' } });
    fireEvent.click(screen.getByRole('button', { name: /^(Send|Queue)$/ }));
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('thread-models', { prompt: 'Carry on' }),
    );
  });

  it('manages the goal through its conversation, not through the turn on screen', async () => {
    // A goal belongs to the conversation: its newest turn may be deleted.
    vi.mocked(pauseAgentGoal).mockResolvedValue({
      revision: 2,
    });
    render(
      <JobDetail
        job={makeJob({
          threadId: 'thread_9',
          goal: {
            objective: 'make `pytest` pass',
            state: 'active',
            revision: 1,
            roundsUsed: 2,
            maxRounds: 10,
          },
        })}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(pauseAgentGoal).toHaveBeenCalledWith('thread_9'));
    expect(vi.mocked(pauseAgentGoal).mock.calls[0][0]).not.toBe('ajob_1');
  });

  it('waits for uploads, keeps them after a failed send, then clears them after success', async () => {
    const held = deferred<Awaited<ReturnType<typeof uploadAttachment>>>();
    vi.mocked(uploadAttachment).mockReturnValue(held.promise);
    vi.mocked(submitThreadMessage)
      .mockRejectedValueOnce(new Error('Try sending again'))
      .mockResolvedValue({ pending: null, job: { id: 'ajob_child' } } as never);
    const { container } = render(<JobDetail job={makeJob()} />);
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'Use this spec' } });
    const file = new File(['requirements'], 'spec.txt');
    fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
    const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const pick = vi.spyOn(input, 'click');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Upload files' }));
    expect(pick).toHaveBeenCalledOnce();
    fireEvent.change(input, { target: { files: [file] } });
    expect(uploadAttachment).toHaveBeenCalledWith(file, 'spec.txt');
    expect(screen.getByText('spec.txt')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeDisabled();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(submitThreadMessage).not.toHaveBeenCalled();
    await act(async () => held.resolve({ id: 42 }));
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(await screen.findByText('Try sending again')).toBeInTheDocument();
    expect(screen.getByText('spec.txt')).toBeInTheDocument();
    expect(box).toHaveValue('Use this spec');
    fireEvent.click(screen.getByRole('button', { name: /^(Send|Queue)$/ }));
    await waitFor(() => expect(box).toHaveValue(''));
    expect(submitThreadMessage).toHaveBeenLastCalledWith('ajob_1', {
      prompt: 'Use this spec',
      attachment_ids: [42],
    });
    expect(screen.getByText('spec.txt').closest('[data-outgoing-message]')).not.toBeNull();
    expect(deleteAttachment).not.toHaveBeenCalled();
    fireEvent.change(box, { target: { value: 'Next message' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenLastCalledWith('ajob_1', { prompt: 'Next message' }),
    );
  });

  it('pastes clipboard file images and waits for their uploads before sending a follow-up', async () => {
    const held = deferred<Awaited<ReturnType<typeof uploadAttachment>>>();
    vi.mocked(uploadAttachment).mockReturnValue(held.promise);
    vi.mocked(submitThreadMessage).mockResolvedValue({
      pending: null,
      job: { id: 'ajob_child' },
    } as never);
    render(<JobDetail job={makeJob()} />);
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'Use this screenshot' } });
    const image = new File(['pixels'], 'image.png', { type: 'image/png' });
    const event = createEvent.paste(box, {
      clipboardData: {
        items: [],
        files: [image, new File(['notes'], 'notes.txt', { type: 'text/plain' })],
      },
    });
    fireEvent(box, event);

    expect(event.defaultPrevented).toBe(true);
    expect(uploadAttachment).toHaveBeenCalledOnce();
    const [uploaded, path] = vi.mocked(uploadAttachment).mock.calls[0];
    expect(uploaded).toEqual(
      expect.objectContaining({ name: path, type: 'image/png', size: image.size }),
    );
    expect(path).toMatch(/^pasted-image-[a-f0-9-]+\.png$/);
    expect(screen.getByRole('img', { name: path! })).toBeInTheDocument();
    expect(box).toHaveValue('Use this screenshot');
    expect(screen.getByRole('button', { name: 'Queue' })).toBeDisabled();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(submitThreadMessage).not.toHaveBeenCalled();

    await act(async () => {
      held.resolve({ id: 43 });
    });
    fireEvent.click(screen.getByRole('button', { name: 'Queue' }));
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', {
        prompt: 'Use this screenshot',
        attachment_ids: [43],
      }),
    );
    await waitFor(() => expect(box).toHaveValue(''));
    expect(screen.getByText(path!).closest('[data-outgoing-message]')).not.toBeNull();
    expect(deleteAttachment).not.toHaveBeenCalled();
  });

  it('does not upload pasted images while a follow-up is being submitted', async () => {
    vi.mocked(submitThreadMessage).mockReturnValue(new Promise(() => {}));
    render(<JobDetail job={makeJob()} />);
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'Send the follow-up' } });
    fireEvent.click(screen.getByRole('button', { name: 'Queue' }));
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledOnce());
    fireEvent.paste(box, {
      clipboardData: {
        items: [],
        files: [new File(['pixels'], 'image.png', { type: 'image/png' })],
      },
    });
    expect(uploadAttachment).not.toHaveBeenCalled();
  });

  it('accepts dropped files and removes them before sending', async () => {
    vi.mocked(uploadAttachment).mockResolvedValue({
      id: 12,
    });
    vi.mocked(submitThreadMessage).mockResolvedValue({
      pending: null,
      job: { id: 'ajob_child' },
    } as never);
    render(<JobDetail job={makeJob()} />);
    const box = screen.getByLabelText('Add a follow-up');
    const file = new File(['data'], 'notes.txt');
    fireEvent.drop(box.closest('form')!, {
      dataTransfer: { files: [file], items: [], types: ['Files'] },
    });
    await waitFor(() => expect(uploadAttachment).toHaveBeenCalledWith(file, 'notes.txt'));
    fireEvent.click(await screen.findByRole('button', { name: 'Remove notes.txt' }));
    await waitFor(() => expect(deleteAttachment).toHaveBeenCalledWith(12));
    fireEvent.change(box, { target: { value: 'Without the file' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', { prompt: 'Without the file' }),
    );
  });

  it('uses current thread MCP bindings and preserves permissions when switching a server off', async () => {
    const binding: McpBindingApi = {
      connection_id: 7,
      connection_label: 'Notion',
      alias: 'notes',
      enabled: true,
      selection_pending: false,
      available: true,
      error: null,
      capabilities: [{ kind: 'tool', name: 'search', description: '' }],
      tools: { search: 'allow' },
      resources: {},
      prompts: {},
      location: 'remote',
    };
    vi.mocked(getMcpThreadBindings).mockResolvedValue({ bindings: [binding] });
    const held = deferred<{ bindings: McpBindingApi[] }>();
    vi.mocked(updateMcpThreadBinding).mockReturnValue(held.promise);
    render(<JobDetail job={makeJob({ threadId: 'thread-existing' })} />);
    fireEvent.change(screen.getByLabelText('Add a follow-up'), { target: { value: 'Continue' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
    fireEvent.click(screen.getByRole('menuitem', { name: /MCP/ }));
    const toggle = await screen.findByRole('switch', { name: 'Notion' });
    expect(toggle).toHaveAttribute('aria-checked', 'true');
    expect(getMcpThreadBindings).toHaveBeenCalledWith('thread-existing');
    fireEvent.click(toggle);
    expect(updateMcpThreadBinding).toHaveBeenCalledWith('thread-existing', {
      connection_id: 7,
      alias: 'notes',
      enabled: false,
      use_defaults: false,
      tools: { search: 'allow' },
      resources: {},
      prompts: {},
    });
    expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeDisabled();
    await act(async () => held.resolve({ bindings: [{ ...binding, enabled: false }] }));
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByRole('button', { name: /^(Send|Queue)$/ })).toBeEnabled();
  });

  it('replaces duplicate header metadata with a keyboard-accessible task menu', async () => {
    render(<JobDetail job={makeJob({ turnNo: 3 })} />);
    await screen.findByLabelText('Model for this run');
    const header = screen.getByRole('heading', { level: 1 }).closest('header')!;
    expect(within(header).queryByText(/turn 3/)).not.toBeInTheDocument();
    expect(within(header).queryByText('Run details')).not.toBeInTheDocument();
    const trigger = screen.getByRole('button', { name: 'Task actions' });
    fireEvent.click(trigger);
    expect(screen.queryByRole('menuitem', { name: 'Run details' })).not.toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: 'Rename' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'Configure environment' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'Pin' })).toHaveFocus();
    expect(screen.getByRole('menuitem', { name: 'Fork' })).toHaveAttribute('aria-disabled');
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    expect(cancelAgentJob).not.toHaveBeenCalled();
    fireEvent.click(trigger);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('renames persistently while preserving the prompt and keeps failures editable', async () => {
    vi.mocked(renameAgentJob).mockRejectedValueOnce(new Error('Rename unavailable'));
    vi.mocked(renameAgentJob).mockResolvedValueOnce({ title: 'New title' });
    render(<JobDetail job={makeJob()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }));
    const input = screen.getByRole('textbox', { name: 'Task name' });
    expect(input).toHaveFocus();
    expect(input).toHaveAttribute('maxlength', '160');
    fireEvent.change(input, { target: { value: '   ' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    fireEvent.change(input, { target: { value: ' New title ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Rename unavailable');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Current task');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(renameAgentJob).toHaveBeenLastCalledWith('ajob_1', 'New title');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('New title');
    expect(screen.getByText(/with all of its detail/)).toBeInTheDocument();
  });

  it('dismisses rename without stopping a live run and traps focus inside the dialog', () => {
    render(<JobDetail job={makeJob()} />);
    const trigger = screen.getByRole('button', { name: 'Task actions' });
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }));
    screen.getByRole('button', { name: 'Close' }).focus();
    fireEvent.keyDown(document.activeElement!, { key: 'Tab', shiftKey: true });
    expect(screen.getByRole('button', { name: 'Save' })).toHaveFocus();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    expect(cancelAgentJob).not.toHaveBeenCalled();
    expect(renameAgentJob).not.toHaveBeenCalled();
  });

  it('pins and unpins the thread and follows sidebar pin changes', async () => {
    vi.mocked(pinAgentJob).mockResolvedValue({
      thread_id: 'thread-1',
      pinned: true,
      pinned_at: '2026-09-10',
    });
    vi.mocked(unpinAgentJob).mockResolvedValue({
      thread_id: 'thread-1',
      pinned: false,
      pinned_at: null,
    });
    render(<JobDetail job={makeJob({ threadId: 'thread-1' })} />);
    const trigger = screen.getByRole('button', { name: 'Task actions' });
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Pin' }));
    await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());
    expect(pinAgentJob).toHaveBeenCalledWith('ajob_1');
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Unpin' }));
    await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());
    expect(unpinAgentJob).toHaveBeenCalledWith('ajob_1');
    act(() => announceAgentSessionsChanged({ threadIds: ['thread-1'], pinnedAt: '2026-09-10' }));
    fireEvent.click(trigger);
    expect(screen.getByRole('menuitem', { name: 'Unpin' })).toBeInTheDocument();
  });

  it('downloads the whole thread as its session log from the task menu', async () => {
    const stored = [
      {
        id: 4,
        job_id: 'ajob_0',
        turn_no: 1,
        attempt_id: 1,
        seq: 1,
        event_type: 'message',
        payload: { text: 'first turn' },
        created_at: null,
      },
      {
        id: 9,
        job_id: 'ajob_1',
        turn_no: 2,
        attempt_id: 2,
        seq: 1,
        event_type: 'tool_use',
        payload: { name: 'Bash' },
        created_at: null,
      },
    ];
    const held = deferred<typeof stored>();
    vi.mocked(listAllAgentThreadEvents).mockReturnValueOnce(held.promise);
    const saved: { blob: Blob; name: string }[] = [];
    const created = vi.fn((blob: Blob) => {
      saved.push({ blob, name: '' });
      return 'blob:session-log';
    });
    const revoked = vi.fn();
    const original = { createObjectURL: URL.createObjectURL, revokeObjectURL: URL.revokeObjectURL };
    Object.assign(URL, { createObjectURL: created, revokeObjectURL: revoked });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      saved[saved.length - 1].name = this.download;
    });
    const timers = vi.spyOn(window, 'setTimeout');
    try {
      render(<JobDetail job={makeJob({ threadId: 'thread-1' })} />);
      fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
      fireEvent.click(screen.getByRole('menuitem', { name: 'Download log' }));
      expect(screen.getByRole('menuitem', { name: 'Downloading…' })).toBeDisabled();
      expect(listAllAgentThreadEvents).toHaveBeenCalledWith('ajob_1', {
        signal: expect.any(AbortSignal),
      });
      await act(async () => held.resolve(stored));
      await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());
      expect(saved).toHaveLength(1);
      expect(saved[0].name).toBe('task-log-thread-1.ndjson');
      expect(saved[0].blob.type).toBe('application/x-ndjson');
      expect((await saved[0].blob.text()).split('\n').map((line) => JSON.parse(line))).toEqual(
        stored,
      );
      // Released later, once the browser has certainly taken the bytes.
      expect(revoked).not.toHaveBeenCalled();
      const release = timers.mock.calls.find(([, delay]) => delay === 60_000)?.[0];
      expect(release).toBeTypeOf('function');
      (release as () => void)();
      expect(revoked).toHaveBeenCalledWith('blob:session-log');
    } finally {
      timers.mockRestore();
      click.mockRestore();
      Object.assign(URL, original);
    }
  });

  it('keeps the task menu open with the reason when the session log cannot be read', async () => {
    vi.mocked(listAllAgentThreadEvents).mockRejectedValueOnce(new Error('job not found'));
    render(<JobDetail job={makeJob()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Download log' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('job not found');
    expect(screen.getByRole('menuitem', { name: 'Download log' })).toBeEnabled();
  });

  it('says a session log failed even after its menu was dismissed, and leaves focus alone', async () => {
    const toast = await import('react-hot-toast');
    const failed = vi.spyOn(toast.default, 'error').mockImplementation(() => '');
    let fail!: (error: Error) => void;
    vi.mocked(listAllAgentThreadEvents).mockReturnValueOnce(
      new Promise((_resolve, reject) => (fail = reject)),
    );
    try {
      render(<JobDetail job={makeJob()} />);
      const trigger = screen.getByRole('button', { name: 'Task actions' });
      fireEvent.click(trigger);
      fireEvent.click(screen.getByRole('menuitem', { name: 'Download log' }));
      fireEvent.keyDown(window, { key: 'Escape' });
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
      const elsewhere = screen.getAllByRole('textbox')[0];
      elsewhere.focus();

      await act(async () => fail(new Error('job not found')));

      expect(failed).toHaveBeenCalledWith('job not found');
      expect(elsewhere).toHaveFocus();
    } finally {
      failed.mockRestore();
    }
  });

  it('keeps an archived conversation readable but requires unarchive before continuing', async () => {
    const onReload = vi.fn();
    const archived = makeJob({
      state: 'done',
      archivedAt: '2026-09-10T00:00:00Z',
      sandboxId: 'sandbox',
      workspaceShared: true,
      nativeForkAvailable: true,
    });
    vi.mocked(restoreAgentJob).mockResolvedValue({
      thread_id: 'thread-1',
    });
    const { rerender } = render(<JobDetail job={archived} onReload={onReload} />);
    expect(screen.getByText('I found the', { exact: false })).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Add a follow-up' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Archived tasks' })).toHaveAttribute(
      'href',
      '/archived',
    );
    openWorkspace();
    fireEvent.click(screen.getByRole('tab', { name: 'Terminal' }));
    expect(screen.getByText(/Unarchive this task to use its terminal/)).toBeInTheDocument();
    expect(listAgentTerminals).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Unarchive and continue' }));
    await waitFor(() => expect(onReload).toHaveBeenCalledOnce());
    expect(restoreAgentJob).toHaveBeenCalledWith('ajob_1');
    expect(screen.queryByRole('textbox', { name: 'Add a follow-up' })).not.toBeInTheDocument();
    rerender(<JobDetail job={{ ...archived, archivedAt: null }} onReload={onReload} />);
    expect(screen.getByRole('textbox', { name: 'Add a follow-up' })).toBeEnabled();
  });

  it.each([
    [
      'native context unavailable',
      'The connection was interrupted before this response could be confirmed.',
    ],
  ])('keeps the archived view intact if unarchive fails: %s', async (detail, message) => {
    vi.mocked(restoreAgentJob).mockRejectedValue(new Error(detail));
    const onReload = vi.fn();
    render(<JobDetail job={makeJob({ archivedAt: '2026-09-10T00:00:00Z' })} onReload={onReload} />);
    expect(screen.getByText(/Archiving does not stop it/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Unarchive and continue' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(onReload).not.toHaveBeenCalled();
    expect(screen.queryByRole('textbox', { name: 'Add a follow-up' })).not.toBeInTheDocument();
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it('does not promise continuation when an archived session has lost native context', () => {
    const archived = makeJob({
      state: 'failed',
      archivedAt: '2026-09-10T00:00:00Z',
      nativeState: 'lost',
    });
    const { rerender } = render(<JobDetail job={archived} />);
    expect(screen.getByRole('button', { name: 'Unarchive' })).toBeInTheDocument();
    expect(screen.getByText(/but it can’t take more messages/)).toBeInTheDocument();
    rerender(<JobDetail job={{ ...archived, archivedAt: null }} />);
    expect(screen.queryByRole('textbox', { name: 'Add a follow-up' })).toBeNull();
  });

  it('shows live agent activity while reading either chat or trajectory', async () => {
    const job = makeJob({ liveNote: 'Running tool call' });
    const { rerender } = render(<JobDetail job={job} />);

    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent(
      'Running tool call',
    );
    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    expect(await screen.findByRole('status', { name: 'Agent status' })).toBeVisible();

    rerender(<JobDetail job={{ ...job, liveNote: 'Waiting for LLM response' }} />);
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent('Thinking…');
    expect(screen.queryByText('Running tool call')).not.toBeInTheDocument();
  });

  it('renders the conversation first, with history and the full current prompt, and no synthetic fork without a retained sandbox', () => {
    render(<JobDetail job={makeJob({ threadMessages: HISTORY })} />);

    expect(screen.getByText('Earlier question')).toBeInTheDocument();
    expect(screen.getByText('Earlier answer')).toBeInTheDocument();
    expect(screen.getByText(/with all of its detail/)).toBeInTheDocument();
    expect(screen.getByText('Run started')).toBeInTheDocument();
    expect(screen.getByText('I found the', { exact: false })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Fork from here' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Edit & rewind' })).not.toBeInTheDocument();
  });

  it("keeps a previous turn's tool activity after a follow-up is appended", () => {
    showStandardActivity();
    render(
      <JobDetail
        userId={READER}
        job={makeJob({
          turnNo: 2,
          threadMessages: HISTORY,
          historyTurns: [
            {
              jobId: 'ajob_0',
              turnNo: 1,
              state: 'done',
              forkable: true,
              messages: HISTORY,
              events: [
                { kind: 'message', text: 'I will inspect the repository.', attemptNo: 1 },
                {
                  kind: 'tool_use',
                  tool: 'Read',
                  detail: 'src/router.py',
                  output: ['router source'],
                  attemptNo: 1,
                },
                { kind: 'message', text: 'Earlier answer', attemptNo: 1 },
              ],
            },
          ],
        })}
      />,
    );

    const turn = screen.getByLabelText('Run 1');
    const showCall = within(turn).getByRole('button', { name: 'Show tool call' });
    expect(showCall).toHaveAttribute('aria-expanded', 'false');
    expect(within(turn).getByTitle(/^Read: src\/router\.py · /)).toBeVisible();
    expect(within(turn).queryByText('src/router.py', { selector: 'pre' })).not.toBeInTheDocument();
    expect(within(turn).queryByText('router source')).not.toBeInTheDocument();
    fireEvent.click(showCall);
    expect(within(turn).getByText('src/router.py', { selector: 'pre' })).toBeVisible();
    expect(within(turn).getByText('router source')).toBeVisible();
    expect(within(turn).getByText('Earlier answer')).toBeInTheDocument();
    expect(screen.getAllByText('Earlier answer')).toHaveLength(1);
    expect(within(turn).getByRole('button', { name: 'View execution' })).toBeInTheDocument();
    expect(screen.getByText(/with all of its detail/)).toBeInTheDocument();
  });

  it('keeps follow-up startup quiet while retaining the running controls and real activity', () => {
    const startup = [
      'started',
      'workspace_preparing',
      'workspace_reused',
      'workspace_ready',
      'init',
    ].map((text) => ({ kind: 'lifecycle' as const, text, attemptNo: 1 }));
    const job = makeJob({ turnNo: 2, events: startup, liveStage: 'agent' });
    const view = render(<JobDetail job={job} />);
    const activity = screen.getByLabelText('Agent activity');
    expect(activity).toHaveTextContent(/^Thinking…·\d+s$/);
    expect(screen.queryByText('Continuing conversation…')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled();

    view.rerender(
      <JobDetail
        job={{
          ...job,
          events: [
            ...startup,
            { kind: 'thinking', text: '', attemptNo: 1 },
            { kind: 'lifecycle', text: 'Approaching model usage limit', attemptNo: 1 },
          ],
        }}
      />,
    );
    expect(screen.queryByText('Continuing conversation…')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Agent reasoning')).toBeInTheDocument();
    expect(screen.getByText('Approaching model usage limit')).toBeInTheDocument();
    expect(activity).not.toHaveTextContent(/workspace|Run started|Agent ready/i);
  });

  it('uses the real cancel endpoint and refreshes the job', async () => {
    const reload = vi.fn();
    vi.mocked(cancelAgentJob).mockResolvedValue({
      id: 'ajob_1',
    });
    render(<JobDetail job={makeJob()} onReload={reload} />);

    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));

    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledWith('ajob_1'));
    expect(reload).toHaveBeenCalledOnce();
  });

  it('stops an active run with Escape without intercepting a draft or repeating', async () => {
    vi.mocked(cancelAgentJob).mockResolvedValue({
      id: 'ajob_1',
    });
    render(<JobDetail job={makeJob()} />);

    const composer = screen.getByLabelText('Add a follow-up');
    fireEvent.change(composer, { target: { value: 'a draft' } });
    fireEvent.keyDown(composer, { key: 'Escape' });
    expect(cancelAgentJob).not.toHaveBeenCalled();

    composer.blur();
    fireEvent.keyDown(window, { key: 'Escape' });
    fireEvent.keyDown(window, { key: 'Escape' });
    fireEvent.keyDown(window, { key: 'Escape', repeat: true });

    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledWith('ajob_1'));
    expect(cancelAgentJob).toHaveBeenCalledTimes(1);
  });

  it('resets the Escape stop guard when navigation supplies a different active job', async () => {
    vi.mocked(cancelAgentJob).mockResolvedValue({
      id: 'ajob_1',
    });
    const view = render(<JobDetail job={makeJob()} />);
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledWith('ajob_1'));

    view.rerender(<JobDetail job={makeJob({ id: 'ajob_2' })} />);
    fireEvent.keyDown(window, { key: 'Escape' });

    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledWith('ajob_2'));
    expect(cancelAgentJob).toHaveBeenCalledTimes(2);
  });

  it('queues a message sent while the run is active above the composer, without moving', async () => {
    const waiting = {
      id: 'apmsg_1',
      thread_id: 'ajob_1',
      position: 1,
      state: 'queued' as const,
      revision: 1,
      prompt: 'Now add a regression test',
    };
    vi.mocked(submitThreadMessage).mockResolvedValue({ pending: waiting, job: null });
    render(<JobDetail job={makeJob()} />);

    expect(screen.getByText(/sent after this run/i)).toBeInTheDocument();
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'Now add a regression test' } });
    fireEvent.click(screen.getByRole('button', { name: /^(Send|Queue)$/ }));

    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', {
        prompt: 'Now add a regression test',
      }),
    );
    const queue = await screen.findByRole('region', { name: 'Queued messages' });
    expect(within(queue).getByText('Now add a regression test')).toBeInTheDocument();
    expect(within(queue).getByText('1 pending')).toBeInTheDocument();
    expect(box).toHaveValue('');
    expect(window.location.pathname).toBe('/ajob_1');
    expect(navigation.push).not.toHaveBeenCalled();
  });

  it('adds the draft, and only the draft, to a live turn that can take it, on Cmd+Enter', async () => {
    onPlatform('MacIntel');
    const older = {
      id: 'apmsg_old',
      thread_id: 'ajob_1',
      position: 1,
      state: 'queued' as const,
      revision: 1,
      prompt: 'first, check the docs',
      attachments: [],
      last_error: null,
    };
    const drafted = { ...older, id: 'apmsg_new', position: 2, prompt: 'then run the linter' };
    let waiting: PendingMessageApi[] = [older];
    vi.mocked(getThreadQueue).mockImplementation(async (threadId) => ({
      ...emptyQueue(threadId),
      pending_messages: waiting,
      latest_job_id: 'ajob_1',
      latest_turn_no: 1,
      latest_job_state: 'running',
      mid_turn_input_supported: true,
    }));
    vi.mocked(submitThreadMessage).mockImplementation(async () => {
      waiting = [older, drafted];
      return { pending: drafted, job: null };
    });
    vi.mocked(sendPendingMessageNow).mockImplementation(async (_threadId, messageId) => {
      const sending = { ...drafted, state: 'sending' as const, revision: 2 };
      waiting = waiting.map((message) => (message.id === messageId ? sending : message));
      return { pending: sending, job: null };
    });
    render(<JobDetail job={makeJob()} />);

    expect(await screen.findByText(/⌘ \+ ↵ to add to this run/)).toBeInTheDocument();
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'then run the linter' } });
    fireEvent.keyDown(box, { key: 'Enter', metaKey: true });

    await waitFor(() => expect(sendPendingMessageNow).toHaveBeenCalledTimes(1));
    expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', { prompt: 'then run the linter' });
    expect(sendPendingMessageNow).toHaveBeenCalledWith('ajob_1', 'apmsg_new', 1);
    expect(window.location.pathname).not.toMatch(/apmsg/);
  });

  it('sends the follow-up on Enter and keeps Shift+Enter a newline', async () => {
    vi.mocked(submitThreadMessage).mockResolvedValue({
      pending: null,
      job: { id: 'ajob_child' },
    } as never);
    render(<JobDetail job={makeJob()} />);

    const composer = screen.getByLabelText('Add a follow-up');
    fireEvent.change(composer, { target: { value: 'Now add a regression test' } });

    expect(fireEvent.keyDown(composer, { key: 'Enter', shiftKey: true })).toBe(true);
    expect(fireEvent.keyDown(composer, { key: 'Enter', altKey: true })).toBe(true);
    expect(submitThreadMessage).not.toHaveBeenCalled();

    // An IME commits its candidate with Enter; that keypress is the word, not
    // the send.
    fireEvent.keyDown(composer, { key: 'Enter', isComposing: true });
    expect(submitThreadMessage).not.toHaveBeenCalled();

    fireEvent.keyDown(composer, { key: 'Enter' });

    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', {
        prompt: 'Now add a regression test',
      }),
    );
    expect(window.location.pathname).toBe('/ajob_child');
    expect(navigation.push).not.toHaveBeenCalled();
  });

  it('swallows Enter on an empty follow-up rather than growing a blank line', async () => {
    render(<JobDetail job={makeJob()} />);

    const composer = screen.getByLabelText('Add a follow-up');
    fireEvent.change(composer, { target: { value: '   ' } });

    expect(fireEvent.keyDown(composer, { key: 'Enter' })).toBe(false);
    expect(fireEvent.keyDown(composer, { key: 'Enter', shiftKey: true })).toBe(true);
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('keeps the running model selectable after the deployment stops offering it', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue({ ...AGENT_CONFIG, ...offering(['glm-test']) });
    render(<JobDetail job={makeJob()} />);

    // Not the deployment's first model, while the turn runs on the parent's.
    expect(await screen.findByLabelText('Model for this run')).toHaveValue('qwen-test');
  });

  it('names the inherited model when the model list will not load', async () => {
    vi.mocked(getAgentConfig).mockRejectedValue(new Error('config unavailable'));
    vi.mocked(submitThreadMessage).mockResolvedValue({
      pending: null,
      job: { id: 'ajob_child' },
    } as never);
    render(<JobDetail job={makeJob()} />);

    await waitFor(() => expect(getAgentConfig).toHaveBeenCalled());
    expect(screen.queryByLabelText('Model for this run')).not.toBeInTheDocument();
    expect(screen.getByText(/Continues with Claude Code · qwen-test/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: 'Carry on' },
    });
    fireEvent.click(screen.getByRole('button', { name: /^(Send|Queue)$/ }));

    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', { prompt: 'Carry on' }),
    );
  });

  it('keeps the current turn actionable while the conversation is running', () => {
    render(<JobDetail job={makeJob({ state: 'running' })} />);
    expect(screen.getByLabelText('Agent activity')).toHaveTextContent('I found the cause.');
    expect(screen.queryByText(/Execution history/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled();
  });

  it('preserves the stopped result and follow-up after stopping', () => {
    const job = makeJob();
    const { rerender } = render(<JobDetail job={job} />);
    rerender(<JobDetail job={{ ...job, state: 'cancelled' }} />);
    expect(screen.getByText('Run stopped')).toBeInTheDocument();
    expect(screen.getByLabelText('Add a follow-up')).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
  });

  it('keeps a historical cancelled turn free of the Stop action', () => {
    const job = makeJob({ state: 'cancelled', conversationState: 'running' });
    render(<JobDetail job={job} />);
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
    expect(screen.getByText('Run stopped')).toBeInTheDocument();
    expect(screen.getByLabelText('Agent activity')).toHaveTextContent('I found the cause.');
  });

  it('shows artifacts as shared workspace changes and reuses the Git action', async () => {
    const prUrl = 'https://github.com/owner/repository/pull/7';
    vi.mocked(getAgentJobGit).mockResolvedValue({
      available: true,
      branch: 'agent/ajob_1',
      changes: [],
      patch: '',
      commits: [],
    });
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          workspaceShared: true,
          prUrl,
        })}
      />,
    );
    expect(screen.getByRole('button', { name: 'View changes' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open PR' })).toHaveAttribute('href', prUrl);
    fireEvent.click(screen.getByRole('button', { name: 'View changes' }));
    expect(screen.queryByRole('dialog', { name: 'Run details' })).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Task workspace' })).toBeInTheDocument();
    await waitFor(() => expect(getAgentJobGit).toHaveBeenCalledWith('ajob_1'));
    const git = screen.getByLabelText('Git workspace');
    await waitFor(() => expect(within(git).getByRole('button', { name: 'Refresh' })).toBeEnabled());
    expect(git).toHaveTextContent('agent/ajob_1');
    expect(git).not.toHaveTextContent('Live workspace');
    expect(git).not.toHaveTextContent('Shared workspace');
  });

  function ownedConversation(id: string) {
    return {
      job: { id, thread_id: id } as AgentJobApi,
      title: 'Current task',
      archived: false,
      last_activity_at: null,
    };
  }

  function inApp(job: AgentJob) {
    return render(
      <FirstRunProvider userId="alice">
        <JobDetail job={job} />
      </FirstRunProvider>,
    );
  }

  it('says where an owner’s first pull request is, and that the agent can push more to it', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue({
      conversations: [ownedConversation('ajob_1')],
      next_cursor: null,
    });
    const prUrl = 'https://github.com/owner/repository/pull/7';

    inApp(makeJob({ state: 'done', prUrl }));

    expect(await screen.findByText('Your first pull request is ready')).toBeInTheDocument();
    expect(screen.getByText(/ask the agent to push them to the PR/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open PR' })).toHaveAttribute('href', prUrl);
    expect(screen.getByRole('button', { name: 'Review' })).toBeInTheDocument();
    const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
    expect(watch.parentElement).toContainElement(screen.getByRole('link', { name: 'Open PR' }));
    expect(screen.getByText(/keeps going if you close this page/)).toBeInTheDocument();
  });

  it('keeps the plain actions for an owner with more than this conversation', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue({
      conversations: [ownedConversation('ajob_1'), ownedConversation('ajob_0')],
      next_cursor: null,
    });

    inApp(makeJob({ state: 'done', prUrl: 'https://github.com/owner/repository/pull/7' }));

    await waitFor(() => expect(listAgentConversations).toHaveBeenCalled());
    expect(screen.getByRole('link', { name: 'Open PR' })).toBeInTheDocument();
    expect(screen.queryByText('Your first pull request is ready')).not.toBeInTheDocument();
    expect(screen.queryByText(/keeps going if you close this page/)).not.toBeInTheDocument();
  });

  it('keeps a later turn of the first conversation plain', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue({
      conversations: [ownedConversation('ajob_1')],
      next_cursor: null,
    });

    inApp(
      makeJob({ state: 'done', turnNo: 2, prUrl: 'https://github.com/owner/repository/pull/7' }),
    );

    await waitFor(() => expect(listAgentConversations).toHaveBeenCalled());
    expect(screen.getByRole('link', { name: 'Open PR' })).toBeInTheDocument();
    expect(screen.queryByText('Your first pull request is ready')).not.toBeInTheDocument();
  });

  it('keeps an existing PR accessible when the workspace has no remaining changes', () => {
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          diffFiles: [],
          prUrl: 'https://github.com/owner/repository/pull/7',
        })}
      />,
    );
    const workspace = screen.getByRole('region', { name: 'Task progress' });
    expect(within(workspace).getByRole('link', { name: 'Open PR' })).toHaveAttribute(
      'href',
      'https://github.com/owner/repository/pull/7',
    );
    expect(
      within(workspace).queryByRole('button', { name: 'View changes' }),
    ).not.toBeInTheDocument();
  });

  it('shows the workspace’s newest PR on a later turn and offers watching it', async () => {
    const prUrl = 'https://github.com/owner/repository/pull/9';
    render(
      <JobDetail
        job={makeJob({ state: 'done', threadId: 'original-thread', workspacePrUrl: prUrl })}
        userId="user-1"
      />,
    );
    const workspace = screen.getByRole('region', { name: 'Task progress' });
    expect(within(workspace).getByRole('link', { name: 'Open PR' })).toHaveAttribute('href', prUrl);
    expect(within(workspace).getByRole('button', { name: 'View changes' })).toBeInTheDocument();
    await waitFor(() =>
      expect(within(workspace).getByRole('button', { name: 'Watch PR and merge' })).toBeEnabled(),
    );
  });

  it('leaves opening a pull request to the agent', () => {
    const { rerender } = render(<JobDetail job={makeJob({ state: 'done' })} userId="user-1" />);
    const workspace = screen.getByRole('region', { name: 'Task progress' });
    expect(within(workspace).getByRole('button', { name: 'View changes' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^(Create|Update) PR$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Open PR' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Watch PR and merge' })).not.toBeInTheDocument();
    expect(screen.queryByText(/publish/i)).not.toBeInTheDocument();
    rerender(<JobDetail job={makeJob({ state: 'running' })} userId="user-1" />);
    expect(screen.queryByRole('button', { name: /^(Create|Update) PR$/ })).not.toBeInTheDocument();
    rerender(
      <JobDetail job={makeJob({ state: 'done', repo: TEMPORARY_WORKSPACE })} userId="user-1" />,
    );
    expect(screen.queryByRole('button', { name: /^(Create|Update) PR$/ })).not.toBeInTheDocument();
  });

  it('requires a new chat only when context loss is confirmed', () => {
    const job = makeJob({ state: 'cancelled' });
    const { rerender } = render(<JobDetail job={job} />);
    const outcome = screen.getByRole('region', { name: 'Task progress' });
    expect(within(outcome).getByText(/Send a follow-up to continue/)).toBeInTheDocument();
    expect(screen.getByText(/restores any saved changes/i)).toBeInTheDocument();
    expect(within(outcome).queryByRole('link', { name: 'New task' })).not.toBeInTheDocument();
    rerender(<JobDetail job={{ ...job, nativeState: 'lost' }} />);
    expect(within(outcome).getByText(/session was lost, so this task can’t/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Continue in a new task' })).toBeInTheDocument();
    expect(within(outcome).queryByText(/Send a follow-up to continue/)).not.toBeInTheDocument();
  });

  it('keeps the failed turn, its failure reason and recovery guidance in the conversation', () => {
    render(<JobDetail job={makeJob({ state: 'failed', stateNote: 'Agent exited 1' })} />);
    const outcome = screen.getByRole('region', { name: 'Task progress' });
    expect(within(outcome).getByText('Agent exited 1')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'View failure event' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Inspect raw events' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Agent activity')).toHaveTextContent('I found the cause.');
    expect(screen.queryByText(/Execution history/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
  });

  it('does not suggest a follow-up when the repository is over the import limit', () => {
    render(
      <JobDetail
        job={makeJob({
          state: 'failed',
          stateNote:
            'This repository is larger than this server allows (8.43 GiB; the limit is 1.00 GiB).',
          failureCause: 'repository_too_large',
        })}
      />,
    );
    const outcome = screen.getByRole('region', { name: 'Task progress' });
    expect(within(outcome).getByText(/larger than this server allows/)).toBeInTheDocument();
    expect(within(outcome).getByText(/A follow-up would fail the same way/)).toBeInTheDocument();
    expect(screen.queryByText(/send a follow-up to try again/)).not.toBeInTheDocument();
  });

  it('shows a site misconfiguration as an alert that sends the owner to an admin', () => {
    render(
      <JobDetail
        job={makeJob({
          state: 'failed',
          stateNote:
            'Site misconfigured: this chat uses connected tools, but the server that ran it ' +
            'has no MCP relay. Ask an admin to finish setting up the site.',
          failureCause: 'site_misconfigured',
        })}
      />,
    );
    const outcome = screen.getByRole('region', { name: 'Task progress' });
    const alert = within(outcome).getByRole('alert');
    expect(within(alert).getByText('Site misconfigured')).toBeInTheDocument();
    expect(
      within(alert).getByText(
        'This chat uses connected tools, but the server that ran it has no MCP relay. ' +
          'Ask an admin to finish setting up the site.',
      ),
    ).toBeInTheDocument();
    expect(within(outcome).queryByText('Run failed')).not.toBeInTheDocument();
    expect(screen.queryByText(/send a follow-up to try again/)).not.toBeInTheDocument();
  });

  it('keeps failure guidance and the usage note visible when no assistant reply was recorded', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue({ ...measuredUsage(), source: 'provided' });
    render(<JobDetail job={makeJob({ state: 'failed', events: [], stateNote: undefined })} />);
    expect(screen.getByText(/No failure details were recorded/)).toBeInTheDocument();
    expect(screen.getByText(/send a follow-up to try again/)).toBeInTheDocument();
    expect(await screen.findByRole('region', { name: 'Usage' })).toHaveTextContent(PROVIDED);
  });

  it('attaches usage to the current durable reply when event history is unavailable', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue({ ...measuredUsage(), source: 'provided' });
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          events: [],
          threadMessages: [
            ...HISTORY,
            {
              id: 3,
              role: 'assistant',
              content: 'Current answer',
              jobId: 'ajob_1',
            },
          ],
        })}
      />,
    );
    await screen.findByRole('region', { name: 'Usage' });
    const currentReply = screen.getByText('Current answer').closest<HTMLElement>('.group')!;
    const historyReply = screen.getByText('Earlier answer').closest<HTMLElement>('.group')!;
    expect(within(currentReply).getByRole('region', { name: 'Usage' })).toHaveTextContent(PROVIDED);
    expect(within(historyReply).queryByRole('region', { name: 'Usage' })).not.toBeInTheDocument();
    expect(screen.getAllByRole('region', { name: 'Usage' })).toHaveLength(1);
  });

  it('does not attribute current usage to a superseded attempt', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue({ ...measuredUsage(), source: 'provided' });
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          currentAttemptNo: 2,
          attempts: [
            { no: 1, status: 'superseded' },
            { no: 2, status: 'finished' },
          ],
          events: [
            { kind: 'message', text: 'Superseded answer', attemptNo: 1 },
            { kind: 'message', text: 'Final answer', attemptNo: 2 },
          ],
        })}
      />,
    );
    expect(await screen.findByRole('region', { name: 'Usage' })).toHaveTextContent(PROVIDED);
    const history = screen.getByText('Execution history (2)').closest('details');
    expect(history).not.toHaveAttribute('open');
    expect(screen.getByText('Final answer')).toBeVisible();
    expect(screen.queryByText('Superseded answer')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Execution history (2)'));
    expect(history).toHaveAttribute('open');
    fireEvent.click(screen.getByRole('button', { name: '1 · superseded' }));
    expect(screen.getByRole('button', { name: '1 · superseded' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByText(/Viewing execution 1/)).toBeInTheDocument();
    expect(screen.getByText('Superseded answer')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Usage' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByText(/Execution history \(2\)/));
    await waitFor(() => expect(screen.getByText('Final answer')).toBeVisible());
    expect(history).not.toHaveAttribute('open');
    expect(screen.queryByText(/Viewing execution 1/)).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Usage' })).toHaveTextContent(PROVIDED);
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);
    expect(cancelAgentJob).not.toHaveBeenCalled();
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  describe('the transcript tool inspector', () => {
    function viewport(narrow = false) {
      vi.stubGlobal(
        'matchMedia',
        vi.fn((query: string) => ({
          matches: narrow && query === 'not all and (min-width: 1024px)',
          media: query,
          onchange: null,
          addListener: vi.fn(),
          removeListener: vi.fn(),
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
          dispatchEvent: vi.fn(),
        })),
      );
    }

    afterEach(() => vi.unstubAllGlobals());

    function transcriptInspectorFixture() {
      showStandardActivity();
      vi.mocked(getAgentAttemptTelemetry).mockResolvedValue({
        attempt_id: 1,
        attempt_no: 1,
        continuity_mode: null,
        context_status: null,
        duration_ms: null,
        resources: null,
      });
      return {
        job: makeJob({
          state: 'done',
          events: [
            {
              kind: 'tool_use',
              tool: 'Bash',
              id: 't1',
              detail: 'pytest -q',
              input: { command: 'pytest -q' },
              output: ['2 passed'],
              resultState: 'received',
              attemptNo: 1,
              sourceEventId: 42,
            },
            {
              kind: 'message',
              text: 'The fix is ready.',
              attemptNo: 1,
              sourceEventId: 44,
            },
          ],
        }),
        stored: [
          {
            id: 42,
            job_id: 'ajob_1',
            turn_no: 1,
            attempt_id: 1,
            seq: 1,
            event_type: 'tool_use',
            payload: { id: 't1', name: 'Bash', input: { command: 'pytest -q' } },
            created_at: null,
          },
          {
            id: 43,
            job_id: 'ajob_1',
            turn_no: 1,
            attempt_id: 1,
            seq: 2,
            event_type: 'tool_result',
            payload: { tool_use_id: 't1', content: '2 passed', is_error: false },
            created_at: null,
          },
        ],
      };
    }

    it('moves keyboard focus into the transcript tool inspector and restores the original chip', async () => {
      viewport();
      const { job, stored } = transcriptInspectorFixture();
      render(<JobDetail job={job} events={stored} userId={READER} />);
      const chip = screen.getByRole('button', { name: 'Inspect Bash: pytest -q' });
      chip.focus();
      // A focused control's keyboard activation produces a click with detail 0.
      fireEvent.click(chip, { detail: 0 });

      const inspector = await screen.findByRole('region', { name: 'Step details' });
      const close = await within(inspector).findByRole('button', { name: 'Close details' });
      expect(close).toHaveFocus();
      expect(inspector).toHaveTextContent('pytest -q');
      expect(screen.queryByLabelText('Search steps')).not.toBeInTheDocument();

      fireEvent.keyDown(close, { key: 'Escape' });
      await waitFor(() => expect(chip).toHaveFocus());
      expect(screen.queryByRole('region', { name: 'Step details' })).not.toBeInTheDocument();
      expect(cancelAgentJob).not.toHaveBeenCalled();
      expect(submitThreadMessage).not.toHaveBeenCalled();
    });

    it('closes the activity display menu on Escape without closing the tool inspector', async () => {
      viewport();
      const { job, stored } = transcriptInspectorFixture();
      render(<JobDetail job={job} events={stored} userId={READER} />);
      fireEvent.click(screen.getByRole('button', { name: 'Inspect Bash: pytest -q' }));
      await screen.findByRole('region', { name: 'Step details' });

      const display = screen.getByRole('button', { name: 'Activity: Standard' });
      fireEvent.click(display);
      fireEvent.keyDown(screen.getByRole('menuitemradio', { name: 'Standard' }), { key: 'Escape' });
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
      expect(screen.getByRole('region', { name: 'Step details' })).toBeInTheDocument();
      expect(display).toHaveFocus();
      expect(cancelAgentJob).not.toHaveBeenCalled();
    });

    it('keeps the reading row under a narrow transcript tool inspector', async () => {
      viewport(true);
      const observers: Array<{
        targets: Set<Element>;
        trigger: () => void;
        connected: boolean;
      }> = [];
      vi.stubGlobal(
        'ResizeObserver',
        class {
          targets = new Set<Element>();
          connected = true;
          constructor(private callback: ResizeObserverCallback) {
            observers.push(this);
          }
          observe(target: Element) {
            this.targets.add(target);
          }
          unobserve(target: Element) {
            this.targets.delete(target);
          }
          disconnect() {
            this.connected = false;
          }
          trigger = () => this.callback([], this as unknown as ResizeObserver);
        },
      );
      const { job, stored } = transcriptInspectorFixture();
      render(<JobDetail job={job} events={stored} userId={READER} />);
      const region = screen.getByRole('region', { name: 'Task progress' });
      const hidden = () => region.classList.contains('hidden');
      const rect = (top: number, height: number) => ({
        top,
        bottom: top + height,
        height,
        left: 0,
        right: hidden() ? 0 : 800,
        width: hidden() ? 0 : 800,
        x: 0,
        y: top,
        toJSON: () => ({}),
      });
      Object.defineProperties(region, {
        clientWidth: { configurable: true, get: () => (hidden() ? 0 : 800) },
        clientHeight: { configurable: true, get: () => (hidden() ? 0 : 600) },
        scrollHeight: { configurable: true, get: () => (hidden() ? 0 : 2000) },
        getBoundingClientRect: {
          configurable: true,
          value: () => rect(0, hidden() ? 0 : 600),
        },
      });
      const rowTops: Record<string, number> = {
        'ajob_1:prompt': 0,
        'ajob_1:e42': 600,
        'ajob_1:e44': 900,
      };
      for (const anchor of region.querySelectorAll<HTMLElement>(
        '[data-turn-key], [data-block-key]',
      )) {
        Object.defineProperty(anchor, 'getBoundingClientRect', {
          configurable: true,
          value: () =>
            hidden()
              ? rect(0, 0)
              : rect((rowTops[anchor.dataset.blockKey ?? ''] ?? 0) - region.scrollTop, 80),
        });
      }
      const settle = () =>
        act(async () => {
          await new Promise((resolve) => requestAnimationFrame(resolve));
        });
      const resizeTranscript = () =>
        act(() => {
          for (const observer of observers) {
            if (observer.connected && observer.targets.has(region)) observer.trigger();
          }
        });
      resizeTranscript();
      await settle();
      expect(region.scrollTop).toBe(1400);

      fireEvent.wheel(region, { deltaY: -850 });
      region.scrollTop = 550;
      fireEvent.scroll(region);
      await settle();
      const chip = screen.getByRole('button', { name: 'Inspect Bash: pytest -q' });
      chip.focus();
      fireEvent.click(chip, { detail: 0 });
      const inspector = await screen.findByRole('dialog', { name: 'Step details' });
      expect(region.closest('[inert]')).not.toBeNull();
      expect(hidden()).toBe(false);
      resizeTranscript();
      await settle();
      fireEvent.click(within(inspector).getByRole('button', { name: 'Close details' }));
      await settle();
      await waitFor(() => expect(chip).toHaveFocus());
      expect(region.closest('[inert]')).toBeNull();
      expect(region.scrollTop).toBe(550);
      expect(cancelAgentJob).not.toHaveBeenCalled();
    });
  });

  describe('the to-dos and subagents pane', () => {
    const [WINDOW, SUBAGENTS] = [{ name: 'To-dos pane' }, { name: 'Subagents pane' }];
    const NO_TODOS = 'The agent has not listed any to-dos in this run.';
    const open = (list: 'to-dos' | 'subagents' = 'to-dos') =>
      fireEvent.click(screen.getByRole('button', { name: `Show ${list}` }));
    function activityEvents(
      subject = 'Implement the activity window',
      attemptNo = 1,
    ): AgentJob['events'] {
      return [
        {
          kind: 'tool_use',
          tool: 'update_plan',
          detail: 'Update the plan',
          input: {
            plan: [
              { step: 'Inspect the transcript events', status: 'completed' },
              { step: subject, status: 'in_progress' },
            ],
          },
          resultState: 'received',
          output: ['Plan updated'],
          attemptNo,
          sourceEventId: attemptNo * 10 + 1,
        },
        {
          kind: 'tool_use',
          tool: 'spawn_agent',
          id: `spawn-review-${attemptNo}`,
          detail: 'Review window interactions',
          input: {
            task_name: 'Review window interactions',
            message: 'Check focus restoration and floating layout.',
          },
          output: [
            JSON.stringify({
              agent_id: `agent-ui-review-${attemptNo}`,
              agents_states: { [`agent-ui-review-${attemptNo}`]: { status: 'running' } },
            }),
          ],
          resultState: 'received',
          attemptNo,
          sourceEventId: attemptNo * 10 + 2,
        },
      ];
    }

    it('opens beside the transcript when asked and renders only populated sections', () => {
      const view = render(<JobDetail job={makeJob({ events: activityEvents() })} />);

      expect(screen.queryByRole('region', WINDOW)).not.toBeInTheDocument();
      open();
      const activity = screen.getByRole('region', WINDOW);
      expect(activity).toHaveAttribute('id', 'job-activity-window');
      expect(activity).not.toHaveClass('absolute');
      expect(activity.style.getPropertyValue('--job-activity-width')).toBe('360px');
      expect(screen.getByRole('region', { name: 'Task progress' })).toBeVisible();
      const details = within(activity).getByRole('region', { name: 'To-dos details' });
      expect(details).toHaveAttribute('tabindex', '0');
      details.focus();
      expect(details).toHaveFocus();
      expect(within(activity).getByText('Implement the activity window')).toBeVisible();
      expect(within(activity).getByText('1 of 2 marked completed')).toBeVisible();
      expect(within(activity).queryByText(/agent-ui-review-1/)).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Hide to-dos' })).toHaveTextContent('1/2');
      open('subagents');
      expect(screen.queryByRole('region', WINDOW)).not.toBeInTheDocument();
      const agents = screen.getByRole('region', SUBAGENTS);
      // The id appears once as the launch target and once as its recorded state row.
      expect(within(agents).getAllByText(/agent-ui-review-1/)).toHaveLength(2);
      expect(screen.getByRole('button', { name: 'Hide subagents' })).toHaveTextContent('1');
      open();
      expect(screen.queryByRole('region', { name: 'To-do activity' })).not.toBeInTheDocument();
      expect(screen.queryByRole('region', { name: 'Subagent activity' })).not.toBeInTheDocument();

      view.rerender(<JobDetail job={makeJob({ events: activityEvents().slice(0, 1) })} />);
      expect(screen.getByRole('region', WINDOW)).toBeVisible();
      expect(screen.queryByRole('button', { name: /^(Show|Hide) subagents$/ })).toBeNull();
      view.rerender(<JobDetail job={makeJob({ events: activityEvents().slice(1) })} />);
      expect(screen.getByRole('region', WINDOW)).toHaveTextContent(NO_TODOS);
      open('subagents');
      expect(screen.getByRole('region', SUBAGENTS)).toBeVisible();
    });

    it('shows the to-dos toggle at zero, and no subagents toggle, when recorded activity is empty', () => {
      const job = makeJob({
        events: [
          {
            kind: 'tool_use',
            tool: 'update_plan',
            detail: 'Empty plan',
            input: { plan: [] },
            attemptNo: 1,
          },
          {
            kind: 'tool_use',
            tool: 'list_agents',
            detail: 'No agents',
            input: {},
            output: [JSON.stringify({ agents_states: {} })],
            resultState: 'received',
            attemptNo: 1,
          },
        ],
      });
      const view = render(<JobDetail job={job} />);

      expect(screen.queryByRole('region', WINDOW)).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Show to-dos' })).toHaveTextContent('0/0');
      expect(screen.queryByRole('button', { name: /^(Show|Hide) subagents$/ })).toBeNull();
      open();
      expect(screen.getByRole('region', WINDOW)).toHaveTextContent(NO_TODOS);
      fireEvent.click(screen.getByRole('button', { name: 'Hide to-dos' }));

      view.rerender(<JobDetail job={{ ...job, events: activityEvents() }} />);
      expect(screen.queryByRole('region', WINDOW)).not.toBeInTheDocument();
      open();
      expect(screen.getByRole('region', WINDOW)).toBeVisible();
      // The open pane stays when the to-dos go, with the toggle back at zero.
      view.rerender(<JobDetail job={job} />);
      expect(screen.getByRole('region', WINDOW)).toHaveTextContent(NO_TODOS);
      expect(screen.getByRole('button', { name: 'Hide to-dos' })).toHaveTextContent('0/0');
    });

    it('closes, reopens, and returns focus without stopping the task', () => {
      render(<JobDetail job={makeJob({ events: activityEvents() })} />);

      const toggle = screen.getByRole('button', { name: 'Show to-dos' });
      expect(toggle).toHaveAttribute('aria-controls', 'job-activity-window');
      expect(toggle).toHaveAttribute('aria-expanded', 'false');
      fireEvent.click(toggle);
      expect(toggle).toHaveAttribute('aria-expanded', 'true');
      const close = within(screen.getByRole('region', WINDOW)).getByRole('button', {
        name: 'Close to-dos',
      });
      close.focus();
      fireEvent.click(close);
      expect(screen.queryByRole('region', WINDOW)).not.toBeInTheDocument();
      expect(toggle).toHaveFocus();

      fireEvent.click(toggle);
      const reopenedClose = within(screen.getByRole('region', WINDOW)).getByRole('button', {
        name: 'Close to-dos',
      });
      reopenedClose.focus();
      fireEvent.keyDown(reopenedClose, { key: 'Escape' });
      expect(screen.queryByRole('region', WINDOW)).not.toBeInTheDocument();
      expect(toggle).toHaveFocus();
      expect(cancelAgentJob).not.toHaveBeenCalled();
    });

    it('follows the selected attempt instead of mixing activity', () => {
      render(
        <JobDetail
          job={makeJob({
            state: 'done',
            currentAttemptNo: 2,
            attempts: [
              { no: 1, status: 'superseded' },
              { no: 2, status: 'finished' },
            ],
            events: [
              ...activityEvents('Superseded implementation plan', 1),
              ...activityEvents('Current implementation plan', 2),
            ],
          })}
        />,
      );

      open();
      let activity = screen.getByRole('region', WINDOW);
      expect(within(activity).getByText('Current implementation plan')).toBeVisible();
      expect(
        within(activity).queryByText('Superseded implementation plan'),
      ).not.toBeInTheDocument();
      fireEvent.click(screen.getByText('Execution history (2)'));
      fireEvent.click(screen.getByRole('button', { name: '1 · superseded' }));
      activity = screen.getByRole('region', WINDOW);
      expect(within(activity).getByText('Superseded implementation plan')).toBeVisible();
      expect(within(activity).queryByText('Current implementation plan')).not.toBeInTheDocument();
    });

    it('shows a subagent’s conversation in place of the chat and returns to it', () => {
      const record = (id: number, type: string, payload: Record<string, unknown>) =>
        storedOnClock(id, type, payload, { job_id: 'ajob_1' });
      render(
        <JobDetail
          job={makeJob({ events: activityEvents() })}
          events={
            [
              record(12, 'tool_use', {
                id: 'spawn-review-1',
                name: 'spawn_agent',
                input: { task_name: 'Review window interactions' },
              }),
              record(13, 'message', {
                text: 'Focus returns to the toggle.',
                agent_thread_id: 'agent-ui-review-1',
              }),
              record(14, 'message', { text: 'The main agent’s own reply' }),
            ] as never
          }
        />,
      );

      open('subagents');
      const panel = screen.getByRole('region', SUBAGENTS);
      const card = within(panel)
        .getByRole('region', { name: 'Subagents details' })
        .querySelector('li')!;
      fireEvent.click(within(card).getByText('Prompt'));
      expect(screen.queryByRole('region', { name: /^Subagent: / })).not.toBeInTheDocument();

      fireEvent.click(within(card).getByText('Review window interactions'));
      const view = screen.getByRole('region', { name: 'Subagent: Review window interactions' });
      expect(screen.getByRole('button', { name: '← Back to main agent' })).toHaveFocus();
      expect(view).toHaveTextContent('Check focus restoration and floating layout.');
      expect(view).toHaveTextContent('Focus returns to the toggle.');
      expect(view).not.toHaveTextContent('The main agent’s own reply');
      expect(card).toHaveAttribute('aria-current', 'true');
      expect(card).toHaveTextContent('Current');
      expect(within(card).queryByRole('button', { name: /^Switch to subagent: / })).toBeNull();
      expect(screen.queryByRole('textbox', { name: 'Add a follow-up' })).not.toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: '← Back to main agent' }));
      expect(screen.queryByRole('region', { name: /^Subagent: / })).not.toBeInTheDocument();
      expect(screen.getByRole('textbox', { name: 'Add a follow-up' })).toBeInTheDocument();

      fireEvent.click(within(panel).getByRole('button', { name: /^Switch to subagent: / }));
      fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
      fireEvent.click(screen.getByRole('button', { name: 'chat' }));
      expect(
        screen.getByRole('region', { name: 'Subagent: Review window interactions' }),
      ).toBeInTheDocument();
    });

    it('opens an earlier turn’s subagent from its call and keeps it for the trajectory tab', async () => {
      const record = (
        id: number,
        jobId: string,
        turnNo: number,
        event_type: string,
        payload: Record<string, unknown>,
      ) =>
        storedOnClock(id, event_type, payload, {
          job_id: jobId,
          turn_no: turnNo,
          attempt_id: turnNo * 10,
        });
      const launch = {
        id: 'toolu_audit',
        name: 'Agent',
        input: { description: 'Audit old code', prompt: 'Look for dead code.' },
      };
      showStandardActivity();
      render(
        <JobDetail
          userId={READER}
          job={makeJob({
            turnNo: 2,
            historyTurns: [
              {
                jobId: 'ajob_0',
                turnNo: 1,
                forkable: false,
                state: 'done',
                messages: [],
                events: [
                  {
                    kind: 'tool_use',
                    tool: 'Agent',
                    id: 'toolu_audit',
                    detail: 'Audit old code',
                    input: launch.input,
                    resultState: 'received',
                    output: ['Dead code is in src/dead.ts'],
                    attemptNo: 1,
                    sourceEventId: 501,
                  },
                  { kind: 'message', text: 'Main agent summary', attemptNo: 1 },
                ],
              },
            ],
          })}
          threadJobs={[
            jobRow({ id: 'ajob_0', state: 'succeeded', turn_no: 1, current_attempt_id: 10 }),
            jobRow({ id: 'ajob_1', state: 'running', turn_no: 2, current_attempt_id: 20 }),
          ]}
          events={
            [
              record(501, 'ajob_0', 1, 'tool_use', launch),
              record(502, 'ajob_0', 1, 'tool_use', {
                id: 'toolu_dead_read',
                name: 'Read',
                input: { file_path: 'src/dead.ts' },
                parent_tool_use_id: 'toolu_audit',
              }),
              record(503, 'ajob_0', 1, 'message', {
                text: 'Unused helpers remain in src/dead.ts.',
                parent_tool_use_id: 'toolu_audit',
              }),
              record(504, 'ajob_0', 1, 'message', { text: 'Main agent summary' }),
              record(505, 'ajob_1', 2, 'tool_use', {
                id: 'toolu_tests',
                name: 'Bash',
                input: { command: 'pytest -q' },
              }),
            ] as never
          }
        />,
      );

      fireEvent.click(screen.getByRole('button', { name: 'Switch to subagent: Audit old code' }));
      const view = screen.getByRole('region', { name: 'Subagent: Audit old code' });
      expect(view).toHaveTextContent('Look for dead code.');
      expect(view).toHaveTextContent('Unused helpers remain in src/dead.ts.');
      expect(view).not.toHaveTextContent('Main agent summary');
      expect(screen.queryByRole('textbox', { name: 'Add a follow-up' })).not.toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
      const filter = await screen.findByRole('combobox', { name: 'Show steps from' });
      expect(filter).toHaveTextContent('Run 1 · Audit old code');
      const trajectory = screen.getByRole('region', { name: 'Trajectory' });
      expect(trajectory).toHaveTextContent('src/dead.ts');
      expect(trajectory).toHaveTextContent('Unused helpers remain');
      expect(trajectory).not.toHaveTextContent('pytest -q');
      expect(trajectory).not.toHaveTextContent('Main agent summary');

      chooseOption(filter, 'All agents');
      expect(screen.getByRole('region', { name: 'Trajectory' })).toHaveTextContent('pytest -q');
      fireEvent.click(screen.getByRole('button', { name: 'chat' }));
      expect(screen.queryByRole('region', { name: /^Subagent: / })).not.toBeInTheDocument();
      expect(screen.getByRole('textbox', { name: 'Add a follow-up' })).toBeInTheDocument();
    });
  });

  it('initializes terminal and file panels only when selected and preserves them across closing', async () => {
    vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
      if (path === '') {
        return {
          path: '',
          kind: 'directory',
          entries: [{ name: 'preview.txt', path: 'preview.txt', kind: 'file' }],
        };
      }
      return {
        path,
        kind: 'file',
        content: 'retained preview',
        size: 16,
        binary: false,
        truncated: false,
      };
    });
    render(<JobDetail job={makeJob({ state: 'done', threadId: 'retained-thread' })} />);

    expect(screen.queryByLabelText('Workspace terminal')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Workspace files')).not.toBeInTheDocument();
    expect(listAgentTerminals).not.toHaveBeenCalled();
    expect(getAgentJobFiles).not.toHaveBeenCalled();

    openWorkspace();
    expect(screen.queryByLabelText('Workspace terminal')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Workspace files')).not.toBeInTheDocument();
    expect(listAgentTerminals).not.toHaveBeenCalled();
    expect(getAgentJobFiles).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('tab', { name: 'Terminal' }));
    const terminal = await screen.findByLabelText('Workspace terminal');
    await waitFor(() => expect(listAgentTerminals).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
    expect(screen.getByLabelText('Workspace terminal')).toBe(terminal);
    expect(terminal).not.toBeVisible();
    openWorkspace();
    expect(screen.getByLabelText('Workspace terminal')).toBe(terminal);
    expect(terminal).toBeVisible();
    expect(listAgentTerminals).toHaveBeenCalledTimes(1);
    expect(getAgentJobFiles).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('tab', { name: 'Files' }));
    const files = await screen.findByLabelText('Workspace files');
    fireEvent.click(await within(files).findByRole('button', { name: /preview.txt/ }));
    await waitFor(() => expect(files).toHaveTextContent('retained preview'));
    fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
    expect(screen.getByLabelText('Workspace files')).toBe(files);
    expect(files).not.toBeVisible();
    openWorkspace();
    expect(screen.getByLabelText('Workspace files')).toBe(files);
    expect(files).toBeVisible();
    expect(getAgentJobFiles).toHaveBeenLastCalledWith('ajob_1', 'preview.txt');
    await waitFor(() => expect(files).toHaveTextContent('retained preview'));
  });

  it.each(['thread', 'account'] as const)(
    'defers the new workspace and clears initialized panels when its %s changes',
    async (scope) => {
      const job = makeJob({ state: 'done', threadId: 'initial-thread' });
      const { rerender } = render(<JobDetail job={job} userId="initial-owner" />);
      openWorkspace();
      fireEvent.click(screen.getByRole('tab', { name: 'Terminal' }));
      const terminal = await screen.findByLabelText('Workspace terminal');
      await waitFor(() => expect(listAgentTerminals).toHaveBeenCalledTimes(1));

      rerender(
        <JobDetail
          job={scope === 'thread' ? { ...job, threadId: 'new-thread' } : job}
          userId={scope === 'account' ? 'new-owner' : 'initial-owner'}
        />,
      );
      expect(terminal).not.toBeInTheDocument();
      expect(screen.queryByLabelText('Workspace terminal')).not.toBeInTheDocument();
      expect(screen.queryByLabelText('Workspace files')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Open workspace' })).toHaveAttribute(
        'aria-expanded',
        'false',
      );
      expect(listAgentTerminals).toHaveBeenCalledTimes(1);
      expect(getAgentJobFiles).not.toHaveBeenCalled();

      rerender(<JobDetail job={job} userId="initial-owner" />);
      expect(screen.getByRole('button', { name: 'Open workspace' })).toHaveAttribute(
        'aria-expanded',
        'false',
      );
      expect(screen.queryByLabelText('Workspace terminal')).not.toBeInTheDocument();
      expect(listAgentTerminals).toHaveBeenCalledTimes(1);
    },
  );

  it('opens and closes from a stable control while preserving the selected tab', () => {
    render(<JobDetail job={makeJob()} />);

    const task = screen.getByRole('region', { name: 'Task progress' });
    const workspaceButton = screen.getByRole('button', { name: 'Open workspace' });
    const headerLayout = workspaceButton.parentElement;
    const header = workspaceButton.closest('header')!;
    const runViews = within(header).getByRole('navigation', { name: 'Run views' });
    expect(within(header).getByRole('heading', { level: 1 })).toHaveTextContent(makeJob().title);
    expect(workspaceButton).toHaveAttribute('aria-keyshortcuts', 'Control+J');
    expect(within(runViews).getByRole('button', { name: 'chat' })).toBeVisible();
    expect(within(runViews).getByRole('button', { name: 'trajectory' })).toBeVisible();
    expect(workspaceButton).not.toHaveClass('bg-surface-hover');
    fireEvent.click(workspaceButton);

    const closeButton = screen.getByRole('button', { name: 'Close workspace' });
    expect(closeButton).toBe(workspaceButton);
    expect(closeButton.parentElement).toBe(headerLayout);
    expect(closeButton.closest('header')).toBe(header);
    expect(within(header).getByRole('navigation', { name: 'Run views' })).toBe(runViews);
    expect(closeButton).toHaveTextContent('');
    expect(closeButton).toHaveAttribute('aria-expanded', 'true');
    expect(closeButton).toHaveAttribute('aria-controls', 'job-workspace-pane');
    expect(closeButton).toHaveClass('bg-surface-hover', 'text-foreground');
    const workspacePane = screen.getByRole('region', { name: 'Task workspace' });
    expect(workspacePane).toHaveClass('flex');
    expect(workspacePane).not.toHaveClass('hidden');
    expect(screen.getByRole('tab', { name: /Git/ })).toHaveAttribute('aria-selected', 'true');
    expect(task).toBeInTheDocument();
    expect(task).toHaveClass('flex', 'overflow-y-auto');
    expect(workspacePane).toHaveClass('overflow-hidden', 'lg:w-[var(--job-workspace-width)]');

    const terminalTab = screen.getByRole('tab', { name: 'Terminal' });
    fireEvent.click(terminalTab);
    expect(terminalTab).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(terminalTab);
    expect(terminalTab).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('region', { name: 'Task workspace' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
    const reopenButton = screen.getByRole('button', { name: 'Open workspace' });
    expect(reopenButton).toBe(workspaceButton);
    expect(reopenButton.parentElement).toBe(headerLayout);
    expect(reopenButton.closest('header')).toBe(header);
    expect(within(header).getByRole('navigation', { name: 'Run views' })).toBe(runViews);
    expect(reopenButton).toHaveTextContent('');
    expect(reopenButton).toHaveAttribute('aria-expanded', 'false');
    expect(workspacePane).toHaveClass('hidden');
    expect(workspacePane).not.toHaveClass('flex');
    expect(screen.queryByRole('region', { name: 'Task workspace' })).not.toBeInTheDocument();

    openWorkspace();
    expect(screen.getByRole('tab', { name: 'Terminal' })).toHaveAttribute('aria-selected', 'true');
  });

  it('updates the workspace shortcut and hint live and can disable the chord', () => {
    const userId = 'workspace-shortcuts-user';
    const settings = renderHook(() => useKeyboardShortcuts(userId));
    render(<JobDetail userId={userId} job={makeJob()} />);
    act(() =>
      settings.result.current[1]({
        ...DEFAULT_KEYBOARD_SHORTCUTS,
        workspace: { key: 'e', shift: true },
      }),
    );
    const toggle = screen.getByRole('button', { name: 'Open workspace' });
    expect(toggle).toHaveAttribute('aria-keyshortcuts', 'Control+Shift+E');
    expect(toggle).toHaveAccessibleDescription('');
    expect(fireEvent.keyDown(window, { key: 'j', ctrlKey: true })).toBe(true);
    fireEvent.keyDown(window, { key: 'E', ctrlKey: true, shiftKey: true });
    expect(screen.getByRole('region', { name: 'Task workspace' })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'E', ctrlKey: true, shiftKey: true });
    act(() => settings.result.current[1]({ ...DEFAULT_KEYBOARD_SHORTCUTS, workspace: null }));
    expect(toggle).not.toHaveAttribute('aria-keyshortcuts');
    expect(fireEvent.keyDown(window, { key: 'E', ctrlKey: true, shiftKey: true })).toBe(true);
    expect(screen.queryByRole('region', { name: 'Task workspace' })).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(screen.getByRole('region', { name: 'Task workspace' })).toBeInTheDocument();
  });

  it.each([
    ['MacIntel', { key: 'j', metaKey: true }],
    ['Win32', { key: 'J', ctrlKey: true }],
  ])('toggles the workspace and ignores repeats on %s: %j', (platform, chord) => {
    onPlatform(platform);
    render(<JobDetail job={makeJob()} />);

    expect(fireEvent.keyDown(window, chord)).toBe(false);
    expect(screen.getByRole('button', { name: 'Close workspace' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getByRole('region', { name: 'Task workspace' })).toBeInTheDocument();

    expect(fireEvent.keyDown(window, { ...chord, repeat: true })).toBe(false);
    expect(screen.getByRole('region', { name: 'Task workspace' })).toBeInTheDocument();

    expect(fireEvent.keyDown(window, chord)).toBe(false);
    expect(screen.getByRole('button', { name: 'Open workspace' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(screen.queryByRole('region', { name: 'Task workspace' })).not.toBeInTheDocument();

    expect(fireEvent.keyDown(window, { ...chord, repeat: true })).toBe(false);
    expect(screen.queryByRole('region', { name: 'Task workspace' })).not.toBeInTheDocument();
  });

  it('preserves the selected Files tab when toggled with the keyboard and button', () => {
    render(<JobDetail job={makeJob({ state: 'done' })} />);
    openWorkspace();
    const workspaceTabs = within(screen.getByRole('tablist', { name: 'Workspace views' }));
    fireEvent.click(workspaceTabs.getByRole('tab', { name: /^Files/ }));

    fireEvent.keyDown(window, { key: 'j', ctrlKey: true });
    expect(screen.queryByRole('region', { name: 'Task workspace' })).not.toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'j', ctrlKey: true });
    expect(workspaceTabs.getByRole('tab', { name: /^Files/ })).toHaveAttribute(
      'aria-selected',
      'true',
    );

    fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
    fireEvent.keyDown(window, { key: 'j', ctrlKey: true });
    expect(workspaceTabs.getByRole('tab', { name: /^Files/ })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it.each([
    { key: 'j' },
    { key: 'j', metaKey: true },
    { key: 'j', ctrlKey: true, shiftKey: true },
    { key: 'b', ctrlKey: true },
  ])('leaves nonmatching keyboard input alone: %j', (chord) => {
    render(<JobDetail job={makeJob()} />);

    expect(fireEvent.keyDown(window, chord)).toBe(true);
    expect(screen.queryByRole('region', { name: 'Task workspace' })).not.toBeInTheDocument();
  });

  it('captures the workspace shortcut before a focused editor consumes it', () => {
    onPlatform('Win32');
    render(<JobDetail job={makeJob()} />);
    const composer = screen.getByLabelText('Add a follow-up');
    // Terminal/editor handlers may stop bubbling or forward Ctrl+J as a newline.
    const editorKeyDown = vi.fn((event: KeyboardEvent) => event.stopPropagation());
    composer.addEventListener('keydown', editorKeyDown);
    composer.focus();

    try {
      expect(fireEvent.keyDown(composer, { key: 'j', ctrlKey: true })).toBe(false);
      expect(screen.getByRole('region', { name: 'Task workspace' })).toBeInTheDocument();
      expect(fireEvent.keyDown(composer, { key: 'j', ctrlKey: true, repeat: true })).toBe(false);
      expect(editorKeyDown).not.toHaveBeenCalled();

      expect(fireEvent.keyDown(composer, { key: 'j' })).toBe(true);
      expect(editorKeyDown).toHaveBeenCalledOnce();
      expect(screen.getByRole('region', { name: 'Task workspace' })).toBeInTheDocument();
    } finally {
      composer.removeEventListener('keydown', editorKeyDown);
    }
  });

  it('removes the workspace shortcut when leaving the task', () => {
    const { unmount } = render(<JobDetail job={makeJob()} />);
    unmount();

    expect(fireEvent.keyDown(window, { key: 'j', metaKey: true })).toBe(true);
    expect(fireEvent.keyDown(window, { key: 'j', ctrlKey: true })).toBe(true);
  });

  it('resizes the workspace pane by dragging the seam, and remembers the width', () => {
    render(<JobDetail job={makeJob()} />);

    expect(screen.queryByRole('separator', { name: 'Resize workspace' })).not.toBeInTheDocument();
    openWorkspace();

    const pane = screen.getByRole('region', { name: 'Task workspace' });
    const seam = screen.getByRole('separator', { name: 'Resize workspace' });
    expect(seam).toHaveAttribute('aria-controls', 'job-workspace-pane');
    expect(pane.style.getPropertyValue('--job-workspace-width')).toBe('560px');

    fireEvent.pointerDown(seam, { button: 0, clientX: 800 });
    fireEvent.pointerMove(window, { clientX: 700 });
    fireEvent.pointerUp(window, { clientX: 700 });

    expect(pane.style.getPropertyValue('--job-workspace-width')).toBe('660px');
    expect(window.localStorage.getItem(WORKSPACE_WIDTH_STORAGE_KEY)).toBe('660');

    cleanup();
    render(<JobDetail job={makeJob()} />);
    openWorkspace();

    expect(
      screen
        .getByRole('region', { name: 'Task workspace' })
        .style.getPropertyValue('--job-workspace-width'),
    ).toBe('660px');
  });

  it('shows a selectable diff-first Git workspace with review and commit tabs', async () => {
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          prUrl: 'https://github.com/owner/repository/pull/44',
        })}
      />,
    );

    openWorkspace();

    await waitFor(() =>
      expect(screen.getByLabelText('Git workspace')).toHaveTextContent('Workspace not ready'),
    );
    expect(screen.getByLabelText('Git workspace')).toHaveTextContent('src/example.ts');
    fireEvent.click(screen.getByRole('tab', { name: 'review' }));
    expect(screen.getByRole('link', { name: 'Open pull request' })).toHaveAttribute(
      'href',
      'https://github.com/owner/repository/pull/44',
    );
    fireEvent.click(screen.getByRole('tab', { name: 'diff' }));
    expect(screen.getByText('+fixed')).toBeInTheDocument();
    await waitFor(() => expect(getAgentJobGit).toHaveBeenCalledWith('ajob_1'));
  });

  it('lists a file that became a symlink once, with both halves of its change', async () => {
    // Git writes a change of file type as a deletion and a creation under one
    // name. Read as two files they shared one key, and selecting by name
    // could never show the second: what the path holds now.
    vi.mocked(getAgentJobGit).mockResolvedValue({
      available: true,
      branch: 'agent/ajob_1',
      changes: [],
      patch: [
        'diff --git a/config.yml b/config.yml',
        'deleted file mode 100644',
        'index a52e282..0000000',
        '--- a/config.yml',
        '+++ /dev/null',
        '@@ -1 +0,0 @@',
        '-plain text',
        'diff --git a/config.yml b/config.yml',
        'new file mode 120000',
        'index 0000000..0190743',
        '--- /dev/null',
        '+++ b/config.yml',
        '@@ -0,0 +1 @@',
        '+shared/config.yml',
        '\\ No newline at end of file',
      ].join('\n'),
      commits: [],
    });
    render(<JobDetail job={makeJob({ state: 'done' })} />);
    openWorkspace();

    const git = screen.getByLabelText('Git workspace');
    await waitFor(() => expect(within(git).getByText('-plain text')).toBeInTheDocument());
    expect(optionNames(within(git).getByRole('combobox', { name: 'Jump to a file' }))).toEqual([
      'config.yml (+1 −1)',
    ]);
    expect(within(git).getByText('+shared/config.yml')).toBeInTheDocument();
  });

  it('navigates Git views from the keyboard and associates the selected panel', async () => {
    render(<JobDetail job={makeJob({ state: 'done' })} />);
    openWorkspace();
    const tabs = within(screen.getByRole('tablist', { name: 'Git views' })).getAllByRole('tab');
    tabs[0].focus();
    expect(tabs.filter((tab) => tab.tabIndex === 0)).toEqual([tabs[0]]);
    fireEvent.keyDown(tabs[0], { key: 'ArrowLeft' });
    expect(tabs[2]).toHaveFocus();
    expect(tabs[2]).toHaveAttribute('aria-selected', 'true');
    expect(document.getElementById(tabs[2].getAttribute('aria-controls')!)).toHaveAttribute(
      'aria-labelledby',
      tabs[2].id,
    );
    fireEvent.keyDown(tabs[2], { key: 'Home' });
    expect(tabs[0]).toHaveFocus();
    fireEvent.keyDown(tabs[0], { key: 'ArrowRight' });
    expect(tabs[1]).toHaveFocus();
    fireEvent.keyDown(tabs[1], { key: 'End' });
    expect(tabs[2]).toHaveFocus();
  });

  it('jumps to full changed paths without a tall file list and exposes a keyboard-scrollable diff', async () => {
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          diffFileDetails: [
            {
              path: 'src/auth/index.ts',
              add: 1,
              del: 0,
              lines: [{ marker: 'add', text: '+auth' }],
            },
            { path: 'src/ui/index.ts', add: 1, del: 0, lines: [{ marker: 'add', text: '+ui' }] },
          ],
        })}
      />,
    );
    openWorkspace();
    const picker = screen.getByRole('combobox', { name: 'Jump to a file' });
    expect(optionNames(picker)).toEqual(['src/auth/index.ts (+1 −0)', 'src/ui/index.ts (+1 −0)']);
    chooseOption(picker, 'src/ui/index.ts (+1 −0)');
    const diff = screen.getByRole('region', { name: 'Diff for src/ui/index.ts' });
    expect(diff).toHaveTextContent('+ui');
    expect(diff).not.toHaveTextContent('+auth');
    expect(diff).toHaveAttribute('tabindex', '0');
  });

  it('returns to the conversation from the workspace without losing its selected view', async () => {
    render(<JobDetail job={makeJob({ state: 'done' })} />);
    const trigger = screen.getByRole('button', { name: 'Open workspace' });
    trigger.focus();
    fireEvent.click(trigger);
    fireEvent.click(
      within(screen.getByRole('tablist', { name: 'Workspace views' })).getByRole('tab', {
        name: 'Files',
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Close sidebar' }));
    expect(screen.queryByRole('region', { name: 'Task workspace' })).not.toBeInTheDocument();
    await waitFor(() => expect(trigger).toHaveFocus());
    fireEvent.click(trigger);
    expect(
      within(screen.getByRole('tablist', { name: 'Workspace views' })).getByRole('tab', {
        name: 'Files',
      }),
    ).toHaveAttribute('aria-selected', 'true');
  });

  it('says nothing in the Git header while the live workspace is still answering', async () => {
    const held = deferred<Awaited<ReturnType<typeof getAgentJobGit>>>();
    vi.mocked(getAgentJobGit).mockReset().mockReturnValue(held.promise);

    render(<JobDetail job={makeJob({ state: 'done' })} />);
    openWorkspace();

    const git = screen.getByLabelText('Git workspace');
    expect(within(git).getByRole('button', { name: 'Refreshing…' })).toBeDisabled();
    expect(git).not.toHaveTextContent('Loading');
    expect(git).not.toHaveTextContent('Unavailable');

    await act(async () => {
      held.resolve({
        available: true,
        branch: 'agent/ajob_1',
        changes: [],
        patch: '',
        commits: [],
      });
    });

    expect(within(git).getByRole('button', { name: 'Refresh' })).toBeEnabled();
    expect(git).toHaveTextContent('agent/ajob_1');
    expect(git).not.toHaveTextContent('Unavailable');
  });

  it('loads the terminal without warnings once the current workspace is ready', async () => {
    const view = render(
      <JobDetail
        job={makeJob({
          attempts: [
            { no: 1, status: 'superseded' },
            { no: 2, status: 'live' },
          ],
          currentAttemptNo: 2,
          state: 'queued',
          events: [{ kind: 'lifecycle', text: 'workspace_ready', attemptNo: 1 }],
        })}
      />,
    );

    openWorkspace();
    fireEvent.click(screen.getByRole('tab', { name: 'Terminal' }));

    const terminal = await screen.findByLabelText('Workspace terminal');
    expect(terminal).toHaveTextContent('Loading terminals…');
    expect(listAgentTerminals).not.toHaveBeenCalled();
    expect(within(terminal).queryByRole('note')).not.toBeInTheDocument();

    view.rerender(
      <JobDetail
        job={makeJob({
          events: [
            { kind: 'lifecycle', text: 'workspace_ready', attemptNo: 1 },
            { kind: 'lifecycle', text: 'started', attemptNo: 2 },
          ],
          attempts: [
            { no: 1, status: 'superseded' },
            { no: 2, status: 'live' },
          ],
          currentAttemptNo: 2,
        })}
      />,
    );
    expect(listAgentTerminals).not.toHaveBeenCalled();

    view.rerender(
      <JobDetail
        job={makeJob({
          events: [
            { kind: 'lifecycle', text: 'workspace_ready', attemptNo: 1 },
            { kind: 'lifecycle', text: 'started', attemptNo: 2 },
            { kind: 'lifecycle', text: 'workspace_ready', attemptNo: 2 },
          ],
          attempts: [
            { no: 1, status: 'superseded' },
            { no: 2, status: 'live' },
          ],
          currentAttemptNo: 2,
        })}
      />,
    );

    await waitFor(() => expect(listAgentTerminals).toHaveBeenCalledWith('ajob_1'));
    expect(terminal).not.toHaveTextContent('pytest -q');
    expect(terminal).not.toHaveTextContent('2 passed');
    expect(terminal).not.toHaveTextContent('Terminal input is available after the agent finishes');
    expect(within(terminal).queryByRole('note')).not.toBeInTheDocument();
    expect(within(terminal).getByRole('button', { name: 'New terminal' })).toBeEnabled();
    expect(listAgentTerminals).toHaveBeenCalledTimes(1);

    view.rerender(
      <JobDetail
        job={makeJob({
          events: [
            { kind: 'lifecycle', text: 'workspace_ready', attemptNo: 2 },
            { kind: 'lifecycle', text: 'workspace_finalizing', attemptNo: 2 },
          ],
          attempts: [
            { no: 1, status: 'superseded' },
            { no: 2, status: 'live' },
          ],
          currentAttemptNo: 2,
        })}
      />,
    );
    expect(terminal).toHaveTextContent('Loading terminals…');
    expect(within(terminal).queryByRole('note')).not.toBeInTheDocument();
  });

  it('loads terminals for settled jobs without requiring a checkout event', async () => {
    render(<JobDetail job={makeJob({ state: 'done', events: [] })} />);

    openWorkspace();
    fireEvent.click(screen.getByRole('tab', { name: 'Terminal' }));

    await waitFor(() => expect(listAgentTerminals).toHaveBeenCalledWith('ajob_1'));
    expect(screen.getByRole('button', { name: 'New terminal' })).toBeEnabled();
  });

  it('opens a changed text file and handles nullable file metadata', async () => {
    vi.mocked(getAgentJobFiles)
      .mockResolvedValueOnce({
        path: '',
        kind: 'directory',
        entries: [
          {
            name: 'notes.txt',
            path: 'notes.txt',
            kind: 'file',
            size: null,
            status: 'modified',
          },
        ],
      })
      .mockResolvedValueOnce({
        path: 'notes.txt',
        kind: 'file',
        content: '# Updated',
        size: null,
        binary: false,
        truncated: false,
        status: 'modified',
      });
    render(<JobDetail job={makeJob()} />);
    openWorkspace();
    fireEvent.click(screen.getByRole('tab', { name: 'Files' }));

    fireEvent.click(await screen.findByRole('button', { name: /notes\.txt/ }));

    expect(await screen.findByText('# Updated')).toBeInTheDocument();
    expect(screen.getByLabelText('Workspace files')).not.toHaveTextContent('null B');
  });

  it('reads a live workspace file without offering to edit it', async () => {
    vi.mocked(getAgentJobFiles)
      .mockResolvedValueOnce({
        path: '',
        kind: 'directory',
        entries: [{ name: 'notes.txt', path: 'notes.txt', kind: 'file' }],
        writable: true,
        source: 'workspace',
      })
      .mockResolvedValue({
        path: 'notes.txt',
        kind: 'file',
        content: '# Before',
        size: 8,
        binary: false,
        truncated: false,
        writable: true,
        source: 'workspace',
      });
    render(<JobDetail job={makeJob()} />);
    openWorkspace();
    fireEvent.click(screen.getByRole('tab', { name: 'Files' }));
    fireEvent.click(await screen.findByRole('button', { name: /notes\.txt/ }));

    const pane = screen.getByLabelText('Workspace files');
    await waitFor(() => expect(pane).toHaveTextContent('# Before'));
    expect(pane).not.toHaveTextContent('Live workspace');
    expect(screen.queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Edit notes.txt' })).not.toBeInTheDocument();
  });

  it('refreshes an open Files workspace once a running job finishes', async () => {
    vi.mocked(getAgentJobFiles).mockResolvedValue({ path: '', kind: 'directory', entries: [] });
    const { rerender } = render(<JobDetail job={makeJob({ state: 'running' })} />);
    openWorkspace();
    fireEvent.click(screen.getByRole('tab', { name: 'Files' }));
    await waitFor(() => expect(getAgentJobFiles).toHaveBeenCalledTimes(1));

    rerender(<JobDetail job={makeJob({ state: 'done' })} />);

    await waitFor(() => expect(getAgentJobFiles).toHaveBeenCalledTimes(2));
  });

  it.each(['conversation', 'account'] as const)(
    'clears the workspace preview and cached tree when the %s changes',
    async (scope) => {
      vi.mocked(getAgentJobFiles).mockImplementation(async (_jobId, path = '') => {
        if (path)
          return {
            path,
            kind: 'file',
            content: 'Previous workspace contents',
            size: 27,
            binary: false,
            truncated: false,
          };
        return {
          path: '',
          kind: 'directory',
          entries: [{ name: 'private.txt', path: 'private.txt', kind: 'file' }],
        };
      });
      const job = makeJob({ threadId: 'thread-1' });
      const { rerender } = render(<JobDetail job={job} userId="owner-1" />);
      openWorkspace();
      fireEvent.click(screen.getByRole('tab', { name: 'Files' }));
      fireEvent.click(await screen.findByRole('button', { name: /private\.txt/ }));
      await screen.findByText('Previous workspace contents');

      const held = deferred<AgentJobFilesApi>();
      vi.mocked(getAgentJobFiles).mockClear();
      vi.mocked(getAgentJobFiles).mockReturnValue(held.promise);
      const nextJob =
        scope === 'conversation' ? { ...job, id: 'ajob_2', threadId: 'thread-2' } : job;
      rerender(<JobDetail job={nextJob} userId={scope === 'account' ? 'owner-2' : 'owner-1'} />);

      expect(screen.queryByText('Previous workspace contents')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /private\.txt/ })).not.toBeInTheDocument();
      expect(getAgentJobFiles).not.toHaveBeenCalled();
      openWorkspace();
      fireEvent.click(screen.getByRole('tab', { name: 'Files' }));
      expect(getAgentJobFiles).toHaveBeenCalledExactlyOnceWith(nextJob.id, '');
      await act(async () => held.resolve({ path: '', kind: 'directory', entries: [] }));
    },
  );

  it('keeps the selected workspace file when a new turn opens in the same conversation', async () => {
    vi.mocked(getAgentJobFiles).mockImplementation(async (jobId, path = '') => {
      if (path)
        return {
          path,
          kind: 'file',
          content: jobId,
          size: jobId.length,
          binary: false,
          truncated: false,
        };
      return {
        path: '',
        kind: 'directory',
        entries: [{ name: 'notes.txt', path: 'notes.txt', kind: 'file' }],
      };
    });
    const job = makeJob({ threadId: 'thread-1' });
    const { rerender } = render(<JobDetail job={job} userId="owner-1" />);
    openWorkspace();
    fireEvent.click(screen.getByRole('tab', { name: 'Files' }));
    fireEvent.click(await screen.findByRole('button', { name: /notes\.txt/ }));
    await screen.findByText('ajob_1');

    rerender(<JobDetail job={{ ...job, id: 'ajob_2', turnNo: 2 }} userId="owner-1" />);

    await waitFor(() => expect(getAgentJobFiles).toHaveBeenCalledWith('ajob_2', 'notes.txt'));
    expect(await screen.findByText('ajob_2')).toBeInTheDocument();
  });

  it('copies a message to the clipboard', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    render(<JobDetail job={makeJob({ threadMessages: HISTORY })} />);

    fireEvent.click(screen.getAllByRole('button', { name: 'Copy message' })[0]);

    await waitFor(() => expect(writeText).toHaveBeenCalledWith('Earlier question'));
  });

  it('does not offer a follow-up after an admitted turn lost native context', () => {
    render(<JobDetail job={makeJob({ state: 'cancelled', contextStatus: 'lost' })} />);

    expect(screen.getByText(/stopped before it could save its session/i)).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Add a follow-up' })).toBeNull();
    expect(screen.queryByRole('button', { name: /^(Send|Queue)$/ })).toBeNull();
    expect(screen.queryByText(/restores any saved changes/i)).toBeNull();
  });

  it('does not fork the latest native turn from a superseded attempt view', () => {
    render(
      <JobDetail
        job={makeJob({
          state: 'done',
          sandboxId: 'asbx_1',
          workspaceShared: true,
          nativeForkAvailable: true,
          attempts: [
            { no: 1, status: 'superseded', note: 'lease expired' },
            { no: 2, status: 'finished' },
          ],
          currentAttemptNo: undefined,
          events: [
            { kind: 'message', text: 'Superseded answer', attemptNo: 1 },
            { kind: 'message', text: 'Final answer', attemptNo: 2 },
          ],
        })}
      />,
    );

    fireEvent.click(screen.getByText('Execution history (2)'));
    fireEvent.click(screen.getByRole('button', { name: '1 · superseded' }));
    expect(screen.queryByRole('button', { name: 'Fork from here' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '2 · finished' }));
    expect(screen.getByRole('button', { name: 'Fork from here' })).toBeInTheDocument();
  });

  describe('the goal command', () => {
    const OBJECTIVE = 'make the failing suite pass';

    async function composer(): Promise<HTMLElement> {
      render(
        <JobDetail
          job={makeJob({
            threadId: 'thread_9',
            goal: {
              objective: 'make `pytest` pass',
              state: 'active',
              revision: 4,
              roundsUsed: 2,
              maxRounds: 10,
            },
          })}
        />,
      );
      return screen.findByLabelText('Add a follow-up');
    }

    it('sets the conversation goal from /goal <objective>, without sending a message', async () => {
      vi.mocked(setAgentGoal).mockResolvedValue({
        revision: 5,
      });
      const box = await composer();
      fireEvent.change(box, { target: { value: `/goal ${OBJECTIVE}` } });
      fireEvent.keyDown(box, { key: 'Enter' });

      await waitFor(() =>
        expect(setAgentGoal).toHaveBeenCalledWith('thread_9', {
          goal: { objective: OBJECTIVE },
          // So a write from another tab is refused, not silently overwritten.
          revision: 4,
        }),
      );
      expect(vi.mocked(setAgentGoal).mock.calls[0][1].goal).not.toHaveProperty('max_rounds');
      expect(submitThreadMessage).not.toHaveBeenCalled();
      expect(navigation.push).not.toHaveBeenCalled();
      await waitFor(() => expect(box).toHaveValue(''));
    });

    it('reads the revision first when the conversation has no goal yet', async () => {
      vi.mocked(getAgentGoal).mockResolvedValue({ revision: 7 });
      vi.mocked(setAgentGoal).mockResolvedValue({
        revision: 8,
      });
      render(<JobDetail job={makeJob({ threadId: 'thread_9' })} />);
      const box = await screen.findByLabelText('Add a follow-up');
      fireEvent.change(box, { target: { value: `/goal ${OBJECTIVE}` } });
      fireEvent.keyDown(box, { key: 'Enter' });

      // A write with no revision would overwrite whatever is there.
      await waitFor(() => expect(getAgentGoal).toHaveBeenCalledWith('thread_9'));
      await waitFor(() =>
        expect(setAgentGoal).toHaveBeenCalledWith('thread_9', {
          goal: { objective: OBJECTIVE },
          revision: 7,
        }),
      );
    });

    it('asks for the objective when /goal carries none', async () => {
      const box = await composer();
      fireEvent.change(box, { target: { value: '/goal ' } });
      fireEvent.keyDown(box, { key: 'Enter' });

      expect(await screen.findByText(/Add what .done. means/)).toBeInTheDocument();
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(box).toHaveValue('/goal ');
      expect(setAgentGoal).not.toHaveBeenCalled();
      expect(submitThreadMessage).not.toHaveBeenCalled();
    });

    it('starts the command inside the box and keeps the caret there', async () => {
      // The menu's Goal row only writes the command into the message box.
      const box = await composer();
      fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
      fireEvent.click(within(screen.getByRole('menu')).getByRole('menuitem', { name: /Goal/ }));

      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(box).toHaveValue('/goal ');
      expect(box).toHaveFocus();
      expect(setAgentGoal).not.toHaveBeenCalled();
      expect(submitThreadMessage).not.toHaveBeenCalled();
    });

    it('keeps the command in the box when the write is refused', async () => {
      vi.mocked(setAgentGoal).mockRejectedValue(new Error('goal service unavailable'));
      const box = await composer();
      fireEvent.change(box, { target: { value: `/goal ${OBJECTIVE}` } });
      fireEvent.keyDown(box, { key: 'Enter' });

      expect(await screen.findByRole('alert')).toHaveTextContent('goal service unavailable');
      expect(box).toHaveValue(`/goal ${OBJECTIVE}`);
      expect(submitThreadMessage).not.toHaveBeenCalled();
    });

    it('re-reads the conversation after a version conflict instead of overwriting', async () => {
      const onReload = vi.fn();
      vi.mocked(setAgentGoal).mockRejectedValue(
        new APIError('goal_revision_conflict', 'This goal changed while you were editing it.'),
      );
      render(
        <JobDetail
          job={makeJob({
            threadId: 'thread_9',
            goal: {
              objective: 'make `pytest` pass',
              state: 'active',
              revision: 4,
              roundsUsed: 2,
              maxRounds: 10,
            },
          })}
          onReload={onReload}
        />,
      );
      const box = await screen.findByLabelText('Add a follow-up');
      fireEvent.change(box, { target: { value: `/goal ${OBJECTIVE}` } });
      fireEvent.keyDown(box, { key: 'Enter' });

      await waitFor(() => expect(onReload).toHaveBeenCalled());
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'This goal changed while you were editing it.',
      );
    });

    it('does not clear a message typed while the command is in flight', async () => {
      // The write is a round trip. Anything typed during it is the owner's next
      // message, and a command that finished late must not delete it.
      const held = deferred<unknown>();
      vi.mocked(setAgentGoal).mockImplementation(() => held.promise as never);
      const box = await composer();
      fireEvent.change(box, { target: { value: `/goal ${OBJECTIVE}` } });
      fireEvent.keyDown(box, { key: 'Enter' });
      await waitFor(() => expect(setAgentGoal).toHaveBeenCalled());

      fireEvent.change(box, { target: { value: 'and then update the docs' } });
      await act(async () => {
        held.resolve({ thread_id: 'thread_9', goal: null, revision: 5 });
      });

      expect(box).toHaveValue('and then update the docs');
    });

    it('keeps goal-menu and editor Escape separate from the Stop shortcut', async () => {
      const box = await composer();
      const trigger = screen.getByRole('button', { name: 'Goal options' });
      fireEvent.click(trigger);
      fireEvent.keyDown(screen.getByRole('menuitem', { name: 'Edit goal' }), { key: 'Escape' });
      expect(screen.queryByRole('menu', { name: 'Goal options' })).not.toBeInTheDocument();
      expect(trigger).toHaveFocus();
      expect(cancelAgentJob).not.toHaveBeenCalled();

      fireEvent.click(trigger);
      fireEvent.click(screen.getByRole('menuitem', { name: 'Edit goal' }));
      // Escape also belongs to the editor when one of its buttons has focus.
      fireEvent.keyDown(screen.getByRole('button', { name: 'Save' }), { key: 'Escape' });
      expect(screen.queryByLabelText('Objective')).not.toBeInTheDocument();
      expect(cancelAgentJob).not.toHaveBeenCalled();
      expect(submitThreadMessage).not.toHaveBeenCalled();
      expect(box).toHaveValue('');

      fireEvent.keyDown(window, { key: 'Escape' });
      await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledWith('ajob_1'));
    });

    it('keeps editing outside the message form and returns focus after clearing', async () => {
      const box = await composer();
      fireEvent.change(box, { target: { value: 'my next message' } });
      const trigger = screen.getByRole('button', { name: 'Goal options' });
      fireEvent.click(trigger);
      fireEvent.click(screen.getByRole('menuitem', { name: 'Edit goal' }));
      const objective = screen.getByLabelText('Objective');
      expect(objective.closest('form')).toBeNull();
      fireEvent.keyDown(objective, { key: 'Enter' });
      expect(submitThreadMessage).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
      vi.mocked(clearAgentGoal).mockResolvedValue(undefined);
      fireEvent.click(trigger);
      fireEvent.click(screen.getByRole('menuitem', { name: 'Clear goal' }));
      fireEvent.click(screen.getByRole('button', { name: 'Clear goal' }));
      await waitFor(() => expect(box).toHaveFocus());
      expect(box).toHaveValue('my next message');
      expect(cancelAgentJob).not.toHaveBeenCalled();
    });

    it('never turns a menu dismissal into a stop', async () => {
      // Escape closes the menu; it must not also reach the header's Stop.
      const box = await composer();
      fireEvent.change(box, { target: { value: '/go' } });
      fireEvent.keyDown(box, { key: 'Escape' });
      expect(screen.queryByRole('listbox', { name: 'Commands' })).not.toBeInTheDocument();
      expect(cancelAgentJob).not.toHaveBeenCalled();

      fireEvent.keyDown(window, { key: 'Escape' });
      await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledWith('ajob_1'));
    });
  });
});

describe('the trajectory tab', () => {
  const STORED_CALL = [
    {
      id: 1,
      job_id: 'ajob_1',
      turn_no: 1,
      attempt_id: 1,
      seq: 1,
      event_type: 'tool_use',
      payload: { id: 't1', name: 'Bash', input: { command: 'pytest -q' } },
      created_at: '2026-08-19T10:00:00.000Z',
    },
    {
      id: 2,
      job_id: 'ajob_1',
      turn_no: 1,
      attempt_id: 1,
      seq: 2,
      event_type: 'tool_result',
      payload: { tool_use_id: 't1', content: '2 passed' },
      created_at: '2026-08-19T10:00:05.000Z',
    },
  ] as never;

  it('switches between the reading of the stream and the stream itself', async () => {
    const job = makeJob({ events: [{ kind: 'message', text: 'the build passes' }] });
    const stored = [
      {
        id: 1,
        attempt_id: 1,
        seq: 1,
        event_type: 'tool_use',
        payload: { id: 't1', name: 'Bash', detail: 'cargo build' },
        created_at: '2026-08-19T10:00:00.000Z',
      },
    ] as never;

    render(<JobDetail job={job} events={stored} />);

    expect(screen.queryByLabelText('Search steps')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));

    expect(await screen.findByLabelText('Search steps')).toBeInTheDocument();
    expect(screen.getByText('Bash')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'chat' }));

    expect(screen.queryByLabelText('Search steps')).toBeNull();
  });

  it('keeps one right-hand region: opening the workspace closes the details', async () => {
    render(<JobDetail job={makeJob()} events={STORED_CALL} />);

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    fireEvent.click(await screen.findByText('Bash'));
    await screen.findByRole('button', { name: 'Close details' });
    expect(screen.getByRole('region', { name: 'Step details' })).toBeInTheDocument();

    openWorkspace();

    expect(screen.queryByRole('region', { name: 'Step details' })).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Task workspace' })).toBeInTheDocument();

    fireEvent.click(await screen.findByText('Bash'));
    await screen.findByRole('button', { name: 'Close details' });

    expect(screen.getByRole('region', { name: 'Step details' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Task workspace' })).not.toBeInTheDocument();
  });

  it('opens the selected step in the right-hand region, not under the row, and closes it on Escape without also stopping the run', async () => {
    render(<JobDetail job={makeJob({ state: 'running' })} events={STORED_CALL} />);

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    fireEvent.click(await screen.findByText('Bash'));
    await screen.findByRole('button', { name: 'Close details' });

    const panel = screen.getByRole('region', { name: 'Step details' });
    // The turn's User input is step 1; its joined tool call/result is step 2.
    expect(await screen.findByText('user')).toBeInTheDocument();
    expect(within(panel).getByText(/Tool · Run 1 · Step 2/)).toBeInTheDocument();
    expect(within(panel).queryByRole('tab', { name: 'Schema' })).toBeNull();
    expect(within(panel).getByText(/2 passed/)).toBeInTheDocument();
    expect(screen.getAllByRole('tab')).toHaveLength(4);

    fireEvent.keyDown(document.body, { key: 'Escape' });

    expect(screen.queryByRole('region', { name: 'Step details' })).not.toBeInTheDocument();
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it('leaves Escape alone while the reader is typing', async () => {
    render(<JobDetail job={makeJob()} events={STORED_CALL} />);

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    fireEvent.click(await screen.findByText('Bash'));
    await screen.findByRole('button', { name: 'Close details' });

    const search = screen.getByLabelText('Search steps');
    search.focus();
    fireEvent.keyDown(search, { key: 'Escape' });

    expect(screen.getByRole('region', { name: 'Step details' })).toBeInTheDocument();
  });

  it('opens the turn the chat footer points at, even for an older turn', async () => {
    const job = makeJob({
      turnNo: 2,
      threadMessages: HISTORY,
      historyTurns: [
        {
          jobId: 'ajob_0',
          turnNo: 1,
          state: 'done',
          forkable: true,
          messages: HISTORY,
          events: [{ kind: 'message', text: 'Earlier answer' }],
        },
      ],
    });
    render(<JobDetail job={job} events={STORED_CALL} threadJobs={[]} />);

    fireEvent.click(
      within(screen.getByLabelText('Run 1')).getByRole('button', { name: 'View execution' }),
    );

    const panel = screen.getByRole('region', { name: 'Run details' });
    await within(panel).findByRole('button', { name: 'Close details' });
    expect(within(panel).getByRole('heading', { name: 'Run details' })).toBeInTheDocument();
    expect(within(panel).getByText('Run 1', { selector: 'header p' })).toBeInTheDocument();
  });

  it('closes the details when the reader goes back to the conversation', async () => {
    render(<JobDetail job={makeJob()} events={STORED_CALL} />);

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    fireEvent.click(await screen.findByText('Bash'));
    await screen.findByRole('button', { name: 'Close details' });
    fireEvent.click(screen.getByRole('button', { name: 'chat' }));

    expect(screen.queryByRole('region', { name: 'Step details' })).not.toBeInTheDocument();
  });
});

describe('sending a follow-up', () => {
  it('clears the composer of a chat opened again before its send answered', async () => {
    // The composer opened on coming back read the draft while the send was out; the answer must
    // clear it.
    localStorage.clear();
    const held = deferred<ThreadMessageResultApi>();
    vi.mocked(submitThreadMessage).mockClear().mockReturnValueOnce(held.promise);
    const job = makeJob({ state: 'done' });
    const left = render(<JobDetail job={job} userId="alice" />);
    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: 'and now the docs' },
    });
    fireEvent.click(screen.getByRole('button', { name: /^(Send|Queue)$/ }));
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(1));
    left.unmount();

    render(<JobDetail job={job} userId="alice" />);
    const box = screen.getByLabelText('Add a follow-up');
    expect(box).toHaveValue('and now the docs');
    await act(async () => held.resolve({ pending: null, job: { id: 'ajob_next' } } as never));

    expect(box).toHaveValue('');
  });
});

describe('conversation turn navigation', () => {
  const EARLIER_TURN = {
    jobId: 'ajob_0',
    turnNo: 1,
    state: 'done' as const,
    forkable: false,
    messages: [
      {
        id: 1,
        role: 'user' as const,
        content: 'Earlier question',
        jobId: 'ajob_0',
      },
      {
        id: 2,
        role: 'assistant' as const,
        content: 'Earlier answer',
        jobId: 'ajob_0',
      },
    ],
    events: [{ kind: 'message' as const, text: 'Earlier answer', attemptNo: 1, sourceEventId: 11 }],
  };

  function multiTurnJob(overrides: Partial<AgentJob> = {}) {
    return makeJob({ turnNo: 2, historyTurns: [EARLIER_TURN], ...overrides });
  }

  function forkableJob(historyForkable: boolean) {
    return multiTurnJob({
      state: 'done',
      sandboxId: 'asbx_1',
      workspaceShared: true,
      nativeForkAvailable: true,
      historyTurns: [{ ...EARLIER_TURN, forkable: historyForkable }],
    });
  }

  function renderNavigableChat() {
    const view = render(<JobDetail job={multiTurnJob()} />);
    // jsdom supplies no layout. Give the Chat a wide reading area so its
    // actual rail, rather than a separate directory, can be exercised.
    const region = screen.getByRole('region', { name: 'Task progress' });
    Object.defineProperty(region, 'clientWidth', { configurable: true, value: 1024 });
    Object.defineProperty(region, 'clientHeight', { configurable: true, value: 800 });
    return view;
  }

  it('lists exactly the turns the transcript renders, in order', async () => {
    renderNavigableChat();
    const rail = await screen.findByRole('navigation', { name: 'Runs in this task' });
    const marks = within(rail).getAllByRole('button');
    expect(marks).toHaveLength(2);
    expect(marks[0]).toHaveAccessibleName('Go to run 1');
    expect(marks[1]).toHaveAccessibleName('Go to run 2');
    fireEvent.focus(marks[0]);
    expect(screen.getByRole('tooltip')).toHaveTextContent('Earlier question');
    expect(screen.getByRole('tooltip')).toHaveTextContent('Earlier answer');
    // The turn being read is measured a frame after layout.
    await waitFor(() => expect(marks[1]).toHaveAttribute('aria-current', 'true'));
  });

  it('offers forking on a stored turn as soon as the API says it is ready', () => {
    // Only the native session became ready; a cache keyed on counts would keep serving a turn with
    // no Fork.
    const { container, rerender } = render(<JobDetail job={forkableJob(false)} />);
    const storedTurn = () => {
      const section = container.querySelector('[data-turn-key="ajob_0"]');
      if (section === null) throw new Error('the stored turn is not rendered');
      return within(section as HTMLElement);
    };
    expect(storedTurn().queryByRole('button', { name: 'Fork from here' })).not.toBeInTheDocument();

    rerender(<JobDetail job={forkableJob(true)} />);
    expect(storedTurn().getByRole('button', { name: 'Fork from here' })).toBeInTheDocument();
  });

  it('renders a stored row that changed without the list growing', () => {
    // The row count stays the same; only the row's content changes.
    const withOutput = {
      ...EARLIER_TURN,
      events: [
        {
          kind: 'tool_use' as const,
          tool: 'Bash',
          detail: 'pytest -q',
          output: ['711 tests passed in the stored turn'],
          attemptNo: 1,
          sourceEventId: 11,
        },
      ],
    };
    const withoutOutput = {
      ...withOutput,
      events: [{ ...withOutput.events[0], output: undefined }],
    };
    showStandardActivity();
    const { rerender } = render(
      <JobDetail job={multiTurnJob({ historyTurns: [withoutOutput] })} userId={READER} />,
    );
    const turn = within(screen.getByLabelText('Run 1'));
    const show = turn.getByRole('button', { name: 'Show tool call' });
    fireEvent.click(show);
    const details = () => within(document.getElementById(show.getAttribute('aria-controls')!)!);
    // Only a call of the running turn is still running.
    expect(details().getByText('Result not recorded')).toBeInTheDocument();

    rerender(<JobDetail job={multiTurnJob({ historyTurns: [withOutput] })} userId={READER} />);
    expect(turn.getByRole('button', { name: 'Hide tool call' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getByText('711 tests passed in the stored turn')).toBeInTheDocument();
    expect(details().queryByText('Result not recorded')).not.toBeInTheDocument();
  });

  it('anchors every rendered turn and row, and jumps inside the chat without navigating, forking or switching attempts', async () => {
    const { container } = renderNavigableChat();

    // The rail addresses turns by job id, the reading position by row.
    const turnKeys = [...container.querySelectorAll('[data-turn-key]')].map((element) =>
      element.getAttribute('data-turn-key'),
    );
    expect(turnKeys).toEqual(['ajob_0', 'ajob_1']);
    expect(container.querySelector('[data-block-key="ajob_0:m1"]')).not.toBeNull();
    expect(container.querySelector('[data-block-key="ajob_0:e11"]')).not.toBeNull();
    expect(container.querySelector('[data-block-key="ajob_1:prompt"]')).not.toBeNull();

    const rail = await screen.findByRole('navigation', { name: 'Runs in this task' });
    fireEvent.click(within(rail).getAllByRole('button')[0]);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(navigation.push).not.toHaveBeenCalled();
    expect(forkAgentJob).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.queryByText('That run could not be located.')).not.toBeInTheDocument(),
    );
  });

  it('takes the rail away with the Chat view', async () => {
    renderNavigableChat();
    expect(
      await screen.findByRole('navigation', { name: 'Runs in this task' }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    expect(screen.queryByRole('navigation', { name: 'Runs in this task' })).not.toBeInTheDocument();
  });
});
