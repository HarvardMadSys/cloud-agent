// @vitest-environment jsdom
import { navigation, pageConfig, threadQueue } from '@/test/jobDetailPage';
import { deferred } from '@/test/deferred';
import { stepRow, stepTitles, stepToggle } from '@/test/chatSteps';
import { displayJob } from '@/test/displayJob';
import { offering, undeclaredEfforts, waitingBody } from '@/test/connectionConfig';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentConfig } from '@/lib/api/agents';
import { uploadAttachment } from '@/lib/api/attachments';
import {
  getThreadQueue,
  sendPendingMessageNow,
  submitThreadMessage,
  type PendingMessageApi,
  type ThreadMessageResultApi,
  type ThreadQueueApi,
} from '@/lib/api/pendingMessages';
import { APIError } from '@/lib/utils/errors';

import { JobDetail } from './JobDetail';
import { forgetRememberedDefaults } from '@/components/features/agents/conversation/transcriptPresentation';
import type { AgentJob } from '@/components/features/agents/types';
import { loadPopupParts } from '@/test/popupParts';

function job(threadId = 'thread-first', overrides: Partial<AgentJob> = {}): AgentJob {
  return displayJob({
    id: `job-${threadId}`,
    threadId,
    state: 'running',
    ...overrides,
  });
}

function queue(threadId: string, overrides: Partial<ThreadQueueApi> = {}): ThreadQueueApi {
  return threadQueue({
    thread_id: threadId,
    latest_job_id: `job-${threadId}`,
    latest_turn_no: 1,
    latest_job_state: 'running',
    mid_turn_input_supported: true,
    ...overrides,
  });
}

function pending(prompt: string, overrides: Partial<PendingMessageApi> = {}): PendingMessageApi {
  return {
    id: 'pending-new',
    thread_id: 'thread-first',
    position: 1,
    state: 'queued',
    revision: 1,
    prompt,
    attachments: [],
    last_error: null,
    ...overrides,
  };
}

beforeAll(loadPopupParts);

beforeEach(() => {
  localStorage.clear();
  forgetRememberedDefaults();
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.mocked(getThreadQueue)
    .mockReset()
    .mockImplementation(async (threadId) => queue(threadId));
  vi.mocked(submitThreadMessage).mockReset();
  vi.mocked(sendPendingMessageNow).mockReset();
  vi.mocked(uploadAttachment).mockReset();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('conversation work details', () => {
  it('draws a finished turn as the chosen level does, with its plan in the to-do bar', async () => {
    render(
      <JobDetail
        userId="alice"
        job={job('thread-first', {
          state: 'done',
          events: [
            {
              kind: 'tool_use',
              tool: 'update_plan',
              detail: 'Review work',
              input: { plan: [{ step: 'Review changes', status: 'pending' }] },
              resultState: 'received',
              output: ['Plan recorded.'],
            },
            {
              kind: 'tool_use',
              tool: 'Read',
              detail: 'Read source',
              input: { file_path: 'src/main.ts' },
              resultState: 'received',
              output: ['Source file contents'],
            },
            {
              kind: 'tool_use',
              tool: 'Bash',
              detail: 'Run checks',
              input: { command: 'npm test' },
              resultState: 'received',
              output: ['Checks passed'],
            },
            { kind: 'message', text: 'The change is ready.' },
          ],
        })}
      />,
    );
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalledWith('thread-first'));
    // An account that has chosen no level opens on Standard.
    const details = screen.getByRole('button', { name: 'Activity: Standard' });
    const activity = within(screen.getByLabelText('Agent activity'));
    expect(details).toHaveAttribute('aria-expanded', 'false');
    expect(stepTitles()).toEqual(['Read main.ts', 'Run npm test']);
    fireEvent.click(details);
    expect(screen.getByRole('menuitemradio', { name: 'Standard' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Compact' }));
    expect(details).toHaveAccessibleName('Activity: Compact');
    expect(stepTitles()).toEqual([]);
    expect(activity.getByRole('button', { name: '2 steps' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Measurements' })).toBeNull();
    // The bar above the message box says the plan at every level.
    expect(activity.queryByText(/update_plan|Review changes/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^To-dos \d/ })).toBeVisible();
    expect(activity.getByText('The change is ready.')).toBeVisible();

    fireEvent.click(details);
    expect(screen.getByRole('menuitemradio', { name: 'Compact' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Standard' }));
    expect(details).toHaveAccessibleName('Activity: Standard');
    expect(activity.queryByRole('button', { name: '2 steps' })).not.toBeInTheDocument();
    expect(stepTitles()).toEqual(['Read main.ts', 'Run npm test']);
    expect(stepToggle('Run npm test')).toHaveTextContent('Checks passed');
    expect(activity.queryByText('Source file contents')).not.toBeInTheDocument();
    expect(activity.getByText('The change is ready.')).toBeVisible();

    fireEvent.click(details);
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Detailed' }));
    expect(details).toHaveAccessibleName('Activity: Detailed');
    expect(activity.getByText('Source file contents')).toBeVisible();
    expect(stepRow('Run npm test')).toHaveTextContent('$ npm test');
    expect(activity.getByText('The change is ready.')).toBeVisible();

    // Detailed adds a way straight to the run's figures.
    fireEvent.click(screen.getByRole('button', { name: 'Measurements' }));
    expect(await screen.findByRole('tab', { name: 'Measurements' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it('opens every task of the account at the level last chosen in one, unless it keeps its own', async () => {
    const view = render(<JobDetail job={job('thread-first')} userId="alice" />);
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalledWith('thread-first'));
    fireEvent.click(screen.getByRole('button', { name: 'Activity: Standard' }));
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Compact' }));
    fireEvent.click(screen.getByRole('button', { name: 'Activity: Compact' }));
    fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'This task only' }));
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Detailed' }));

    view.rerender(<JobDetail job={job('thread-second')} userId="alice" />);
    expect(screen.getByRole('button', { name: 'Activity: Compact' })).toBeVisible();
    view.rerender(<JobDetail job={job('thread-second')} userId="bob" />);
    expect(screen.getByRole('button', { name: 'Activity: Standard' })).toBeVisible();
    view.rerender(<JobDetail job={job('thread-first')} userId="alice" />);
    expect(screen.getByRole('button', { name: 'Activity: Detailed' })).toBeVisible();
  });
});

describe('conversation composer continuity', () => {
  it('restores drafts after a page remount and keeps account/chat navigation isolated', async () => {
    const first = render(<JobDetail job={job()} userId="alice" />);
    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: '  My unfinished task\nwith context  ' },
    });
    first.unmount();
    const next = render(<JobDetail job={job()} userId="alice" />);
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue(
      '  My unfinished task\nwith context  ',
    );
    next.rerender(<JobDetail job={job('thread-second')} userId="alice" />);
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue('');
    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: 'A different task' },
    });
    next.rerender(<JobDetail job={job()} userId="bob" />);
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue('');
    next.rerender(<JobDetail job={job()} userId="alice" />);
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue(
      '  My unfinished task\nwith context  ',
    );
    next.rerender(<JobDetail job={job('thread-second')} userId="alice" />);
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue('A different task');
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalledWith('thread-second'));
  });

  it('keeps text typed during a submission and saves it for the next page visit', async () => {
    const request = deferred<ThreadMessageResultApi>();
    vi.mocked(submitThreadMessage).mockReturnValue(request.promise);
    const view = render(<JobDetail job={job()} userId="alice" />);
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'First message' } });
    fireEvent.click(screen.getByRole('button', { name: 'Queue' }));
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledOnce());
    expect(box).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Queue' })).toBeDisabled();
    fireEvent.change(box, { target: { value: 'Next message, typed while waiting' } });
    await act(async () => request.resolve({ pending: pending('First message'), job: null }));
    expect(box).toHaveValue('Next message, typed while waiting');
    expect(submitThreadMessage).toHaveBeenCalledWith('thread-first', waitingBody('First message'));
    const waiting = screen.getByRole('region', { name: 'Queued messages' });
    expect(within(waiting).getByText('First message')).toBeInTheDocument();
    view.unmount();
    render(<JobDetail job={job()} userId="alice" />);
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue(
      'Next message, typed while waiting',
    );
  });

  it('retains a revised draft after a failed send and clears it only after retry succeeds', async () => {
    const request = deferred<ThreadMessageResultApi>();
    vi.mocked(submitThreadMessage)
      .mockReturnValueOnce(request.promise)
      .mockResolvedValue({ pending: pending('Revised message'), job: null });
    const view = render(<JobDetail job={job()} userId="alice" />);
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'First message' } });
    fireEvent.click(screen.getByRole('button', { name: 'Queue' }));
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledOnce());
    fireEvent.change(box, { target: { value: 'Revised message' } });
    await act(async () => request.reject(new Error('Connection interrupted')));
    expect(await screen.findByText('Connection interrupted')).toBeInTheDocument();
    expect(box).toHaveValue('Revised message');
    fireEvent.click(screen.getByRole('button', { name: 'Queue' }));
    await waitFor(() => expect(box).toHaveValue(''));
    expect(submitThreadMessage).toHaveBeenLastCalledWith(
      'thread-first',
      waitingBody('Revised message'),
    );
    view.unmount();
    render(<JobDetail job={job()} userId="alice" />);
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue('');
  });

  it('keeps a late submission from inserting a message into the chat opened during the request', async () => {
    const request = deferred<ThreadMessageResultApi>();
    vi.mocked(submitThreadMessage).mockReturnValue(request.promise);
    const view = render(<JobDetail job={job()} userId="alice" />);
    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: 'Sent from the first chat' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Queue' }));
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledOnce());
    view.rerender(<JobDetail key="second" job={job('thread-second')} userId="alice" />);
    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: 'The second chat’s draft' },
    });
    await act(async () =>
      request.resolve({ pending: pending('Sent from the first chat'), job: null }),
    );
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue('The second chat’s draft');
    expect(screen.queryByRole('region', { name: 'Queued messages' })).not.toBeInTheDocument();
    expect(navigation.push).not.toHaveBeenCalled();
    view.rerender(<JobDetail job={job()} userId="alice" />);
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue('');
  });

  it('acknowledges a successful send after unmount without navigating away from the new chat', async () => {
    const request = deferred<ThreadMessageResultApi>();
    vi.mocked(submitThreadMessage).mockReturnValue(request.promise);
    const first = render(<JobDetail job={job('thread-first', { state: 'done' })} userId="alice" />);
    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: 'Start the next turn' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledOnce());
    first.unmount();
    window.history.pushState(null, '', '/job-thread-second');
    const push = vi.spyOn(window.history, 'pushState');
    const second = render(<JobDetail job={job('thread-second')} userId="alice" />);
    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: 'Stay in this chat' },
    });
    await act(async () =>
      request.resolve({
        pending: null,
        job: { id: 'job-created' } as NonNullable<ThreadMessageResultApi['job']>,
      }),
    );
    expect(push).not.toHaveBeenCalled();
    expect(window.location.pathname).toBe('/job-thread-second');
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue('Stay in this chat');
    expect(screen.queryByRole('region', { name: 'Queued messages' })).not.toBeInTheDocument();
    second.unmount();
    render(<JobDetail job={job('thread-first', { state: 'done' })} userId="alice" />);
    expect(screen.getByLabelText('Add a follow-up')).toHaveValue('');
  });

  it('does not continue steering a queued draft after the composer unmounts', async () => {
    const request = deferred<ThreadMessageResultApi>();
    vi.mocked(submitThreadMessage).mockReturnValue(request.promise);
    const first = render(<JobDetail job={job()} userId="alice" />);
    const steer = await screen.findByRole('button', { name: 'Steer now' });
    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: 'Change direction' },
    });
    fireEvent.click(steer);
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledOnce());
    first.unmount();
    render(<JobDetail job={job('thread-second')} userId="alice" />);
    await act(async () => request.resolve({ pending: pending('Change direction'), job: null }));
    expect(sendPendingMessageNow).not.toHaveBeenCalled();
    expect(screen.queryByRole('region', { name: 'Queued messages' })).not.toBeInTheDocument();
  });
});

describe('visible send modes', () => {
  it('steers only the new draft and leaves an older queued message waiting', async () => {
    const older = pending('Run this after the turn', { id: 'pending-old' });
    const drafted = pending('Change direction now', { position: 2 });
    vi.mocked(getThreadQueue).mockImplementation(async (threadId) =>
      queue(threadId, { pending_messages: [older] }),
    );
    vi.mocked(submitThreadMessage).mockResolvedValue({ pending: drafted, job: null });
    vi.mocked(sendPendingMessageNow).mockResolvedValue({
      pending: { ...drafted, state: 'sending', revision: 2 },
      job: null,
    });
    render(<JobDetail job={job()} userId="alice" />);
    const steer = await screen.findByRole('button', { name: 'Steer now' });
    expect(screen.getByRole('button', { name: 'Queue' })).toBeVisible();
    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: 'Change direction now' },
    });
    fireEvent.click(steer);
    await waitFor(() =>
      expect(sendPendingMessageNow).toHaveBeenCalledWith('thread-first', 'pending-new', 1),
    );
    expect(sendPendingMessageNow).toHaveBeenCalledOnce();
    expect(submitThreadMessage).toHaveBeenCalledWith(
      'thread-first',
      waitingBody('Change direction now'),
    );
    const waiting = screen.getByRole('region', { name: 'Queued messages' });
    expect(within(waiting).getByText('Run this after the turn')).toBeInTheDocument();
  });

  it('moves the focus from Steer now to the box while the message is on its way', async () => {
    const answer = deferred<ThreadMessageResultApi>();
    vi.mocked(submitThreadMessage).mockReturnValue(answer.promise);
    render(<JobDetail job={job()} userId="alice" />);
    const steer = await screen.findByRole('button', { name: 'Steer now' });
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'Change direction now' } });
    steer.focus();
    fireEvent.click(steer);
    await waitFor(() => expect(submitThreadMessage).toHaveBeenCalledOnce());
    expect(box).toHaveFocus();
  });

  it("says a refused Steer now in the page's language, not in the server's words", async () => {
    const drafted = pending('Change direction now');
    vi.mocked(submitThreadMessage).mockResolvedValue({ pending: drafted, job: null });
    vi.mocked(sendPendingMessageNow).mockRejectedValue(
      new APIError('send_now_skill_mismatch', 'The words of the server.', 409),
    );
    render(<JobDetail job={job()} userId="alice" />);
    const steer = await screen.findByRole('button', { name: 'Steer now' });
    fireEvent.change(screen.getByLabelText('Add a follow-up'), {
      target: { value: 'Change direction now' },
    });
    fireEvent.click(steer);

    expect(
      await screen.findByText(
        'This message uses different skills than the run in progress, so it starts its own next run.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/The words of the server/)).not.toBeInTheDocument();
  });

  it('asks for a message for the agent during a run and says what Steer now does', async () => {
    render(<JobDetail job={job()} userId="alice" />);
    const steer = await screen.findByRole('button', { name: 'Steer now' });
    const box = screen.getByLabelText('Add a follow-up');
    expect(box).toHaveAttribute('placeholder', 'Add a message for the agent, / for commands');
    expect(steer).toHaveAccessibleDescription(
      /^Redirect the agent now: it reads this before its next tool call — /,
    );
    expect(steer).not.toHaveAttribute('title');
    expect(screen.getByRole('button', { name: 'Queue' })).toHaveAccessibleDescription(
      'Send after the current run finishes',
    );
    expect(box).toHaveAccessibleDescription(/^Continues with Claude Code/);
  });

  it.each([
    {
      state: 'running' as const,
      supported: false,
      latestState: 'running' as const,
      label: 'Queue',
    },
    { state: 'done' as const, supported: true, latestState: 'succeeded' as const, label: 'Send' },
  ])('offers $label without steering for state=$state and support=$supported', async (mode) => {
    vi.mocked(getThreadQueue).mockImplementation(async (threadId) =>
      queue(threadId, {
        mid_turn_input_supported: mode.supported,
        latest_job_state: mode.latestState,
      }),
    );
    render(<JobDetail job={job('thread-first', { state: mode.state })} userId="alice" />);
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expect(screen.getByRole('button', { name: mode.label })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Steer now' })).not.toBeInTheDocument();
  });

  it('queues, never steers, a draft that chose another model or source', async () => {
    const mine = 'mconn_0123456789abcdef0123456789abcdef';
    vi.mocked(getAgentConfig).mockResolvedValue(
      pageConfig({
        model_connections: [
          ...offering(['qwen-test']).model_connections,
          {
            id: mine,
            name: 'Other',
            models: ['qwen-test'],
            model_runtimes: { 'qwen-test': ['claude-code'] },
            model_efforts: undeclaredEfforts({ 'qwen-test': ['claude-code'] }),
          },
        ],
      }),
    );
    vi.mocked(submitThreadMessage).mockResolvedValue({
      pending: pending('Use my key', { model: 'qwen-test', model_connection_id: mine }),
      job: null,
    });
    render(<JobDetail job={job()} userId="alice" />);
    await screen.findByRole('button', { name: 'Steer now' });
    expect(screen.getByLabelText('Add a follow-up')).toHaveAccessibleDescription(
      /to add to this run/,
    );
    fireEvent.click(screen.getByLabelText('Model for this run'));
    fireEvent.click(screen.getByRole('option', { name: 'qwen-test · Other' }));
    expect(screen.queryByRole('button', { name: 'Steer now' })).not.toBeInTheDocument();
    expect(
      screen.getByText(/starts the next run instead of joining the run in progress/),
    ).toBeVisible();
    expect(screen.getByLabelText('Add a follow-up')).toHaveAccessibleDescription(
      /starts the next run instead of joining the run in progress/,
    );
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'Use my key' } });
    fireEvent.keyDown(box, { key: 'Enter', ctrlKey: true });
    fireEvent.keyDown(box, { key: 'Enter', metaKey: true });
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('thread-first', {
        prompt: 'Use my key',
        model: 'qwen-test',
        model_connection_id: mine,
        reasoning_effort: 'auto',
      }),
    );
    expect(sendPendingMessageNow).not.toHaveBeenCalled();
  });

  it('hides steering while a file is uploading or attached and queues the file on the shortcut', async () => {
    const upload = deferred<Awaited<ReturnType<typeof uploadAttachment>>>();
    vi.mocked(uploadAttachment).mockReturnValue(upload.promise);
    const attachment = { id: 42, path: 'spec.txt', size_bytes: 12, content_type: 'text/plain' };
    vi.mocked(submitThreadMessage).mockResolvedValue({
      pending: pending('Use this spec', { attachments: [attachment] }),
      job: null,
    });
    const { container } = render(<JobDetail job={job()} userId="alice" />);
    await screen.findByRole('button', { name: 'Steer now' });
    const box = screen.getByLabelText('Add a follow-up');
    fireEvent.change(box, { target: { value: 'Use this spec' } });
    fireEvent.change(container.querySelector<HTMLInputElement>('input[type="file"]')!, {
      target: { files: [new File(['requirements'], 'spec.txt')] },
    });
    expect(screen.queryByRole('button', { name: 'Steer now' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Queue' })).toBeDisabled();
    await act(async () => upload.resolve(attachment));
    expect(screen.getByRole('button', { name: 'Queue' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Steer now' })).not.toBeInTheDocument();
    fireEvent.keyDown(box, { key: 'Enter', ctrlKey: true });
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith(
        'thread-first',
        waitingBody('Use this spec', { attachment_ids: [42] }),
      ),
    );
    expect(sendPendingMessageNow).not.toHaveBeenCalled();
  });
});
