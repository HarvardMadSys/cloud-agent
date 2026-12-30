// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { ListTable, type ListColumn } from '@/components/features/admin/list/ListTable';
import { deferred } from '@/test/deferred';

import type { AdminView } from './adminKept';
import { LoadMore } from './CursorList';
import { ReadNotice } from './ReadNotice';
import { useCursorPages } from './useCursorPages';

interface Page {
  rows: string[];
  next_cursor: string | null;
}

const first = vi.fn<() => Promise<Page>>();
const next = vi.fn<() => Promise<Page>>();
const onDenied = vi.fn();
const view: AdminView<Page> = { last: () => null, read: first, reread: first, keep: () => {} };

const COLUMNS: ListColumn<string>[] = [{ key: 'name', label: 'Fruit', cell: (row) => row }];

/** Put together as the pages do. */
function List({ unreadable }: { unreadable?: string }) {
  const list = useCursorPages<Page>({
    first: view,
    unreadable,
    next,
    merge: (previous, more) => ({ ...more, rows: [...previous.rows, ...more.rows] }),
    onDenied,
  });
  return (
    <>
      <button type="button" onClick={list.reload}>
        Refresh
      </button>
      <ReadNotice error={list.error} stale={list.stale} what="fruits" onRetry={list.retry} />
      <ListTable
        name="test:fruits"
        label="Fruits"
        what="fruits"
        columns={COLUMNS}
        rows={list.page?.rows ?? null}
        rowKey={(row) => row}
        loading={list.loading}
        empty={<p>No fruit.</p>}
        more={<LoadMore list={list} what="fruits" />}
      />
    </>
  );
}

const rows = () => screen.queryAllByRole('rowheader').map((row) => row.textContent);
const press = async (name: string) => {
  await act(async () => fireEvent.click(screen.getByRole('button', { name })));
};
const lost = () => Promise.reject(new Error('Connection lost.'));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('says that it loads, then shows the rows, and offers more only while there is more', async () => {
  const answer = deferred<Page>();
  first.mockReturnValueOnce(answer.promise);
  render(<List />);
  expect(screen.getByRole('status')).toHaveTextContent(/^Loading fruits…$/);
  await act(async () => answer.resolve({ rows: ['apple'], next_cursor: 'c1' }));
  expect(rows()).toEqual(['apple']);
  expect(screen.queryByRole('status')).not.toBeInTheDocument();

  next.mockResolvedValueOnce({ rows: ['pear'], next_cursor: null });
  await press('Show more fruits');
  expect(rows()).toEqual(['apple', 'pear']);
  expect(screen.queryByRole('button', { name: /more/ })).not.toBeInTheDocument();
});

it('says that there are no rows', async () => {
  first.mockResolvedValueOnce({ rows: [], next_cursor: null });
  render(<List />);
  expect(await screen.findByText('No fruit.')).toBeVisible();
});

it('says under the rows why the next page failed, and Retry there reads that page', async () => {
  first.mockResolvedValueOnce({ rows: ['apple'], next_cursor: 'c1' });
  render(<List />);
  await act(async () => {});
  next.mockResolvedValueOnce({ rows: ['pear'], next_cursor: 'c2' });
  await press('Show more fruits');

  next.mockImplementationOnce(lost);
  const more = screen.getByRole('button', { name: 'Show more fruits' });
  more.focus();
  await press('Show more fruits');
  const alert = screen.getByRole('alert');
  expect(alert).toHaveTextContent(/^Connection lost\.$/);
  expect(screen.getByRole('table').compareDocumentPosition(alert)).toBe(
    Node.DOCUMENT_POSITION_FOLLOWING,
  );
  // The button pressed is the one that says Retry, and it still has the focus.
  expect(screen.getAllByRole('button', { name: 'Retry' })).toEqual([more]);
  expect(more).toHaveFocus();

  const again = deferred<Page>();
  next.mockReturnValueOnce(again.promise);
  await press('Retry');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(more).toHaveTextContent('Loading…');
  expect(more).toHaveAttribute('aria-disabled', 'true');
  expect(more).toHaveFocus();
  await press('Loading…');
  await act(async () => again.resolve({ rows: ['plum'], next_cursor: 'c3' }));
  expect(next).toHaveBeenCalledTimes(3);
  expect(first).toHaveBeenCalledTimes(1);
  expect(rows()).toEqual(['apple', 'pear', 'plum']);
});

it('says over the rows that a refresh failed, and Retry there keeps the later rows', async () => {
  first.mockResolvedValueOnce({ rows: ['apple'], next_cursor: 'c1' });
  render(<List />);
  await act(async () => {});
  next.mockResolvedValueOnce({ rows: ['pear'], next_cursor: null });
  await press('Show more fruits');

  first.mockImplementationOnce(lost);
  await press('Refresh');
  const alert = screen.getByRole('alert');
  expect(alert).toHaveTextContent('Connection lost. The fruits below are from the previous read.');
  expect(screen.getByRole('table').compareDocumentPosition(alert)).toBe(
    Node.DOCUMENT_POSITION_PRECEDING,
  );
  expect(rows()).toEqual(['apple', 'pear']);

  first.mockResolvedValueOnce({ rows: ['green apple'], next_cursor: 'C1' });
  next.mockResolvedValueOnce({ rows: ['green pear'], next_cursor: null });
  await press('Retry');
  expect(rows()).toEqual(['green apple', 'green pear']);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('offers no Retry for a list that cannot be read at all', () => {
  render(<List unreadable="This link is broken." />);
  expect(screen.getByRole('alert')).toHaveTextContent(/^This link is broken\.$/);
  expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
  expect(first).not.toHaveBeenCalled();
});
