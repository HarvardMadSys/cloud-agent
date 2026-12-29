// @vitest-environment jsdom
import '@/test/jobDetailPage';

import { navigation } from '@/test/jobDetailPage';
import { stepRow, stepToggle } from '@/test/chatSteps';

import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  cancelAgentJob,
  forkAgentJob,
  clearAgentGoal,
  getAgentGoal,
  getAgentJobFiles,
  listAgentTerminals,
  setAgentGoal,
  type AgentJobFilesApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';

import { submitThreadMessage, type ThreadMessageResultApi } from '@/lib/api/pendingMessages';

import { goalResponse } from '@/test/agentJobs';
import { expectReady } from '@/test/heldRequest';

import { JobDetail } from './JobDetail';

import type { AgentJob } from '@/components/features/agents/types';

import { deferred } from '@/test/deferred';
import { stubMedia } from '@/lib/mediaTestSupport';

import { workspaceDirectory, workspaceEntry, workspaceFile } from '@/test/workspace';

import {
  HISTORY,
  READER,
  makeJob,
  openWorkspace,
  resetJobDetailMocks,
  showStandardActivity,
} from '@/test/jobDetailTestFixtures';

beforeEach(resetJobDetailMocks);
afterEach(() => cleanup());

describe('JobDetail workspace and goals', () => {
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
    expectReady(within(terminal).getByRole('button', { name: 'New terminal' }));
    expect(listAgentTerminals).toHaveBeenCalledTimes(1);

    view.rerender(
      <JobDetail
        job={makeJob({
          events: [
            { kind: 'lifecycle', text: 'workspace_ready', attemptNo: 2 },
            { kind: 'lifecycle', text: 'workspace_preparing', attemptNo: 2 },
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
    expectReady(screen.getByRole('button', { name: 'New terminal' }));
  });

  it('opens a changed text file and handles nullable file metadata', async () => {
    vi.mocked(getAgentJobFiles)
      .mockResolvedValueOnce(
        workspaceDirectory({
          entries: [workspaceEntry({ path: 'notes.txt', size: null, status: 'modified' })],
        }),
      )
      .mockResolvedValueOnce(
        workspaceFile({
          path: 'notes.txt',
          content: '# Updated',
          size: null,
          status: 'modified',
        }),
      );
    render(<JobDetail job={makeJob()} />);
    openWorkspace();
    fireEvent.click(screen.getByRole('tab', { name: 'Files' }));

    fireEvent.click(await screen.findByRole('button', { name: /notes\.txt/ }));

    expect(await screen.findByText('# Updated')).toBeInTheDocument();
    expect(screen.getByLabelText('Workspace files')).not.toHaveTextContent('null B');
  });

  it('reads a live workspace file without offering to edit it', async () => {
    vi.mocked(getAgentJobFiles)
      .mockResolvedValueOnce(
        workspaceDirectory({
          entries: [workspaceEntry({ path: 'notes.txt' })],
          writable: true,
        }),
      )
      .mockResolvedValue(
        workspaceFile({
          path: 'notes.txt',
          content: '# Before',
          size: 8,
          writable: true,
        }),
      );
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
    vi.mocked(getAgentJobFiles).mockResolvedValue(workspaceDirectory());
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
          return workspaceFile({
            path,
            content: 'Previous workspace contents',
            size: 27,
          });
        return workspaceDirectory({
          entries: [workspaceEntry({ path: 'private.txt' })],
        });
      });
      const job = makeJob({ threadId: 'thread-1' });
      const { rerender } = render(<JobDetail job={job} userId="owner-1" />);
      openWorkspace();
      fireEvent.click(screen.getByRole('tab', { name: 'Files' }));
      fireEvent.click(await screen.findByRole('button', { name: /private\.txt/ }));
      await screen.findByText('Previous workspace contents');

      const held = deferred<AgentJobFilesApi>();
      vi.mocked(getAgentJobFiles).mockClear().mockReturnValue(held.promise);
      const nextJob =
        scope === 'conversation' ? { ...job, id: 'ajob_2', threadId: 'thread-2' } : job;
      const nextOwner = scope === 'account' ? 'owner-2' : 'owner-1';
      rerender(<JobDetail key={scope} job={nextJob} userId={nextOwner} />);

      expect(screen.queryByText('Previous workspace contents')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /private\.txt/ })).not.toBeInTheDocument();
      expect(getAgentJobFiles).not.toHaveBeenCalled();
      openWorkspace();
      fireEvent.click(screen.getByRole('tab', { name: 'Files' }));
      expect(getAgentJobFiles).toHaveBeenCalledExactlyOnceWith(nextJob.id, '');
      await act(async () => held.resolve(workspaceDirectory()));
    },
  );

  it('keeps the selected workspace file when a new turn opens in the same conversation', async () => {
    vi.mocked(getAgentJobFiles).mockImplementation(async (jobId, path = '') => {
      if (path)
        return workspaceFile({
          path,
          content: jobId,
          size: jobId.length,
        });
      return workspaceDirectory({
        entries: [workspaceEntry({ path: 'notes.txt' })],
      });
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
      vi.mocked(setAgentGoal).mockResolvedValue(goalResponse(5));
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
      vi.mocked(getAgentGoal).mockResolvedValue(goalResponse(7));
      vi.mocked(setAgentGoal).mockResolvedValue(goalResponse(8));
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
        payload: { id: 't1', name: 'Bash', input: 'cargo build' },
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
  // The rail is for a mouse.
  beforeEach(() => stubMedia((query) => query === '(pointer: fine)'));
  afterEach(() => vi.unstubAllGlobals());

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
    const turn = screen.getByLabelText('Run 1');
    fireEvent.click(stepToggle(/pytest -q/, turn));
    const row = stepRow(/pytest -q/, turn);
    // Only a call of the running turn is still running.
    expect(within(row).getAllByText('Result not recorded')).not.toHaveLength(0);

    rerender(<JobDetail job={multiTurnJob({ historyTurns: [withOutput] })} userId={READER} />);
    expect(stepToggle(/pytest -q/, turn)).toHaveAttribute('aria-expanded', 'true');
    expect(within(row).getByRole('group', { name: 'Result' })).toHaveTextContent(
      '711 tests passed in the stored turn',
    );
    expect(within(row).queryByText('Result not recorded')).not.toBeInTheDocument();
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
