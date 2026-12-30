// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { anchorCount, stepTitles, stepToggle, workLine } from '@/test/chatSteps';
import type { AgentEvent, ToolUseEvent } from '../types';
import { EventList } from './ChatMessages';
import { SubagentLinks } from './SubagentSwitch';
import type { TranscriptPresentation } from './transcriptPresentation';

const jobId = 'ajob_1';
function launch(no: number, description: string, change: Partial<ToolUseEvent> = {}) {
  return {
    kind: 'tool_use',
    tool: 'Agent',
    detail: description,
    input: { description, subagent_type: 'code-reviewer', prompt: `${description}.` },
    resultState: 'waiting',
    spanId: `1:${no}`,
    ...change,
  } satisfies ToolUseEvent;
}

/** A call of the subagent that span `start` started, or of the main agent. */
function child(start: number | null, file: string, no: number): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Read',
    detail: file,
    input: { file_path: file },
    output: ['contents'],
    resultState: 'received',
    starter: start === null ? undefined : `1:${start}`,
    spanId: `1:${no}`,
  };
}

/** Two subagents working at once, then the main agent's own call. */
const turn: AgentEvent[] = [
  { kind: 'thinking', text: 'Review both halves at once.', spanId: '1:1' },
  launch(2, 'Review the backend'),
  launch(3, 'Review the frontend'),
  child(2, 'catalog.py', 4),
  child(3, 'ChatMessages.tsx', 5),
  child(2, 'queries.py', 6),
  child(3, 'ratchet.json', 7),
  child(2, 'tests.py', 8),
  child(null, 'README.md', 9),
];

function draw(events = turn, presentation: TranscriptPresentation = 'standard', completed = false) {
  // As the job page draws its turns: the window and the pane give the overview.
  return render(<EventList {...{ events, jobId, presentation, completed }} />);
}

function subagent(name: string): HTMLElement {
  return screen.getByRole('group', { name: `Subagent: ${name}` });
}

/** The anchors of the subagent's own calls, in order: each on its own row while it is open. */
function callAnchors(row: HTMLElement): string[] {
  const calls = within(row).getByRole('group', { name: 'Tool calls' });
  return [...calls.querySelectorAll<HTMLElement>('[data-block-key]')].map(
    (node) => node.dataset.blockKey!,
  );
}

function expectEveryAnchorOnce(ids = [1, 2, 3, 4, 5, 6, 7, 8, 9]) {
  for (const id of ids) expect(anchorCount(`${jobId}:e1:${id}`), `span ${id}`).toBe(1);
}

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe("a subagent's calls in the main conversation", () => {
  it('are rows of the call that started their subagent, in the order recorded', () => {
    draw();

    const backend = subagent('Review the backend');
    const frontend = subagent('Review the frontend');
    expect(within(backend).getByText('code-reviewer')).toBeVisible();
    expect(within(backend).getByText('3 calls')).toBeVisible();
    expect(within(frontend).getByText('2 calls')).toBeVisible();
    // Closed, neither draws a call; the main agent's own call is a row after both.
    expect(stepTitles()).toEqual(['Review the backend', 'Review the frontend', 'Read README.md']);
    expectEveryAnchorOnce();

    fireEvent.click(stepToggle('Review the backend'));
    expect(callAnchors(backend)).toEqual(['ajob_1:e1:4', 'ajob_1:e1:6', 'ajob_1:e1:8']);
    expect(stepTitles(frontend)).toEqual(['Review the frontend']);
    expectEveryAnchorOnce();
  });

  it('leave a start whose subagent made none here a row like any other', () => {
    // As while the subagent pane beside Chat shows the subagent's calls.
    draw([launch(1, 'Review the backend'), child(null, 'README.md', 2)]);

    expect(stepTitles()).toEqual(['Review the backend', 'Read README.md']);
    expect(within(subagent('Review the backend')).queryByText(/\d calls?/)).toBeNull();
  });

  it("show the subagent's recorded state, or how its start ended when none is recorded", () => {
    draw([
      launch(1, 'Review the backend', {
        resultState: 'received',
        output: ['No issues found.'],
      }),
      child(1, 'catalog.py', 2),
      launch(3, 'Review the frontend'),
      child(3, 'ChatMessages.tsx', 4),
      launch(5, 'Check the docs', {
        resultState: 'failed',
        output: ['Agent type general-purpose is not available.'],
      }),
      child(5, 'web-app.md', 6),
      // The record of the run ends before this one does.
      launch(7, 'Plan the fix', { resultState: 'not_recorded' }),
      child(7, 'plan.md', 8),
    ]);

    expect(within(subagent('Review the backend')).getByText('Completed')).toBeVisible();
    expect(within(subagent('Review the frontend')).getByText('Running')).toBeVisible();
    expect(within(subagent('Check the docs')).getByText('Failed')).toBeVisible();
    const plan = subagent('Plan the fix');
    expect(within(plan).getByText('Result not recorded')).toBeVisible();
    expect(plan.querySelector('.text-status-error')).toBeNull();
  });

  it('switch to the subagent and inspect the call that started it', () => {
    const open = vi.fn();
    const inspect = vi.fn();
    render(
      <SubagentLinks.Provider
        value={(_job, event) =>
          event.spanId === '1:2'
            ? { activity: { description: 'Review the backend', title: 'Delegate task' }, open }
            : undefined
        }
      >
        <EventList events={turn} jobId={jobId} onInspectCall={inspect} />
      </SubagentLinks.Provider>,
    );

    const backend = subagent('Review the backend');
    fireEvent.click(
      within(backend).getByRole('button', { name: 'Switch to subagent: Review the backend' }),
    );
    expect(open).toHaveBeenCalledTimes(1);
    fireEvent.click(stepToggle('Review the backend'));
    fireEvent.click(within(backend).getByRole('button', { name: 'Open in Trajectory' }));
    expect(inspect).toHaveBeenCalledWith(turn[1]);
    fireEvent.click(stepToggle('Read tests.py'));
    fireEvent.click(
      within(backend).getByRole('button', { name: 'Open in Trajectory: Read tests.py' }),
    );
    expect(inspect).toHaveBeenCalledWith(turn[7]);
  });

  it('open with their subagent in Detailed', () => {
    draw(turn, 'detailed');

    const backend = subagent('Review the backend');
    expect(stepToggle('Review the backend')).toHaveAttribute('aria-expanded', 'true');
    expect(callAnchors(backend)).toEqual(['ajob_1:e1:4', 'ajob_1:e1:6', 'ajob_1:e1:8']);
    expect(stepToggle('Read tests.py')).toHaveAttribute('aria-expanded', 'true');
    expectEveryAnchorOnce();
  });

  it('fold with the rest of a completed turn in Compact, counted as their start alone', () => {
    const done = turn.map((event) =>
      event.kind === 'tool_use' && !event.starter
        ? { ...event, resultState: 'received' as const, output: ['Done.'] }
        : event,
    );
    draw(done, 'compact', true);
    expectEveryAnchorOnce();

    fireEvent.click(workLine('3 steps'));
    expectEveryAnchorOnce();
    fireEvent.click(stepToggle('Review the backend'));
    expect(callAnchors(subagent('Review the backend'))).toEqual([
      'ajob_1:e1:4',
      'ajob_1:e1:6',
      'ajob_1:e1:8',
    ]);
    expectEveryAnchorOnce();
  });
});
