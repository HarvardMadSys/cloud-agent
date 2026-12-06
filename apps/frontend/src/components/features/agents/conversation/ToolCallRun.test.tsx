// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentEvent } from '../types';
import { EventList, EventRow } from './ChatMessages';
import { toolChips } from './ToolCallRun';

// Subagents' calls arrive interleaved with the main agent's. These tests pin
// how a run shows them: the ones that returned normally fold into one chip, and
// everything a reader may need to act on keeps a chip of its own.

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

const jobId = 'ajob_1';
const renderEvent = (event: AgentEvent, _index: number, blockKey: string) => (
  <EventRow event={event} blockKey={blockKey} />
);

/** A Read that returned normally; `owner` makes it a call of that subagent. */
function call(id: number, owner?: string, change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Read',
    detail: `file ${id}`,
    input: { file_path: `file ${id}` },
    output: [`contents ${id}`],
    resultState: 'received',
    sourceEventId: id,
    ...(owner ? { parentToolUseId: owner } : {}),
    ...change,
  };
}

function chips(): HTMLElement[] {
  return within(screen.getByRole('list', { name: 'Tool calls' })).getAllByRole('listitem');
}

function anchors(ids: number[]): number[] {
  return ids.map((id) => document.querySelectorAll(`[data-block-key="ajob_1:e${id}"]`).length);
}

afterEach(cleanup);

describe('toolChips', () => {
  const item = (event: ToolUseEvent) => ({ event, blockKey: `ajob_1:e${event.sourceEventId}` });

  it('folds returned subagent calls into one chip where the first of them stood', () => {
    const tools = [call(1), call(2, 'a'), call(3), call(4, 'b'), call(5, 'a')].map(item);

    expect(toolChips(tools)).toEqual([
      { kind: 'call', tool: tools[0] },
      { kind: 'subagents', calls: [tools[1], tools[3], tools[4]] },
      { kind: 'call', tool: tools[2] },
    ]);
  });

  it('keeps a lone subagent call, and each call to act on, as a chip of its own', () => {
    const lone = [
      call(1),
      call(2, 'a'),
      call(3, 'b', { resultState: 'waiting', output: undefined }),
    ].map(item);
    expect(toolChips(lone)).toEqual(lone.map((tool) => ({ kind: 'call', tool })));

    const tools = [
      call(1, 'a'),
      call(2, 'a', { output: ['Permission denied'], outputIsError: true }),
      call(3, 'a', { resultState: 'cancelled', output: undefined }),
      call(4, 'b', { resultState: undefined, output: undefined }),
      // A subagent that starts one of its own keeps the way to that subagent.
      call(5, 'b', { tool: 'Agent', input: { description: 'Check', prompt: 'Check it.' } }),
      call(6, 'b'),
    ].map(item);
    expect(toolChips(tools)).toEqual([
      { kind: 'subagents', calls: [tools[0], tools[5]] },
      ...tools.slice(1, 5).map((tool) => ({ kind: 'call', tool })),
    ]);
  });
});

describe('subagent calls in a run', () => {
  it('counts one subagent and lists every call, folded ones inspectable, in the disclosure', () => {
    const inspect = vi.fn();
    const events = [call(1), call(2, 'a'), call(3, 'a'), call(4)];
    render(
      <EventList
        events={events}
        jobId={jobId}
        renderEvent={renderEvent}
        onInspectEvent={inspect}
      />,
    );

    expect(chips()).toHaveLength(3);
    expect(chips()[1]).toHaveTextContent(/^2 tool calls from a subagent$/);
    // Only the calls with a chip of their own can be inspected from the row.
    expect(screen.getAllByRole('button', { name: /^Inspect / })).toHaveLength(2);
    expect(anchors([1, 2, 3, 4])).toEqual([1, 1, 1, 1]);

    fireEvent.click(screen.getByRole('button', { name: 'Show tool calls' }));
    for (const event of events) expect(screen.getByText(event.output![0])).toBeVisible();
    for (const number of [1, 2, 3, 4]) {
      expect(screen.getByText(`Read · Call ${number}`)).toBeVisible();
    }
    const marks = screen.getAllByText('Subagent tool');
    expect(marks).toHaveLength(2);
    for (const mark of marks) expect(mark).toHaveAttribute('title', 'Delegated by a');
    fireEvent.click(screen.getByRole('button', { name: 'Inspect Read: file 3' }));
    expect(inspect).toHaveBeenCalledWith(events[2], jobId);
    // The disclosure adds no anchors: each call keeps the one its chip holds.
    expect(anchors([1, 2, 3, 4])).toEqual([1, 1, 1, 1]);
  });

  it('keeps calls to act on beside the fold while a turn runs', () => {
    render(
      <EventList
        events={[
          call(1, 'a'),
          call(2, 'b', { resultState: 'waiting', output: undefined }),
          call(3, 'b'),
          call(4, 'a', { resultState: 'failed', output: ['Exit 1'] }),
          call(5),
        ]}
        jobId={jobId}
        renderEvent={renderEvent}
      />,
    );

    const [fold, waiting, failed, main] = chips();
    expect(chips()).toHaveLength(4);
    expect(fold).toHaveTextContent(/^2 tool calls from 2 subagents$/);
    expect(waiting).toHaveTextContent('Waiting for result');
    expect(within(waiting).getByText('Subagent tool')).toHaveAttribute('title', 'Delegated by b');
    expect(failed).toHaveTextContent('Call failed');
    expect(within(failed).getByText('Subagent tool')).toHaveAttribute('title', 'Delegated by a');
    expect(within(main).queryByText('Subagent tool')).not.toBeInTheDocument();
  });

  it('folds a waiting call once its result arrives and keeps every anchor in place', () => {
    const props = { jobId, renderEvent };
    const waiting = [
      call(1),
      call(2, 'a'),
      call(3, 'b', { resultState: 'waiting', output: undefined }),
    ];
    const { rerender } = render(<EventList {...props} events={waiting} />);
    expect(chips()).toHaveLength(3);
    expect(screen.getAllByText('Subagent tool')).toHaveLength(2);

    rerender(<EventList {...props} events={[call(1), call(2, 'a'), call(3, 'b'), call(4, 'b')]} />);

    expect(chips()).toHaveLength(2);
    expect(chips()[1]).toHaveTextContent(/^3 tool calls from 2 subagents$/);
    expect(chips()[1]).toHaveAttribute('data-block-key', 'ajob_1:e2');
    expect(screen.queryByText('Subagent tool')).not.toBeInTheDocument();
    expect(anchors([1, 2, 3, 4])).toEqual([1, 1, 1, 1]);
  });

  it('hides a completed run with subagents behind one process disclosure in compact view', () => {
    const events: AgentEvent[] = [
      { kind: 'thinking', text: 'Split the review.', sourceEventId: 1 },
      call(2),
      call(3, 'a'),
      call(4, 'b'),
      call(5, 'a'),
      { kind: 'message', text: 'Both reviews are in.', sourceEventId: 6 },
    ];
    render(
      <EventList
        events={events}
        jobId={jobId}
        renderEvent={renderEvent}
        completed
        presentation="compact"
      />,
    );
    expect(screen.queryByRole('list', { name: 'Tool calls' })).not.toBeInTheDocument();
    expect(screen.getByText('Both reviews are in.')).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: 'Show process (5)' }));

    expect(screen.getAllByRole('list', { name: 'Tool calls' })).toHaveLength(1);
    expect(chips().map((chip) => chip.textContent)).toEqual([
      'ReadResult received',
      '3 tool calls from 2 subagents',
    ]);
    expect(anchors([1, 2, 3, 4, 5, 6])).toEqual([1, 1, 1, 1, 1, 1]);
  });
});
