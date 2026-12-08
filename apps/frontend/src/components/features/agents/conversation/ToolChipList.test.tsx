// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import type { AgentEvent } from '../types';
import { EventList, EventRow } from './ChatMessages';
import { foldedChips } from './ToolChipList';

// A run's chips wrap rather than scroll sideways, so each one has room; jsdom
// lays nothing out, so `e2e/tool-call-chips.spec.ts` measures that. These
// tests pin which chips a long run keeps, how its folds open and close, and
// that every call keeps the reading anchor `transcriptGeometry` measures.

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

const jobId = 'ajob_1';
const renderEvent = (event: AgentEvent, _index: number, blockKey: string) => (
  <EventRow event={event} blockKey={blockKey} />
);

/** A Read that returned normally. */
function call(id: number, change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Read',
    detail: `file ${id}`,
    input: { file_path: `file ${id}` },
    output: [`contents ${id}`],
    resultState: 'received',
    sourceEventId: id,
    ...change,
  };
}

/** A call that started a subagent, as Claude Code records it. */
const delegation = (id: number, description: string) =>
  call(id, { tool: 'Agent', detail: description, input: { description, prompt: description } });

/** Calls `first` up to `last`, a run of ordinary calls. */
const calls = (last: number, first = 1) =>
  Array.from({ length: last - first + 1 }, (_, index) => call(first + index));

function list(): HTMLElement {
  return screen.getByRole('list', { name: 'Tool calls' });
}

function chips(): HTMLElement[] {
  return within(list()).getAllByRole('listitem');
}

/**
 * What each chip says: the file a call read, the subagent it started, or a
 * fold. A chip reads its tool's name, then what the call ran on.
 */
function chipText(): string[] {
  return chips().map((chip) =>
    chip
      .textContent!.replace(/^Read (file \d+).*$/, '$1')
      .replace(/^Agent (.+)Result received$/, 'agent: $1'),
  );
}

const files = (ids: number[]) => ids.map((id) => `file ${id}`);

/** How many reading anchors each call of `ids` has on the page. */
function anchors(ids: number[]): number[] {
  return ids.map((id) => document.querySelectorAll(`[data-block-key="ajob_1:e${id}"]`).length);
}

const ids = (last: number, first = 1) =>
  Array.from({ length: last - first + 1 }, (_, index) => first + index);

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('foldedChips', () => {
  const unpinned = (count: number) => Array<boolean>(count).fill(false);

  it('folds nothing while every chip is pinned or among the latest two', () => {
    expect([0, 1, 2].map((count) => foldedChips(unpinned(count)))).toEqual([[], [], []]);
    expect(foldedChips([true, true, true, false, false])).toEqual([]);
    expect(foldedChips([true, true, true, true])).toEqual([]);
  });

  it('folds every chip but the latest two, however few it folds', () => {
    expect(foldedChips(unpinned(3))).toEqual([{ start: 0, end: 1 }]);
    expect(foldedChips(unpinned(12))).toEqual([{ start: 0, end: 10 }]);
    expect(foldedChips(unpinned(300))).toEqual([{ start: 0, end: 298 }]);
  });

  it('never folds a pinned chip, which splits the fold around it', () => {
    const run = [true, false, false, false, true, false, false, false];
    expect(foldedChips(run)).toEqual([
      { start: 1, end: 4 },
      { start: 5, end: 6 },
    ]);
    expect(foldedChips([false, false, true, false, false])).toEqual([{ start: 0, end: 2 }]);
    // The latest two stay in view whether pinned or not.
    expect(foldedChips([false, false, false, true])).toEqual([{ start: 0, end: 2 }]);
  });
});

describe('the chips of a run', () => {
  it('shows both chips of a run of two, in a list that takes focus', () => {
    render(<EventList events={calls(2)} jobId={jobId} renderEvent={renderEvent} />);

    expect(chipText()).toEqual(files(ids(2)));
    expect(within(list()).queryByRole('button', { name: /more$/ })).not.toBeInTheDocument();
    // A row that could scroll sideways hid every chip past the column's edge.
    expect(list()).toHaveClass('flex-wrap');
    expect(list()).not.toHaveClass('overflow-x-auto');
    list().focus();
    expect(list()).toHaveFocus();
  });

  it('folds all but the latest two calls into a chip that counts them, keeping every anchor', () => {
    render(<EventList events={calls(12)} jobId={jobId} renderEvent={renderEvent} />);

    expect(chipText()).toEqual(['+10 more', ...files([11, 12])]);
    const fold = chips()[0];
    expect(within(fold).getByRole('button', { name: '+10 more' })).toBeVisible();
    expect(anchors(ids(12))).toEqual(ids(12).map(() => 1));
    // The folded calls' anchors are laid over their fold, out of the accessibility tree.
    for (const id of ids(10)) {
      const anchor = document.querySelector(`[data-block-key="ajob_1:e${id}"]`);
      expect(fold).toContainElement(anchor as HTMLElement);
      expect(anchor).toHaveAttribute('aria-hidden', 'true');
      expect(anchor).toBeEmptyDOMElement();
    }
    // The disclosure still lists every call.
    fireEvent.click(screen.getByRole('button', { name: 'Show tool calls' }));
    for (const id of ids(12)) expect(screen.getByText(`contents ${id}`)).toBeVisible();
  });

  it('folds even one call, so a run never shows more than two of its own', () => {
    render(<EventList events={calls(3)} jobId={jobId} renderEvent={renderEvent} />);

    expect(chipText()).toEqual(['+1 more', ...files([2, 3])]);
    expect(anchors(ids(3))).toEqual([1, 1, 1]);
  });

  it('opens the fold in place, focuses what it revealed, and closes it again', () => {
    const inspect = vi.fn();
    render(
      <EventList
        events={calls(12)}
        jobId={jobId}
        renderEvent={renderEvent}
        onInspectEvent={inspect}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: '+10 more' }));

    expect(chipText()).toEqual([...files(ids(12)), 'Show fewer']);
    expect(screen.getByRole('button', { name: 'Inspect Read: file 1' })).toHaveFocus();
    expect(anchors(ids(12))).toEqual(ids(12).map(() => 1));
    for (const id of ids(12)) {
      expect(document.querySelector(`[data-block-key="ajob_1:e${id}"]`)).toBe(chips()[id - 1]);
    }
    fireEvent.click(screen.getByRole('button', { name: 'Inspect Read: file 7' }));
    expect(inspect).toHaveBeenCalledWith(calls(12)[6], jobId);

    fireEvent.click(screen.getByRole('button', { name: 'Show fewer' }));

    expect(chipText()).toEqual(['+10 more', ...files([11, 12])]);
    expect(screen.getByRole('button', { name: '+10 more' })).toHaveFocus();
    expect(anchors(ids(12))).toEqual(ids(12).map(() => 1));
  });

  it('focuses the list when the first chip it revealed has no control', () => {
    render(<EventList events={calls(12)} jobId={jobId} renderEvent={renderEvent} />);
    fireEvent.click(screen.getByRole('button', { name: '+10 more' }));
    expect(list()).toHaveFocus();
  });

  it('keeps every call that starts a subagent in view, splitting the fold around it', () => {
    const events = [
      delegation(1, 'Review the backend'),
      ...calls(5, 2),
      delegation(6, 'Review the frontend'),
      ...calls(10, 7),
    ];
    const inspect = vi.fn();
    // As the transcript draws them: as chips, beside the calls around them.
    render(
      <EventList
        events={events}
        jobId={jobId}
        renderEvent={renderEvent}
        onInspectEvent={inspect}
        showActivityDetails={false}
      />,
    );

    // The two subagents, and of the eight reads only the latest two.
    expect(chipText()).toEqual([
      'agent: Review the backend',
      '+4 more',
      'agent: Review the frontend',
      '+2 more',
      ...files([9, 10]),
    ]);
    expect(anchors(ids(10))).toEqual(ids(10).map(() => 1));

    // Either fold opens the whole run; closing it hands focus back to the one opened.
    fireEvent.click(screen.getByRole('button', { name: '+2 more' }));
    expect(chips()).toHaveLength(11);
    expect(screen.getByRole('button', { name: 'Inspect Read: file 7' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Show fewer' }));
    expect(screen.getByRole('button', { name: '+2 more' })).toHaveFocus();
  });

  it('pins only the call that starts a subagent, not the calls that wait on one', () => {
    const wait = (id: number) => call(id, { tool: 'wait', detail: 'wait', input: { ids: ['t1'] } });
    const events = [
      call(1, { tool: 'spawn_agent', detail: 'spawn', input: { message: 'Review the docs' } }),
      wait(2),
      wait(3),
      wait(4),
      // An MCP server may name a tool anything, and none of its tools is delegation.
      call(5, { tool: 'mcp__tracker__task', detail: 'task', input: { description: 'File it' } }),
    ];
    render(
      <EventList
        events={events}
        jobId={jobId}
        renderEvent={renderEvent}
        showActivityDetails={false}
      />,
    );

    expect(chipText()).toEqual([
      expect.stringMatching(/^spawn_agent /),
      '+2 more',
      expect.stringMatching(/^wait/),
      // An MCP tool goes by its own name, after the server it belongs to.
      expect.stringMatching(/^tracker · task File it/),
    ]);
  });

  it('keeps a call that failed or never finished in view among the folded ones', () => {
    const events = [
      ...calls(3),
      call(4, { resultState: 'failed', outputIsError: true }),
      ...calls(8, 5),
      call(9, { resultState: 'cancelled' }),
      ...calls(12, 10),
    ];
    render(<EventList events={events} jobId={jobId} renderEvent={renderEvent} />);

    expect(chipText()).toEqual([
      '+3 more',
      'file 4',
      '+4 more',
      'file 9',
      '+1 more',
      ...files([11, 12]),
    ]);
    expect(chips()[1]).toHaveTextContent('Call failed');
    expect(chips()[3]).toHaveTextContent('Call interrupted');
    expect(anchors(ids(12))).toEqual(ids(12).map(() => 1));
  });

  it('keeps the call a running turn waits on in view as the run grows', () => {
    const waiting = (id: number) => call(id, { resultState: 'waiting', output: undefined });
    const props = { jobId, renderEvent };
    const { rerender } = render(<EventList {...props} events={[...calls(11), waiting(12)]} />);
    const fold = chips()[0];
    expect(chips().at(-1)).toHaveTextContent(/^Read file 12Waiting for result$/);

    rerender(<EventList {...props} events={[...calls(12), waiting(13)]} />);

    expect(chipText()).toEqual(['+11 more', ...files([12, 13])]);
    // The fold stays the same element as it counts one more.
    expect(chips()[0]).toBe(fold);
    expect(chips().at(-1)).toHaveTextContent(/^Read file 13Waiting for result$/);
    expect(anchors(ids(13))).toEqual(ids(13).map(() => 1));
  });

  it('opens a long run in Detailed and folds it again in the other presentations', () => {
    const props = { events: calls(12), jobId, renderEvent };
    const { rerender } = render(<EventList {...props} presentation="detailed" />);
    expect(chipText()).toEqual([...files(ids(12)), 'Show fewer']);

    rerender(<EventList {...props} presentation="standard" />);
    expect(chipText()).toEqual(['+10 more', ...files([11, 12])]);
    // A change of presentation moves no focus.
    expect(document.body).toHaveFocus();

    rerender(<EventList {...props} presentation="compact" />);
    expect(chips().map((chip) => chip.textContent)).toEqual([
      '+10 more',
      ...Array(2).fill('ReadResult received'),
    ]);
  });

  it('keeps an opened fold while its folded process is closed', () => {
    const events: AgentEvent[] = [
      { kind: 'thinking', text: 'Read every file.', sourceEventId: 100 },
      ...calls(12),
      { kind: 'message', text: 'Every file is read.', sourceEventId: 101 },
    ];
    render(
      <EventList
        events={events}
        jobId={jobId}
        renderEvent={renderEvent}
        presentation="compact"
        completed
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Show process (13)' }));
    expect(chips()).toHaveLength(3);
    fireEvent.click(screen.getByRole('button', { name: '+10 more' }));
    expect(chips()).toHaveLength(13);
    fireEvent.click(screen.getByRole('button', { name: 'Hide process (13)' }));
    expect(screen.queryByRole('list', { name: 'Tool calls' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Show process (13)' }));
    expect(chips()).toHaveLength(13);
    expect(chips().at(-1)).toHaveTextContent(/^Show fewer$/);
  });
});

describe('a long run in Chinese', () => {
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  it('counts its fold and offers the way back in Chinese', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <EventList events={calls(12)} jobId={jobId} renderEvent={renderEvent} />
      </LocaleProvider>,
    );

    const run = screen.getByRole('list', { name: '工具调用' });
    fireEvent.click(within(run).getByRole('button', { name: '还有 10 个' }));
    expect(within(run).getAllByRole('listitem')).toHaveLength(13);
    fireEvent.click(within(run).getByRole('button', { name: '收起' }));
    expect(within(run).getByRole('button', { name: '还有 10 个' })).toHaveFocus();
  });
});
