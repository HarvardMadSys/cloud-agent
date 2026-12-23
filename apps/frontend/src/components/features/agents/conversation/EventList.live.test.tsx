// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { displayJob } from '@/test/displayJob';
import type { AgentEvent, AgentJob, ToolUseEvent } from '../types';
import { EventList } from './ChatMessages';
import { RowDisclosureProvider } from './steps/rowDisclosure';
import type { TranscriptPresentation } from './transcriptPresentation';

const jobId = 'ajob_1';

function call(id: number, change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Bash',
    id: `call_${id}`,
    detail: `step ${id}`,
    input: { command: `step ${id}`, description: `Do step ${id}` },
    output: ['done'],
    resultState: 'received',
    attemptNo: 1,
    sourceEventId: id,
    ...change,
  };
}

const waiting = (id: number, change: Partial<ToolUseEvent> = {}) =>
  call(id, { output: undefined, resultState: 'waiting', at: '2026-12-22T10:00:00Z', ...change });

const said = (id: number, text: string): AgentEvent => ({
  kind: 'message',
  text,
  attemptNo: 1,
  sourceEventId: id,
});
const thought = (id: number): AgentEvent => ({
  kind: 'thinking',
  text: 'Consider the parser.',
  attemptNo: 1,
  sourceEventId: id,
});

function thinking(change: Partial<AgentJob> = {}): AgentJob {
  return displayJob({
    id: jobId,
    state: 'running',
    liveNote: 'Waiting for LLM response',
    liveNoteStartedAt: '2026-12-22T10:00:00Z',
    ...change,
  });
}

const calling = (event: ToolUseEvent) =>
  thinking({ liveNote: 'Running tool call', liveTool: { call: event } });

function view(events: AgentEvent[], job: AgentJob, presentation: TranscriptPresentation) {
  return (
    <RowDisclosureProvider>
      <EventList {...{ events, jobId, presentation }} live running={{ job }} />
    </RowDisclosureProvider>
  );
}

const regions = () => screen.queryAllByRole('status', { name: 'Agent status' });

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime('2026-12-22T10:00:12Z');
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('what the running agent does, read out', () => {
  it.each(['compact', 'standard', 'detailed'] as const)(
    'comes from one region that stays, whatever shows the words (%s)',
    (level) => {
      const before = [said(1, 'Now the tests.')];
      const { rerender } = render(view(before, thinking(), level));
      const [region] = regions();
      expect(region).toHaveTextContent('Thinking…');

      rerender(view([...before, waiting(2)], calling(waiting(2)), level));
      expect(regions()).toEqual([region]);
      expect(region).toHaveTextContent('Running step 2');

      const retry: AgentEvent = { kind: 'model_retry', attempt: 1, attemptNo: 1, sourceEventId: 3 };
      rerender(view([...before, call(2), retry], thinking(), level));
      expect(regions()).toEqual([region]);
      // The row of the retried request says what the run waits for.
      expect(region).toHaveTextContent(/^$/);

      rerender(view([...before, call(2)], thinking(), level));
      expect(regions()).toEqual([region]);
      expect(region).toHaveTextContent('Thinking…');
    },
  );
});

describe('the line at the end', () => {
  const ground = () => regions()[0].closest('[data-ground-end]');

  it('ends the ground of the steps above it, where the next step will stand', () => {
    const { rerender } = render(view([said(1, 'Now the tests.')], thinking(), 'standard'));
    expect(ground()).toBeNull();

    const steps = [said(1, 'Now the tests.'), call(2)];
    rerender(view(steps, thinking(), 'standard'));
    expect(ground()?.previousElementSibling).toHaveAttribute('data-step-group');

    // The row of the running call says it, so the ground ends with that row.
    rerender(view([...steps, waiting(3)], calling(waiting(3)), 'standard'));
    expect(ground()).toBeNull();

    rerender(view([...steps, said(3, 'They pass.')], thinking(), 'standard'));
    expect(ground()).toBeNull();
  });

  it('has no ground to end under reasoning alone', () => {
    render(view([thought(1)], thinking(), 'detailed'));
    expect(ground()).toBeNull();
  });
});

describe('a call a running subagent makes', () => {
  const launch = (change: Partial<ToolUseEvent> = {}) =>
    waiting(1, {
      tool: 'Agent',
      input: { description: 'Review the backend', prompt: 'Read it.' },
      at: '2026-12-22T09:59:00Z',
      ...change,
    });
  const nested = waiting(2, { parentToolUseId: 'call_1' });
  const row = () => screen.getByRole('button', { name: /Review the backend/ });
  /** The words at the end of the list, which show only where no row says them. */
  const endLine = () => regions()[0].closest('.sr-only') === null;

  it('is named by the closed row that holds it, with its time', () => {
    const { rerender } = render(view([launch(), nested], calling(nested), 'standard'));
    expect(row()).toHaveTextContent('Do step 2');
    expect(row()).toHaveTextContent('12s');
    expect(endLine()).toBe(false);

    fireEvent.click(row());
    expect(row()).not.toHaveTextContent('Do step 2');
    expect(screen.getByRole('button', { name: /Do step 2/ })).toBeVisible();
    fireEvent.click(row());

    rerender(view([launch(), call(2, { parentToolUseId: 'call_1' })], thinking(), 'standard'));
    expect(row()).not.toHaveTextContent('Do step 2');
  });

  it('is left to the end line by the closed row of one sent to the background', () => {
    const started = launch({
      input: { description: 'Review the backend', prompt: 'Read it.', run_in_background: true },
      resultState: 'received',
      output: ['Async agent launched successfully.'],
    });
    render(view([started, nested], calling(nested), 'standard'));
    expect(row()).not.toHaveTextContent('Do step 2');
    expect(endLine()).toBe(true);
    expect(regions()[0]).toHaveTextContent('Running step 2');

    // Open, its own row shows the call.
    fireEvent.click(row());
    expect(endLine()).toBe(false);
    expect(screen.getByRole('button', { name: /Do step 2/ })).toBeVisible();
  });
});

describe('the live line in Compact', () => {
  const toggle = () => screen.getByRole('button', { name: /, after|^Do step/ });

  it('takes the focus of a message that folds into it, without scrolling', () => {
    const talk = [call(1), said(2, 'See [the guide](https://a.example/guide).')];
    const { rerender } = render(view(talk, thinking(), 'compact'));
    screen.getByRole('link', { name: 'the guide' }).focus();
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    rerender(view([...talk, waiting(3)], calling(waiting(3)), 'compact'));
    expect(screen.queryByRole('link', { name: 'the guide' })).toBeNull();
    expect(toggle()).toHaveFocus();
    expect(focus).toHaveBeenCalledWith({ preventScroll: true });
    focus.mockRestore();
  });

  it('also when that message is what it starts with, and never takes focus from elsewhere', () => {
    const talk = [said(2, 'See [the guide](https://a.example/guide).')];
    const page = (events: AgentEvent[], job: AgentJob) => (
      <>
        <button type="button">Elsewhere</button>
        {view(events, job, 'compact')}
      </>
    );
    const { rerender } = render(page(talk, thinking()));
    screen.getByRole('link', { name: 'the guide' }).focus();
    rerender(page([...talk, waiting(3)], calling(waiting(3))));
    expect(toggle()).toHaveFocus();

    cleanup();
    const again = render(page(talk, thinking()));
    const elsewhere = screen.getByRole('button', { name: 'Elsewhere' });
    elsewhere.focus();
    again.rerender(page([...talk, waiting(3)], calling(waiting(3))));
    expect(elsewhere).toHaveFocus();
  });

  it('is no toggle over reasoning alone, and keeps its reading places', () => {
    const { container, rerender } = render(view([thought(1), thought(2)], thinking(), 'compact'));
    const anchors = () =>
      [...container.querySelectorAll('[data-block-key]')].map((one) =>
        one.getAttribute('data-block-key'),
      );
    expect(within(container).queryByRole('button')).toBeNull();
    expect(container).toHaveTextContent('Thinking…');
    expect(anchors()).toEqual(
      [`${jobId}:e1`, `${jobId}:e2`].map((key) => expect.stringContaining(key)),
    );

    rerender(view([thought(1), thought(2), waiting(3)], calling(waiting(3)), 'compact'));
    expect(toggle()).toBeVisible();
    expect(anchors()).toHaveLength(3);
    fireEvent.click(toggle());
    expect(new Set(anchors()).size).toBe(3);
  });
});

describe('a subagent’s call drawn outside the row of its start', () => {
  it('says so in its tooltip and its name', () => {
    render(view([call(4, { parentToolUseId: 'toolu_gone' })], thinking(), 'standard'));
    const row = screen.getByRole('button', { name: /^Do step 4 Subagent tool/ });
    expect(row).toHaveAttribute('title', expect.stringContaining('Delegated by toolu_gone'));
    expect(within(row).getByText('Subagent tool')).toHaveClass('sr-only');
  });

  it('is not said of a call under that row, nor of the agent’s own', () => {
    const start = call(1, { tool: 'Agent', input: { description: 'Review it', prompt: 'Go.' } });
    render(view([start, call(2, { parentToolUseId: 'call_1' }), call(3)], thinking(), 'detailed'));
    expect(screen.getByRole('button', { name: /Do step 2/ })).toBeVisible();
    expect(screen.queryByText('Subagent tool')).toBeNull();
  });
});
