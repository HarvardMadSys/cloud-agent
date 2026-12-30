// @vitest-environment jsdom
import '@/test/jobDetailPage';
import { stopAnswer } from '@/test/stopAnswer';
import { navigation } from '@/test/jobDetailPage';
import { stepToggle } from '@/test/chatSteps';

import { agentConfig, offering } from '@/test/connectionConfig';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  cancelAgentJob,
  listAllAgentThreadEvents,
  getAgentConfig,
  getAgentJobGit,
  getAgentJobUsage,
  listAgentConversations,
  listAgentTerminals,
  restoreAgentJob,
  renameAgentJob,
  pinAgentJob,
  unpinAgentJob,
  type AgentJobApi,
} from '@/lib/api/agents';

import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { getMcpThreadBindings, updateMcpThreadBinding, type McpBindingApi } from '@/lib/api/mcp';

import {
  getThreadQueue,
  sendPendingMessageNow,
  submitThreadMessage,
  type PendingMessageApi,
} from '@/lib/api/pendingMessages';

import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';

import { onPlatform } from '@/lib/platformTestSupport';

import { expectReady, expectWaiting, press } from '@/test/heldRequest';

import { FirstRunProvider } from '@/components/features/agents/composer/firstRun';

import { JobDetail } from './JobDetail';

import type { AgentJob } from '@/components/features/agents/types';

import { deferred } from '@/test/deferred';

import { mcpBinding, mcpCapability } from '@/test/mcp';
import { gitView } from '@/test/workspace';

import {
  AGENT_CONFIG,
  HISTORY,
  PROVIDED,
  READER,
  emptyQueue,
  expectSent,
  makeJob,
  measuredUsage,
  openWorkspace,
  resetJobDetailMocks,
  showStandardActivity,
} from '@/test/jobDetailTestFixtures';
import '@/test/composerParts';

beforeEach(resetJobDetailMocks);
afterEach(() => cleanup());

describe('JobDetail lifecycle and actions', () => {
  it('uses current thread MCP bindings and preserves permissions when switching a server off', async () => {
    const binding = mcpBinding({
      connection_label: 'Notion',
      capabilities: [mcpCapability('tool', 'search')],
      tools: { search: 'allow' },
    });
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
    // It reads them again before it sends the change.
    await act(async () => fireEvent.click(toggle));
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
    vi.mocked(renameAgentJob).mockResolvedValueOnce({ thread_id: 'thread-1', title: 'New title' });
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
      press(screen.getByRole('menuitem', { name: 'Download log' }));
      expectWaiting(screen.getByRole('menuitem', { name: 'Downloading…' }));
      expect(listAllAgentThreadEvents).toHaveBeenCalledWith('ajob_1', {
        signal: expect.any(AbortSignal),
      });
      await act(async () => held.resolve(stored));
      await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());
      expect(saved.map(({ name }) => name)).toEqual(['task-log-thread-1.ndjson']);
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
    expectReady(screen.getByRole('menuitem', { name: 'Download log' }));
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
      archived: false,
      archived_at: null,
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
    expect(screen.getByText(/archiving does not stop it/)).toBeInTheDocument();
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
    expect(screen.getByText(/^It can’t take more messages/)).toBeInTheDocument();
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
                  input: { file_path: 'src/router.py' },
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
    const read = stepToggle('Read router.py', turn);
    expect(read).toHaveAttribute('aria-expanded', 'false');
    expect(within(turn).queryByText('router source')).not.toBeInTheDocument();
    fireEvent.click(read);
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
    expect(screen.getAllByRole('status', { name: 'Agent status' })).toHaveLength(1);
    expect(screen.queryByLabelText('Agent reasoning')).not.toBeInTheDocument();
    expect(screen.getByText('Approaching model usage limit')).toBeInTheDocument();
    expect(activity).not.toHaveTextContent(/workspace|Run started|Agent ready/i);
  });

  it('uses the real cancel endpoint and refreshes the job', async () => {
    const reload = vi.fn();
    vi.mocked(cancelAgentJob).mockResolvedValue(stopAnswer('ajob_1'));
    render(<JobDetail job={makeJob()} onReload={reload} />);

    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));

    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledWith('ajob_1'));
    expect(reload).toHaveBeenCalledOnce();
  });

  it('stops an active run with Escape without intercepting a draft or repeating', async () => {
    vi.mocked(cancelAgentJob).mockResolvedValue(stopAnswer('ajob_1'));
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
    vi.mocked(cancelAgentJob).mockResolvedValue(stopAnswer('ajob_1'));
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

    await waitFor(() => expectSent('ajob_1', 'Now add a regression test'));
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
    expectSent('ajob_1', 'then run the linter');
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

    await waitFor(() => expectSent('ajob_1', 'Now add a regression test'));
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

    await waitFor(() => expectSent('ajob_1', 'Carry on'));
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
    vi.mocked(getAgentJobGit).mockResolvedValue(gitView({ branch: 'agent/ajob_1' }));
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
    const git = await screen.findByLabelText('Git workspace');
    await waitFor(() => expectReady(within(git).getByRole('button', { name: 'Refresh' })));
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
    expect(screen.getByText(/reply below to ask for changes/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open PR' })).toHaveAttribute('href', prUrl);
    expect(screen.getByRole('button', { name: 'Review' })).toBeInTheDocument();
    const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
    expect(watch.parentElement).toContainElement(screen.getByRole('link', { name: 'Open PR' }));
    expect(screen.getByText(/keeps going if you close this page/)).toBeInTheDocument();
  });

  it('says where the files of a first task in Scratch are, and offers GitHub for the owner’s code', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue({
      conversations: [ownedConversation('ajob_1')],
      next_cursor: null,
    });
    vi.mocked(getAgentConfig).mockResolvedValue(
      agentConfig({ runtimes: ['claude-code'], github_install_url: '/settings/integrations' }),
    );

    inApp(makeJob({ state: 'done', repo: TEMPORARY_WORKSPACE, prUrl: undefined }));

    expect(await screen.findByText('Your first task is done')).toBeInTheDocument();
    expect(
      screen.getByText(
        'See the files with View changes, or download them. Reply below to ask for more.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'View changes' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download workspace' })).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Connect GitHub to use your code' }));
    expect(screen.getByRole('button', { name: 'Continue to GitHub' })).toHaveAccessibleDescription(
      /^Authorize Cloud Agent on GitHub/,
    );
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
      expect(within(workspace).getByRole('button', { name: 'Watch PR and merge' })).toHaveAttribute(
        'aria-disabled',
        'false',
      ),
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
    expect(within(outcome).queryByText(/session was lost/)).not.toBeInTheDocument();
    expect(screen.getByText(/restores any saved changes/i)).toBeInTheDocument();
    expect(within(outcome).queryByRole('link', { name: 'New task' })).not.toBeInTheDocument();
    rerender(<JobDetail job={{ ...job, nativeState: 'lost' }} />);
    expect(within(outcome).getByText(/session was lost, so this task can’t/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Continue in a new task' })).toBeInTheDocument();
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

  it('sends the owner to an admin when the repository is over the import limit', () => {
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
    expect(within(outcome).getByText(/^Ask an admin to raise/)).toBeInTheDocument();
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
  });

  it('keeps the failure and the usage note visible when no assistant reply was recorded', async () => {
    vi.mocked(getAgentJobUsage).mockResolvedValue({ ...measuredUsage(), source: 'provided' });
    render(<JobDetail job={makeJob({ state: 'failed', events: [], stateNote: undefined })} />);
    expect(screen.getByText(/No failure details were recorded/)).toBeInTheDocument();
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
});
