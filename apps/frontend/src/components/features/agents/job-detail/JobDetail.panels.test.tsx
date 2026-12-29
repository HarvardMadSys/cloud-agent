// @vitest-environment jsdom
import '@/test/jobDetailPage';

import { trajectoryLink } from '@/test/chatSteps';

import { storedOnClock } from '@/test/storedEvents';

import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  cancelAgentJob,
  getAgentAttemptTrajectory,
  getAgentJobFiles,
  getAgentJobGit,
  listAgentTerminals,
} from '@/lib/api/agents';

import { submitThreadMessage } from '@/lib/api/pendingMessages';

import { useKeyboardShortcuts } from '@/components/features/settings/keyboardShortcutPreferences';
import { DEFAULT_KEYBOARD_SHORTCUTS } from '@/lib/keyboardShortcuts';
import { onPlatform } from '@/lib/platformTestSupport';

import { jobRow } from '@/test/agentJobs';
import { expectReady } from '@/test/heldRequest';

import { DeferredActivityList } from '@/components/features/agents/conversation/DeferredActivityList';
import { DeferredSubagentConversation } from '@/components/features/agents/conversation/DeferredSubagentConversation';
import { JobDetail } from './JobDetail';
import { WORKSPACE_WIDTH_STORAGE_KEY } from './useJobDetailPanels';

import type { AgentJob } from '@/components/features/agents/types';

import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { deferred } from '@/test/deferred';
import { stubMedia } from '@/lib/mediaTestSupport';

import { attemptTrajectory } from '@/test/trajectories';
import { gitView, workspaceDirectory, workspaceEntry, workspaceFile } from '@/test/workspace';

import {
  READER,
  makeJob,
  openWorkspace,
  resetJobDetailMocks,
  showStandardActivity,
} from '@/test/jobDetailTestFixtures';

beforeAll(async () => {
  await Promise.all([DeferredActivityList.load(), DeferredSubagentConversation.load()]);
});

beforeEach(resetJobDetailMocks);
afterEach(() => cleanup());

describe('JobDetail panels and workspace', () => {
  describe('the transcript tool inspector', () => {
    function viewport(narrow = false) {
      stubMedia((query) => narrow && query === 'not all and (min-width: 1024px)');
    }

    afterEach(() => vi.unstubAllGlobals());

    function transcriptInspectorFixture() {
      showStandardActivity();
      vi.mocked(getAgentAttemptTrajectory).mockResolvedValue(attemptTrajectory());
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

    it('moves keyboard focus into the transcript tool inspector and restores the control that opened it', async () => {
      viewport();
      const { job, stored } = transcriptInspectorFixture();
      render(<JobDetail job={job} events={stored} userId={READER} />);
      const link = trajectoryLink('Run pytest -q');
      link.focus();
      // A focused control's keyboard activation produces a click with detail 0.
      fireEvent.click(link, { detail: 0 });

      const inspector = await screen.findByRole('region', { name: 'Step details' });
      const close = await within(inspector).findByRole('button', { name: 'Close details' });
      expect(close).toHaveFocus();
      expect(inspector).toHaveTextContent('pytest -q');
      expect(screen.queryByLabelText('Search steps')).not.toBeInTheDocument();

      fireEvent.keyDown(close, { key: 'Escape' });
      await waitFor(() => expect(link).toHaveFocus());
      expect(screen.queryByRole('region', { name: 'Step details' })).not.toBeInTheDocument();
      expect(cancelAgentJob).not.toHaveBeenCalled();
      expect(submitThreadMessage).not.toHaveBeenCalled();
    });

    it('closes the activity display menu on Escape without closing the tool inspector', async () => {
      viewport();
      const { job, stored } = transcriptInspectorFixture();
      render(<JobDetail job={job} events={stored} userId={READER} />);
      fireEvent.click(trajectoryLink('Run pytest -q'));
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
      const link = trajectoryLink('Run pytest -q');
      link.focus();
      fireEvent.click(link, { detail: 0 });
      const inspector = await screen.findByRole('dialog', { name: 'Step details' });
      expect(region.closest('[inert]')).not.toBeNull();
      expect(hidden()).toBe(false);
      resizeTranscript();
      await settle();
      fireEvent.click(within(inspector).getByRole('button', { name: 'Close details' }));
      await settle();
      await waitFor(() => expect(link).toHaveFocus());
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

    it('comes back when the workspace opened over it closes', () => {
      render(<JobDetail job={makeJob({ events: activityEvents() })} />);
      open();
      openWorkspace();
      expect(screen.queryByRole('region', WINDOW)).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Close workspace' }));
      expect(screen.getByRole('region', WINDOW)).toBeVisible();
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
        return workspaceDirectory({
          entries: [workspaceEntry({ path: 'preview.txt' })],
        });
      }
      return workspaceFile({
        path,
        content: 'retained preview',
        size: 16,
      });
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
      await screen.findByLabelText('Workspace terminal');
      await waitFor(() => expect(listAgentTerminals).toHaveBeenCalledTimes(1));

      rerender(
        <JobDetail
          key={scope}
          job={scope === 'thread' ? { ...job, threadId: 'new-thread' } : job}
          userId={scope === 'account' ? 'new-owner' : 'initial-owner'}
        />,
      );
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

  it('stays open from the trajectory to Chat', () => {
    render(<JobDetail job={makeJob()} />);
    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    openWorkspace();
    fireEvent.click(screen.getByRole('button', { name: 'chat' }));
    expect(screen.getByRole('region', { name: 'Task workspace' })).toBeVisible();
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
    vi.mocked(getAgentJobGit).mockResolvedValue(
      gitView({
        branch: 'agent/ajob_1',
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
      }),
    );
    render(<JobDetail job={makeJob({ state: 'done' })} />);
    openWorkspace();

    const git = await screen.findByLabelText('Git workspace');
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

    const git = await screen.findByLabelText('Git workspace');
    expect(within(git).getByText('Refreshing…')).toHaveAttribute('aria-disabled', 'true');
    expect(git).not.toHaveTextContent('Loading');
    expect(git).not.toHaveTextContent('Unavailable');

    await act(async () => {
      held.resolve(gitView({ branch: 'agent/ajob_1' }));
    });

    expectReady(within(git).getByRole('button', { name: 'Refresh' }));
    expect(git).toHaveTextContent('agent/ajob_1');
    expect(git).not.toHaveTextContent('Unavailable');
  });
});
