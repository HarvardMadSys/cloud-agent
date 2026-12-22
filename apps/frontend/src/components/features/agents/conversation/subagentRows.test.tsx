// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { anchorCount, stepTitles, stepToggle, workLine } from '@/test/chatSteps';
import type { AgentEvent } from '../types';
import { EventList } from './ChatMessages';
import { SubagentLinks } from './SubagentSwitch';
import type { TranscriptPresentation } from './transcriptPresentation';

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

const jobId = 'ajob_1';
function launch(id: string, description: string, change: Partial<ToolUseEvent> = {}) {
  return {
    kind: 'tool_use',
    tool: 'Agent',
    id,
    detail: description,
    input: { description, subagent_type: 'code-reviewer', prompt: `${description}.` },
    resultState: 'waiting',
    ...change,
  } satisfies ToolUseEvent;
}

function child(parentToolUseId: string, file: string, sourceEventId: number): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Read',
    detail: file,
    input: { file_path: file },
    output: ['contents'],
    resultState: 'received',
    parentToolUseId,
    sourceEventId,
  };
}

/** Two subagents working at once, then the main agent's own call. */
const turn: AgentEvent[] = [
  { kind: 'thinking', text: 'Review both halves at once.', sourceEventId: 1 },
  launch('be', 'Review the backend', { sourceEventId: 2 }),
  launch('fe', 'Review the frontend', { sourceEventId: 3 }),
  child('be', 'catalog.py', 4),
  child('fe', 'ChatMessages.tsx', 5),
  child('be', 'queries.py', 6),
  child('fe', 'ratchet.json', 7),
  child('be', 'tests.py', 8),
  { ...child('', 'README.md', 9), parentToolUseId: undefined },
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
  for (const id of ids) expect(anchorCount(`${jobId}:e${id}`), `event ${id}`).toBe(1);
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
    expect(callAnchors(backend)).toEqual(['ajob_1:e4', 'ajob_1:e6', 'ajob_1:e8']);
    expect(stepTitles(frontend)).toEqual(['Review the frontend']);
    expectEveryAnchorOnce();
  });

  it('leave a start whose subagent made none here a row like any other', () => {
    // As while the subagent pane beside Chat shows the subagent's calls.
    draw([
      launch('be', 'Review the backend', { sourceEventId: 1 }),
      { ...child('', 'README.md', 2), parentToolUseId: undefined },
    ]);

    expect(stepTitles()).toEqual(['Review the backend', 'Read README.md']);
    expect(within(subagent('Review the backend')).queryByText(/\d calls?/)).toBeNull();
  });

  it("show the subagent's recorded state, or how its start ended when none is recorded", () => {
    draw([
      launch('be', 'Review the backend', {
        sourceEventId: 1,
        resultState: 'received',
        output: ['No issues found.'],
      }),
      child('be', 'catalog.py', 2),
      launch('fe', 'Review the frontend', { sourceEventId: 3 }),
      child('fe', 'ChatMessages.tsx', 4),
      launch('docs', 'Check the docs', {
        sourceEventId: 5,
        resultState: 'failed',
        outputIsError: true,
        output: ['Agent type general-purpose is not available.'],
      }),
      child('docs', 'web-app.md', 6),
      // Whether this result was the start's is unknown, so it records no state.
      launch('plan', 'Plan the fix', { sourceEventId: 7, resultState: 'unknown' }),
      child('plan', 'plan.md', 8),
    ]);

    expect(within(subagent('Review the backend')).getByText('Completed')).toBeVisible();
    expect(within(subagent('Review the frontend')).getByText('Running')).toBeVisible();
    expect(within(subagent('Check the docs')).getByText('Failed')).toBeVisible();
    const plan = subagent('Plan the fix');
    expect(within(plan).getByText('Pairing unknown')).toBeVisible();
    expect(plan.querySelector('[data-outcome]')).toHaveAttribute('data-outcome', 'unknown');
  });

  it('switch to the subagent and inspect the call that started it', () => {
    const open = vi.fn();
    const inspect = vi.fn();
    render(
      <SubagentLinks.Provider
        value={(_job, event) =>
          event.id === 'be'
            ? { activity: { description: 'Review the backend', title: 'Delegate task' }, open }
            : undefined
        }
      >
        <EventList events={turn} jobId={jobId} onInspectEvent={inspect} />
      </SubagentLinks.Provider>,
    );

    const backend = subagent('Review the backend');
    fireEvent.click(
      within(backend).getByRole('button', { name: 'Switch to subagent: Review the backend' }),
    );
    expect(open).toHaveBeenCalledTimes(1);
    fireEvent.click(stepToggle('Review the backend'));
    fireEvent.click(within(backend).getByRole('button', { name: 'Open in Trajectory' }));
    expect(inspect).toHaveBeenCalledWith(turn[1], jobId);
    fireEvent.click(stepToggle('Read tests.py'));
    fireEvent.click(
      within(backend).getByRole('button', { name: 'Open in Trajectory: Read tests.py' }),
    );
    expect(inspect).toHaveBeenCalledWith(turn[7], jobId);
  });

  it('open with their subagent in Detailed', () => {
    draw(turn, 'detailed');

    const backend = subagent('Review the backend');
    expect(stepToggle('Review the backend')).toHaveAttribute('aria-expanded', 'true');
    expect(callAnchors(backend)).toEqual(['ajob_1:e4', 'ajob_1:e6', 'ajob_1:e8']);
    expect(stepToggle('Read tests.py')).toHaveAttribute('aria-expanded', 'true');
    expectEveryAnchorOnce();
  });

  it('fold with the rest of a completed turn in Compact, counted as their start alone', () => {
    const done = turn.map((event) =>
      event.kind === 'tool_use' && !event.parentToolUseId
        ? { ...event, resultState: 'received' as const, output: ['Done.'] }
        : event,
    );
    draw(done, 'compact', true);
    expectEveryAnchorOnce();

    fireEvent.click(workLine('3 steps'));
    expectEveryAnchorOnce();
    fireEvent.click(stepToggle('Review the backend'));
    expect(callAnchors(subagent('Review the backend'))).toEqual([
      'ajob_1:e4',
      'ajob_1:e6',
      'ajob_1:e8',
    ]);
    expectEveryAnchorOnce();
  });
});
