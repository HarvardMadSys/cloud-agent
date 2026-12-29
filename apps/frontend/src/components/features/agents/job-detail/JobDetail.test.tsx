// @vitest-environment jsdom
import '@/test/jobDetailPage';

import { laterTurn, navigation } from '@/test/jobDetailPage';

import { TEST_CONNECTION, waitingBody } from '@/test/connectionConfig';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import {
  act,
  cleanup,
  createEvent,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  cancelAgentJob,
  forkAgentJob,
  getAgentJobThread,
  pauseAgentGoal,
  type AgentJobApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';

import { deleteAttachment, uploadAttachment } from '@/lib/api/attachments';
import {
  getThreadQueue,
  submitThreadMessage,
  type PendingMessageApi,
} from '@/lib/api/pendingMessages';

import { listThreadQuestions } from '@/lib/api/questions';
import { goalResponse, jobRow } from '@/test/agentJobs';

import { receiveHint } from '@/components/features/agents/agentPush';

import { JobDetail } from './JobDetail';

import { IDLE_QUEUE_POLL_MS } from '@/components/features/agents/composer/usePendingMessages';
import { watchPullRequestPrompt } from '@/components/features/agents/conversation/watchPullRequest';

import { listSkills } from '@/lib/api/skills';

import { deferred } from '@/test/deferred';

import { skillSummary } from '@/test/skills';
import { agentQuestion } from '@/test/responses';

import {
  addSideChat,
  emptyQueue,
  expectSent,
  makeJob,
  openWorkspace,
  resetJobDetailMocks,
  sideChatFixture,
} from '@/test/jobDetailTestFixtures';
import { loadPopupParts } from '@/test/popupParts';
import '@/test/composerParts';
import '../conversation/reviewPrompt';

beforeAll(loadPopupParts);

beforeEach(resetJobDetailMocks);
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
          questions: [agentQuestion({ id: 'latest-choice', question: 'Ready to continue?' })],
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
            agentQuestion({
              id: 'main-choice',
              header: 'Choice',
              question: 'Which change should we make?',
            }),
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
    await waitFor(() => expectSent('tabs-thread-2', 'Second draft'));
    fireEvent.click(screen.getByRole('tab', { name: 'Side chat' }));
    expect(screen.getByRole('textbox', { name: 'Message side chat' })).toHaveValue('First draft');
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Send side chat message' })).toBeEnabled(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Send side chat message' }));
    await waitFor(() => expectSent('tabs-thread-1', 'First draft'));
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
    const git = await screen.findByLabelText('Git workspace');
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
      const git = await screen.findByLabelText('Git workspace');
      fireEvent.click(within(git).getByRole('tab', { name: 'review' }));
      const watch = within(git).getByRole('button', { name: 'Watch PR and merge' });
      await act(async () => undefined);
      expect(watch).toHaveAttribute('aria-disabled', 'true');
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
    expect(watch).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(watch);
    expect(submitThreadMessage).not.toHaveBeenCalled();
    await act(async () => held.resolve(emptyQueue('original-thread', 'ajob_1')));
    await waitFor(() => expect(watch).toHaveAttribute('aria-disabled', 'false'));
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
    expect(watch).toHaveAttribute('aria-disabled', 'true');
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
    await waitFor(() => expect(watch).toHaveAttribute('aria-disabled', 'false'));
    const initialReads = vi.mocked(getThreadQueue).mock.calls.length;
    fireEvent.click(watch);

    expect(await screen.findByText('The conversation changed before watching')).toBeInTheDocument();
    await waitFor(() =>
      expect(vi.mocked(getThreadQueue).mock.calls.length).toBeGreaterThan(initialReads),
    );
    expect(watch).toHaveAttribute('aria-disabled', 'true');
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
      expect(watch).toHaveAttribute('aria-disabled', 'true');
      fireEvent.click(watch);
      expect(submitThreadMessage).not.toHaveBeenCalled();

      recovered = true;
      await act(async () => vi.advanceTimersByTimeAsync(IDLE_QUEUE_POLL_MS));
      expect(vi.mocked(getThreadQueue).mock.calls.length).toBeGreaterThan(initialReads);
      expect(watch).toHaveAttribute('aria-disabled', 'false');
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
      expect(watch).toHaveAttribute('aria-disabled', 'true');
      const initialReads = vi.mocked(getThreadQueue).mock.calls.length;
      latestJobState = 'succeeded';
      await act(async () => vi.advanceTimersByTimeAsync(IDLE_QUEUE_POLL_MS));

      expect(vi.mocked(getThreadQueue).mock.calls.length).toBeGreaterThan(initialReads);
      expect(watch).toHaveAttribute('aria-disabled', 'false');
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
    expect(watch).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(watch);
    expect(submitThreadMessage).not.toHaveBeenCalled();

    messages = [];
    receiveHint('queue', 'original-thread');
    await waitFor(() => expect(watch).toHaveAttribute('aria-disabled', 'false'));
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
    expect(watch).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(watch);
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('keeps the draft and its controls through a failed PR watch and a successful retry', async () => {
    const prUrl = 'https://github.com/owner/repository/pull/7';
    vi.mocked(listSkills).mockResolvedValue([
      skillSummary({
        id: 7,
        name: 'Review',
        description: 'Review changes',
        revision: 2,
        default_enabled: true,
      }),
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
    expect(watch).toHaveAttribute('aria-disabled', 'false');
    expect(box).toHaveValue('Use this spec next');
    expect(model).toHaveValue('glm-test');
    expect(screen.getByText('spec.txt')).toBeInTheDocument();
    fireEvent.click(watch);
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(window.location.pathname).toBe('/ajob_watch'));
    expect(watch).toHaveAttribute('aria-disabled', 'true');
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
        ...waitingBody('Use this spec next', { model: 'glm-test' }),
        skill_ids: [],
        attachment_ids: [42],
      }),
    );
  });

  it('omits PR watching in both outcome and Git actions when there is no published PR', async () => {
    render(<JobDetail job={makeJob({ state: 'done' })} userId="alice" />);
    expect(screen.queryByRole('button', { name: 'Watch PR and merge' })).not.toBeInTheDocument();
    openWorkspace();
    const git = await screen.findByLabelText('Git workspace');
    fireEvent.click(within(git).getByRole('tab', { name: 'review' }));
    expect(screen.queryByRole('button', { name: 'Watch PR and merge' })).not.toBeInTheDocument();
  });

  async function runSideChat() {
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
  }

  it('stops only the selected new side chat when Escape is pressed on its tab', async () => {
    await runSideChat();
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Side chat' }), { key: 'Escape' });
    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledExactlyOnceWith('running-side'));
  });

  it('closes what was opened after a side chat before an Escape stops that chat', async () => {
    await runSideChat();
    fireEvent.click(screen.getByRole('button', { name: 'Prompt options' }));
    expect(screen.getByRole('dialog', { name: 'Prompt options' })).toBeVisible();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Prompt options' })).not.toBeInTheDocument();
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it('keeps a workspace opened again on a side chat when Escape is pressed on its tab', async () => {
    render(<JobDetail job={makeJob()} />);
    openWorkspace();
    addSideChat();
    await screen.findByRole('textbox', { name: 'Message side chat' });
    fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
    openWorkspace();
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Side chat' }), { key: 'Escape' });
    expect(screen.getByRole('region', { name: 'Task workspace' })).toBeVisible();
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
    await waitFor(() => expectSent('thread-models', 'Carry on', { model: 'glm-test' }));
  });

  it('manages the goal through its conversation, not through the turn on screen', async () => {
    // A goal belongs to the conversation: its newest turn may be deleted.
    vi.mocked(pauseAgentGoal).mockResolvedValue(goalResponse(2));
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
    expect(uploadAttachment).toHaveBeenCalledWith(file, 'spec.txt', expect.any(Function));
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
    expect(submitThreadMessage).toHaveBeenLastCalledWith(
      'ajob_1',
      waitingBody('Use this spec', { attachment_ids: [42] }),
    );
    expect(screen.getByText('spec.txt').closest('[data-outgoing-message]')).not.toBeNull();
    expect(deleteAttachment).not.toHaveBeenCalled();
    fireEvent.change(box, { target: { value: 'Next message' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenLastCalledWith('ajob_1', waitingBody('Next message')),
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
    await waitFor(() => expectSent('ajob_1', 'Use this screenshot', { attachment_ids: [43] }));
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
    const dataTransfer = { files: [file], items: [], types: ['Files'] };
    fireEvent.drop(box.closest('form')!, { dataTransfer });
    await waitFor(() => expect(uploadAttachment).toHaveBeenCalledOnce());
    expect(uploadAttachment).toHaveBeenCalledWith(file, 'notes.txt', expect.any(Function));
    fireEvent.click(await screen.findByRole('button', { name: 'Remove notes.txt' }));
    await waitFor(() => expect(deleteAttachment).toHaveBeenCalledWith(12));
    fireEvent.change(box, { target: { value: 'Without the file' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expectSent('ajob_1', 'Without the file'));
  });
});
