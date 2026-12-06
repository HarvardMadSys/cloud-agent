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
// tests pin which chips a long run keeps, how its fold opens and closes, and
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

/** Calls `first` up to `last`, a run of ordinary calls. */
const calls = (last: number, first = 1) =>
  Array.from({ length: last - first + 1 }, (_, index) => call(first + index));

function list(): HTMLElement {
  return screen.getByRole('list', { name: 'Tool calls' });
}

function chips(): HTMLElement[] {
  return within(list()).getAllByRole('listitem');
}

/** What each chip says: the file a call read, or the fold and its way back. */
function chipText(): string[] {
  return chips().map((chip) => chip.textContent!.replace(/^Read: (file \d+).*$/, '$1'));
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
  it('folds nothing until a run holds two chips more than it keeps', () => {
    expect([0, 1, 7, 8].map(foldedChips)).toEqual([null, null, null, null]);
    expect(foldedChips(9)).toEqual({ start: 4, end: 6 });
    expect(foldedChips(300)).toEqual({ start: 4, end: 297 });
  });
});

describe('the chips of a run', () => {
  it('shows every chip of a run its fold would not shorten, in a list that takes focus', () => {
    render(<EventList events={calls(8)} jobId={jobId} renderEvent={renderEvent} />);

    expect(chipText()).toEqual(files(ids(8)));
    expect(within(list()).queryByRole('button', { name: /more$/ })).not.toBeInTheDocument();
    // A row that could scroll sideways hid every chip past the column's edge.
    expect(list()).toHaveClass('flex-wrap');
    expect(list()).not.toHaveClass('overflow-x-auto');
    list().focus();
    expect(list()).toHaveFocus();
  });

  it('folds the middle of a long run into a chip that counts it, keeping every anchor', () => {
    render(<EventList events={calls(12)} jobId={jobId} renderEvent={renderEvent} />);

    expect(chipText()).toEqual([...files([1, 2, 3, 4]), '+5 more', ...files([10, 11, 12])]);
    const fold = chips()[4];
    expect(within(fold).getByRole('button', { name: '+5 more' })).toBeVisible();
    expect(anchors(ids(12))).toEqual(ids(12).map(() => 1));
    // The folded calls' anchors are laid over their fold, out of the accessibility tree.
    for (const id of ids(9, 5)) {
      const anchor = document.querySelector(`[data-block-key="ajob_1:e${id}"]`);
      expect(fold).toContainElement(anchor as HTMLElement);
      expect(anchor).toHaveAttribute('aria-hidden', 'true');
      expect(anchor).toBeEmptyDOMElement();
    }
    // The disclosure still lists every call.
    fireEvent.click(screen.getByRole('button', { name: 'Show tool calls' }));
    for (const id of ids(12)) expect(screen.getByText(`contents ${id}`)).toBeVisible();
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

    fireEvent.click(screen.getByRole('button', { name: '+5 more' }));

    expect(chipText()).toEqual([...files(ids(12)), 'Show fewer']);
    expect(screen.getByRole('button', { name: 'Inspect Read: file 5' })).toHaveFocus();
    expect(anchors(ids(12))).toEqual(ids(12).map(() => 1));
    for (const id of ids(12)) {
      expect(document.querySelector(`[data-block-key="ajob_1:e${id}"]`)).toBe(chips()[id - 1]);
    }
    fireEvent.click(screen.getByRole('button', { name: 'Inspect Read: file 7' }));
    expect(inspect).toHaveBeenCalledWith(calls(12)[6], jobId);

    fireEvent.click(screen.getByRole('button', { name: 'Show fewer' }));

    expect(chipText()).toEqual([...files([1, 2, 3, 4]), '+5 more', ...files([10, 11, 12])]);
    expect(screen.getByRole('button', { name: '+5 more' })).toHaveFocus();
    expect(anchors(ids(12))).toEqual(ids(12).map(() => 1));
  });

  it('focuses the list when the first chip it revealed has no control', () => {
    render(<EventList events={calls(12)} jobId={jobId} renderEvent={renderEvent} />);
    fireEvent.click(screen.getByRole('button', { name: '+5 more' }));
    expect(list()).toHaveFocus();
  });

  it('keeps the call a running turn waits on in view as the run grows', () => {
    const waiting = (id: number) => call(id, { resultState: 'waiting', output: undefined });
    const props = { jobId, renderEvent };
    const { rerender } = render(<EventList {...props} events={[...calls(11), waiting(12)]} />);
    const first = chips()[0];
    expect(chips().at(-1)).toHaveTextContent(/^Read: file 12Waiting for result$/);

    rerender(<EventList {...props} events={[...calls(12), waiting(13)]} />);

    expect(chipText()).toEqual([...files([1, 2, 3, 4]), '+6 more', ...files([11, 12, 13])]);
    expect(chips()[0]).toBe(first);
    expect(chips().at(-1)).toHaveTextContent(/^Read: file 13Waiting for result$/);
    expect(anchors(ids(13))).toEqual(ids(13).map(() => 1));
  });

  it('opens a long run in Detailed and folds it again in the other presentations', () => {
    const props = { events: calls(12), jobId, renderEvent };
    const { rerender } = render(<EventList {...props} presentation="detailed" />);
    expect(chipText()).toEqual([...files(ids(12)), 'Show fewer']);

    rerender(<EventList {...props} presentation="standard" />);
    expect(chipText()).toEqual([...files([1, 2, 3, 4]), '+5 more', ...files([10, 11, 12])]);
    // A change of presentation moves no focus.
    expect(document.body).toHaveFocus();

    rerender(<EventList {...props} presentation="compact" />);
    expect(chips().map((chip) => chip.textContent)).toEqual([
      ...Array(4).fill('ReadResult received'),
      '+5 more',
      ...Array(3).fill('ReadResult received'),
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
    expect(chips()).toHaveLength(8);
    fireEvent.click(screen.getByRole('button', { name: '+5 more' }));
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
    fireEvent.click(within(run).getByRole('button', { name: '还有 5 个' }));
    expect(within(run).getAllByRole('listitem')).toHaveLength(13);
    fireEvent.click(within(run).getByRole('button', { name: '收起' }));
    expect(within(run).getByRole('button', { name: '还有 5 个' })).toHaveFocus();
  });
});
