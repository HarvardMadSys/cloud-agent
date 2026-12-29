// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { ComponentProps, ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SKELETON_DELAY_MS } from '@/lib/useSkeleton';

import { ListStale } from './ListHead';
import { rowOpener } from './listKeyboard';
import { ListTable, RowLine, RowName, type ListColumn } from './ListTable';
import { ENGLISH_LIST_WORDS, ListWordsProvider } from './listWords';

vi.mock('next/link', () => ({
  default: ({ children, ...link }: ComponentProps<'a'> & { children: ReactNode }) => (
    <a {...link}>{children}</a>
  ),
}));

interface Server {
  id: string;
  turns: number;
}
const SERVERS: Server[] = [
  { id: 'birch', turns: 3 },
  { id: 'cedar', turns: 7 },
  { id: 'elm', turns: 2 },
];
const onOpen = vi.fn<(id: string) => void>();
const COLUMNS: ListColumn<Server>[] = [
  {
    key: 'id',
    label: 'Server',
    cell: ({ id }) => (
      <>
        <RowName onOpen={() => onOpen(id)}>{id}</RowName>
        <RowLine>CloudLab</RowLine>
      </>
    ),
  },
  {
    key: 'turns',
    label: 'Turns',
    width: 'w-24',
    end: true,
    sorts: true,
    folds: 'phone',
    cell: ({ turns }) => turns,
  },
  {
    key: 'menu',
    label: 'Actions',
    labelHidden: true,
    width: 'w-11',
    cell: ({ id }) => <button>More for {id}</button>,
  },
];

function table(props: Partial<ComponentProps<typeof ListTable<Server>>> = {}) {
  const element = (
    <ListTable
      name="admin:servers"
      label="Servers"
      what="servers"
      columns={COLUMNS}
      rows={SERVERS}
      rowKey={({ id }) => id}
      loading={false}
      empty="No servers yet."
      {...props}
    />
  );
  return element;
}

const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
const row = (name: string) =>
  screen.getByRole('rowheader', { name: new RegExp(name) }).closest('tr')!;

beforeEach(() => {
  vi.useFakeTimers();
  onOpen.mockReset();
});
afterEach(async () => {
  cleanup();
  await vi.runAllTimersAsync();
  vi.useRealTimers();
});

describe('the rows', () => {
  it('open with a press anywhere on them, but not on their own controls', () => {
    render(table());
    fireEvent.click(within(row('cedar')).getByRole('cell', { name: '7' }));
    expect(onOpen).toHaveBeenLastCalledWith('cedar');
    // A drawer gives the focus back to what had it.
    expect(screen.getByRole('button', { name: 'cedar' })).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'birch' }));
    expect(onOpen).toHaveBeenLastCalledWith('birch');
    expect(onOpen).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByRole('button', { name: 'More for birch' }));
    expect(onOpen).toHaveBeenCalledTimes(2);
  });

  it('keep the press that ends a selection of their text', () => {
    vi.spyOn(window, 'getSelection').mockReturnValue({ toString: () => '7' } as Selection);
    render(table());
    fireEvent.click(within(row('cedar')).getByRole('cell', { name: '7' }));
    expect(onOpen).not.toHaveBeenCalled();
    vi.restoreAllMocks();
  });

  it('that are links open in a new tab with the keys that do so', () => {
    const pressed = vi.fn((event: MouseEvent) => event.preventDefault());
    render(
      table({
        columns: [
          {
            key: 'id',
            label: 'Server',
            cell: ({ id }) => <RowName href={`/admin/servers/${id}`}>{id}</RowName>,
          },
          ...COLUMNS.slice(1),
        ],
      }),
    );
    screen.getByRole('link', { name: 'cedar' }).addEventListener('click', pressed);
    fireEvent.click(within(row('cedar')).getByRole('cell', { name: '7' }), { metaKey: true });
    expect(pressed).toHaveBeenCalledOnce();
    expect(pressed.mock.calls[0][0]).toMatchObject({ metaKey: true, ctrlKey: false });
  });

  it('has the focus on the one whose page was opened, on the way back, and not on a new visit', () => {
    const links = [
      {
        key: 'id',
        label: 'Server',
        cell: ({ id }: Server) => <RowName href={`#${id}`}>{id}</RowName>,
      },
    ];
    const rows = Array.from({ length: 90 }, (_, at) => ({ id: `server-${at}`, turns: at }));
    window.history.replaceState({ router: 'its own' }, '');
    render(table({ columns: links, rows: rows.slice(0, 3) }));
    fireEvent.click(screen.getByRole('link', { name: 'server-1' }), { ctrlKey: true });
    expect(window.history.state).toEqual({ router: 'its own' });
    cleanup();

    const { rerender } = render(table({ columns: links, rows: rows.slice(60) }));
    fireEvent.click(screen.getByRole('link', { name: 'server-65' }));
    expect(window.history.state).toMatchObject({ router: 'its own' });
    rerender(<p>Its page</p>);
    // Drawn at once, though it is past the first screenful.
    rerender(table({ columns: links, rows }));
    expect(screen.getByRole('link', { name: 'server-65' })).toHaveFocus();
    cleanup();

    // Once it is off the list, the row now in its place has the focus, or the last one.
    render(table({ columns: links, rows: rows.slice(60).filter(({ id }) => id !== 'server-65') }));
    expect(screen.getByRole('link', { name: 'server-66' })).toHaveFocus();
    cleanup();
    render(table({ columns: links, rows: rows.slice(0, 3) }));
    expect(screen.getByRole('link', { name: 'server-2' })).toHaveFocus();
    cleanup();

    render(
      <>
        <input aria-label="Search" autoFocus />
        {table({ columns: links, rows })}
      </>,
    );
    expect(screen.getByLabelText('Search')).toHaveFocus();
    cleanup();

    window.history.replaceState(null, '');
    render(table({ columns: links, rows }));
    expect(document.body).toHaveFocus();
  });

  it('are walked with j and k, and one is marked while it is open', () => {
    render(
      <>
        <input aria-label="Search" />
        {table({ open: 'elm' })}
      </>,
    );
    const press = (key: string) => fireEvent.keyDown(document.activeElement!, { key });
    press('j');
    expect(screen.getByRole('button', { name: 'birch' })).toHaveFocus();
    press('j');
    expect(screen.getByRole('button', { name: 'cedar' })).toHaveFocus();
    press('k');
    press('k');
    expect(screen.getByRole('button', { name: 'birch' })).toHaveFocus();
    screen.getByRole('textbox').focus();
    press('j');
    expect(screen.getByRole('textbox')).toHaveFocus();
    expect(row('elm')).toHaveAttribute('data-open', 'true');
    expect(row('birch')).not.toHaveAttribute('data-open');
  });

  it('are walked behind the drawer that is open, but not from a field or under a menu', () => {
    const onWalk = vi.fn();
    render(
      <>
        {table({ open: 'cedar', onWalk })}
        <div role="dialog" aria-modal="true">
          <button>Close</button>
          <input aria-label="Words" />
          <div role="menu" tabIndex={-1} />
        </div>
      </>,
    );
    const press = (key: string, target: HTMLElement) => fireEvent.keyDown(target, { key });
    const close = screen.getByRole('button', { name: 'Close' });
    press('j', close);
    expect(onWalk).toHaveBeenLastCalledWith('elm');
    press('k', close);
    expect(onWalk).toHaveBeenLastCalledWith('birch');
    press('j', screen.getByRole('textbox'));
    press('j', screen.getByRole('menu'));
    expect(onWalk).toHaveBeenCalledTimes(2);
  });

  it('give the focus back to the row of a drawer, else to the first of the same list, else to its heading', () => {
    const other = SERVERS.map(({ id, turns }) => ({ id: `old-${id}`, turns }));
    const lists = (rows: Server[]) => (
      <>
        <h1 tabIndex={-1}>Servers</h1>
        {table({ rows: other, name: 'admin:servers:removed' })}
        <h2 id="here">Here</h2>
        {table({ rows })}
      </>
    );
    const { rerender } = render(lists(SERVERS));
    const opener = (key: string, heading?: string) =>
      rowOpener(key, 'admin:servers', heading).current;
    expect(opener('elm')).toBe(screen.getByRole('button', { name: 'elm' }));
    expect(opener('old-elm')).toBe(screen.getByRole('button', { name: 'birch' }));
    rerender(lists([]));
    expect(opener('elm')).toBe(screen.getByRole('heading', { name: 'Servers' }));
    expect(opener('elm', '#here')).toBe(screen.getByRole('heading', { name: 'Here' }));
  });

  it('are sorted by a heading that says which way', () => {
    const onSort = vi.fn();
    const { rerender } = render(table({ sort: { key: 'id', direction: 'asc', onSort } }));
    const heading = screen.getByRole('columnheader', { name: 'Turns' });
    expect(heading).not.toHaveAttribute('aria-sort');
    fireEvent.click(within(heading).getByRole('button', { name: 'Turns' }));
    expect(onSort).toHaveBeenCalledWith('turns');
    rerender(table({ sort: { key: 'turns', direction: 'desc', onSort } }));
    expect(screen.getByRole('columnheader', { name: 'Turns' })).toHaveAttribute(
      'aria-sort',
      'descending',
    );
  });

  it('are ticked one by one or all at once', () => {
    const onTick = vi.fn();
    const ticks = { ticked: new Set(['birch']), onTick, name: ({ id }: Server) => id };
    const { rerender } = render(table({ ticks }));
    const all = screen.getByRole('checkbox', { name: 'Select all' });
    expect(all).toBePartiallyChecked();
    expect(screen.getByRole('checkbox', { name: 'Select birch' })).toBeChecked();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select elm' }));
    expect(onTick).toHaveBeenLastCalledWith(['elm'], true);
    // Beside the box too, where a press would else open the row.
    fireEvent.click(within(row('cedar')).getAllByRole('cell')[0].firstElementChild!);
    expect(onTick).toHaveBeenLastCalledWith(['cedar'], true);
    expect(onOpen).not.toHaveBeenCalled();
    fireEvent.click(all);
    expect(onTick).toHaveBeenLastCalledWith(['birch', 'cedar', 'elm'], true);
    rerender(table({ ticks: { ...ticks, ticked: new Set(SERVERS.map(({ id }) => id)) } }));
    expect(all).toBeChecked();
    fireEvent.click(all);
    expect(onTick).toHaveBeenLastCalledWith(['birch', 'cedar', 'elm'], false);
  });

  it('are drawn a screenful first, again for other rows, but not for more of the same', async () => {
    const many = (name: string, count: number) =>
      Array.from({ length: count }, (_, at) => ({ id: `${name}-${at}`, turns: at }));
    const drawn = () => screen.getAllByRole('rowheader').length;
    /** One step in each frame. */
    const drawAll = async () => {
      for (let frame = 0; frame < 6; frame += 1) await pass(20);
    };
    const { rerender } = render(table({ rows: many('birch', 50) }));
    expect(drawn()).toBeLessThan(50);
    await drawAll();
    expect(drawn()).toBe(50);
    rerender(table({ rows: many('birch', 50) }));
    expect(drawn()).toBe(50);
    rerender(table({ rows: many('birch', 60) }));
    expect(drawn()).toBe(50);
    await drawAll();
    rerender(table({ rows: many('elm', 50) }));
    expect(drawn()).toBeLessThan(50);
    await drawAll();
    expect(drawn()).toBe(50);
  });

  it('lose the columns that fold, headings and cells alike', () => {
    render(table());
    expect(screen.getByRole('columnheader', { name: 'Turns' })).toHaveClass('list-phone:hidden');
    expect(within(row('elm')).getByRole('cell', { name: '2' })).toHaveClass('list-phone:hidden');
  });
});

describe('what stands in the place of the rows', () => {
  it.each([
    ['while others are read', { rows: null, loading: true }],
    ['where a page past the end has none', { rows: [] }],
    ['where they could not be read', { rows: null, error: 'The database is busy.' }],
  ])('keeps the way to the other pages under it %s', (_when, state) => {
    const more = <button>Previous</button>;
    const { rerender } = render(table({ more }));
    const previous = screen.getByRole('button', { name: 'Previous' });
    rerender(table({ more, ...state }));
    expect(screen.getByRole('button', { name: 'Previous' })).toBe(previous);
  });

  it('is an outline with the same headings while they are first read', async () => {
    const { container, rerender } = render(table({ rows: null, loading: true }));
    expect(screen.getByRole('status')).toHaveTextContent('Loading servers…');
    const outline = container.querySelector('[data-outline="admin:servers"]')!;
    expect(outline).toHaveClass('invisible');
    await pass(SKELETON_DELAY_MS);
    expect(outline).not.toHaveClass('invisible');
    expect([...outline.querySelectorAll('th')].map((head) => head.textContent)).toEqual([
      'Server',
      'Turns',
      'Actions',
    ]);
    rerender(table());
    expect(row('birch')).toBeVisible();
  });

  it('is the rows before, dimmed, while others are read', () => {
    const { rerender } = render(table({ more: <button>Show more</button> }));
    rerender(table({ rows: null, loading: true }));
    expect(screen.getByRole('table')).toHaveAttribute('aria-busy', 'true');
    expect(row('birch')).toBeInTheDocument();
    rerender(table({ rows: [SERVERS[2]] }));
    expect(screen.getByRole('table')).not.toHaveAttribute('aria-busy');
    expect(screen.queryByText('birch')).not.toBeInTheDocument();
  });

  it('is why they could not be read, never the rows of another filter', () => {
    const onRetry = vi.fn();
    const { rerender } = render(table());
    rerender(table({ rows: null, error: 'The database is busy.', onRetry }));
    expect(screen.queryByText('birch')).not.toBeInTheDocument();
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Could not load servers.The database is busy.');
    fireEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it('is one line where there are none, or that none match, with the way back', () => {
    const onClearFilters = vi.fn();
    const { rerender } = render(table({ rows: [], onClearFilters }));
    expect(screen.getByText('No servers yet.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
    rerender(table({ rows: [], filtered: true, onClearFilters }));
    expect(screen.getByRole('status')).toHaveTextContent('No servers match');
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(onClearFilters).toHaveBeenCalledOnce();
  });
});

it('says over rows from before when they were read, and why not since', () => {
  vi.setSystemTime(new Date(2026, 11, 28, 9, 40));
  const onRetry = vi.fn();
  render(
    <ListStale
      readAt={new Date(2026, 11, 28, 9, 12).getTime()}
      reason="The server did not answer."
      onRetry={onRetry}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent(
    'Could not refresh. Showing 09:12.The server did not answer.',
  );
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(onRetry).toHaveBeenCalledOnce();
});

it('says an earlier read in the language of the page', () => {
  const words = {
    ...ENGLISH_LIST_WORDS,
    stale: (time: string) => `无法刷新，显示 ${time} 的内容。`,
    time: { locale: 'zh-CN', unavailable: '不可用' } as const,
  };
  vi.setSystemTime(new Date(2026, 11, 28, 20, 30));
  render(
    <ListWordsProvider value={words}>
      <ListStale readAt={new Date(2026, 11, 27, 9, 12).getTime()} reason="" onRetry={vi.fn()} />
    </ListWordsProvider>,
  );
  expect(screen.getByRole('status')).toHaveTextContent('无法刷新，显示 昨天 09:12 的内容。');
});
