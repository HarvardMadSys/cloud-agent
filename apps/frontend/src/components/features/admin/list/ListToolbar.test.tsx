// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openSelect } from '@/components/ui/__tests__/select';
import { SEARCH_SETTLE_MS } from '@/lib/useSearchText';

import { choiceFilter, linkFilter, textFilter } from './listFilters';
import { ListToolbar, type ListAction, type ListSelection } from './ListToolbar';
import { ENGLISH_LIST_WORDS, ListWordsProvider } from './listWords';

const INITIAL = { q: '', view: 'all', state: 'any', order: 'name', owner: '', team: 'Blue' };
type State = typeof INITIAL;
const seen = vi.fn<(state: State) => void>();

const STATES = [
  { value: 'any', label: 'Any state' },
  { value: 'running', label: 'Running' },
];
const ORDERS = [
  { value: 'name', label: 'Name' },
  { value: 'newest', label: 'Newest' },
];

function List({
  start = {},
  ordered = false,
  waiting = 3,
  teamPending,
  selection,
}: {
  start?: Partial<State>;
  ordered?: boolean;
  waiting?: number | null;
  teamPending?: boolean;
  selection?: ListSelection;
}) {
  const [state, setState] = useState<State>({ ...INITIAL, team: '', ...start });
  const change = (next: Partial<State>) => {
    seen({ ...state, ...next });
    setState({ ...state, ...next });
  };
  const team = linkFilter({
    key: 'team',
    label: 'Team',
    applied: state.team,
    pending: teamPending,
    onRemove: () => change({ team: '' }),
  });
  const order = choiceFilter({
    key: 'order',
    label: 'Order',
    value: state.order,
    initial: 'name',
    options: ORDERS,
    sorts: true,
    onChange: (value) => change({ order: value }),
  });
  return (
    <>
      <ListToolbar
        search={{ label: 'Find a server', value: state.q, onChange: (q) => change({ q }) }}
        views={{
          name: 'servers',
          items: [
            { value: 'all', label: 'All' },
            { value: 'waiting', label: 'Waiting', count: waiting, attention: true },
          ],
          current: state.view,
          onChange: (view) => change({ view }),
        }}
        filters={[
          ...(state.team ? [team] : []),
          choiceFilter({
            key: 'state',
            label: 'State',
            value: state.state,
            initial: 'any',
            options: STATES,
            onChange: (value) => change({ state: value }),
          }),
          textFilter({
            key: 'owner',
            label: 'Owner',
            value: state.owner,
            onChange: (owner) => change({ owner }),
          }),
          ...(ordered ? [order] : []),
        ]}
        onClearFilters={() => change({ ...INITIAL, team: '' })}
        onRefresh={() => undefined}
        selection={selection}
      />
      <a href="#next">Next</a>
    </>
  );
}

const field = () => screen.getByRole('searchbox', { name: 'Find a server' });
const settle = () => act(async () => vi.advanceTimersByTimeAsync(SEARCH_SETTLE_MS));
/** The panel is placed in a frame, and takes the focus once it is. */
async function openFilters(name: string | RegExp = 'Filter') {
  const button = screen.getByRole('button', { name });
  fireEvent.click(button);
  await act(async () => vi.advanceTimersByTimeAsync(50));
  return { button, panel: screen.getByRole('dialog') };
}

beforeEach(() => {
  vi.useFakeTimers();
  seen.mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('the search', () => {
  it('is reached with / from the page, and applies once typing pauses', async () => {
    render(<List />);
    fireEvent.keyDown(document.body, { key: '/' });
    expect(field()).toHaveFocus();
    fireEvent.change(field(), { target: { value: 'birch' } });
    expect(seen).not.toHaveBeenCalled();
    await settle();
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ q: 'birch' }));
  });

  it('of one part of the row applies too when its panel closes before typing pauses', async () => {
    render(<List />);
    const { panel } = await openFilters();
    fireEvent.change(within(panel).getByRole('searchbox', { name: 'Owner' }), {
      target: { value: 'ada ' },
    });
    fireEvent.keyDown(panel, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ owner: 'ada' }));
  });

  it('leaves / to a field and to a dialog', async () => {
    render(<List />);
    const { panel } = await openFilters();
    fireEvent.keyDown(within(panel).getByRole('searchbox', { name: 'Owner' }), { key: '/' });
    fireEvent.keyDown(panel, { key: '/' });
    expect(field()).not.toHaveFocus();
  });

  it('is emptied by Escape, and left by a second one', async () => {
    render(<List start={{ q: 'birch' }} />);
    field().focus();
    fireEvent.keyDown(field(), { key: 'Escape' });
    expect(field()).toHaveValue('');
    expect(field()).toHaveFocus();
    fireEvent.keyDown(field(), { key: 'Escape' });
    expect(field()).not.toHaveFocus();
    await settle();
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ q: '' }));
  });
});

describe('the views', () => {
  /** In the place of the count of Waiting. */
  const bone = () =>
    screen.getByRole('button', { name: /^Waiting/ }).querySelector('[class*="animate-pulse"]');

  it('press one at a time, with their counts', () => {
    render(<List />);
    const views = screen.getByRole('group', { name: 'Show' });
    expect(within(views).getByRole('button', { name: 'All' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByText('3')).toHaveClass('text-status-info');
    fireEvent.click(within(views).getByRole('button', { name: 'Waiting 3' }));
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ view: 'waiting' }));
  });

  it('have a bone in the place of a number until it is counted, and call for nothing at 0', () => {
    const { rerender } = render(<List waiting={null} />);
    expect(bone()).toBeInTheDocument();
    rerender(<List waiting={0} />);
    expect(bone()).toBeNull();
    expect(screen.getByText('0')).not.toHaveClass('text-status-info');
  });

  it('have a bone as wide as the count was that this browser showed last', () => {
    localStorage.clear();
    const { unmount } = render(<List waiting={null} />);
    expect(bone()).toHaveStyle({ width: '2ch' });
    unmount();
    render(<List waiting={132} />).unmount();
    render(<List waiting={null} />);
    expect(bone()).toHaveStyle({ width: '3ch' });
  });
});

describe('the filters', () => {
  it('are behind one button, apply at once, and are named under the bar until they are removed', async () => {
    render(<List />);
    expect(screen.queryByText('Owner')).not.toBeInTheDocument();
    const { panel } = await openFilters();
    expect(panel).toHaveFocus();
    const select = within(panel).getByRole('combobox', { name: 'State' });
    fireEvent.click(within(openSelect(select)).getByRole('option', { name: 'Running' }));
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ state: 'running' }));
    fireEvent.change(within(panel).getByRole('searchbox', { name: 'Owner' }), {
      target: { value: 'ada' },
    });
    await settle();
    expect(screen.getByRole('button', { name: 'Filter 2' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Remove the filter State' }));
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ state: 'any', owner: 'ada' }));
    expect(screen.getByRole('button', { name: 'Filter 1' })).toBeInTheDocument();
  });

  it('end together with one button, once there are two', () => {
    render(<List start={{ state: 'running', owner: 'ada', q: 'birch' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(seen).toHaveBeenLastCalledWith({ ...INITIAL, team: '' });
    cleanup();
    render(<List start={{ state: 'running' }} />);
    expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
    cleanup();
    // A search counts as one.
    render(<List start={{ state: 'running', q: 'birch' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(seen).toHaveBeenLastCalledWith({ ...INITIAL, team: '' });
  });

  it('close with Escape and with Tab past their end, back to the button', async () => {
    render(<List />);
    const first = await openFilters();
    fireEvent.keyDown(first.panel, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(first.button).toHaveFocus();
    const { button, panel } = await openFilters();
    const owner = within(panel).getByRole('searchbox', { name: 'Owner' });
    owner.focus();
    fireEvent.keyDown(owner, { key: 'Tab' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('are called Sort and filter where one of them orders the rows', async () => {
    render(<List ordered start={{ order: 'newest' }} />);
    const { panel } = await openFilters('Sort and filter 1');
    expect(within(panel).getByRole('combobox', { name: 'Order' })).toHaveTextContent('Newest');
  });

  it('show no name that is still read, and have the button beside it then', () => {
    const { rerender } = render(<List start={{ team: '01JF8Z6Q' }} teamPending />);
    expect(screen.getByText('Team')).toBeInTheDocument();
    expect(screen.queryByText('01JF8Z6Q')).toBeNull();
    const remove = () => screen.getByLabelText('Remove the filter Team');
    expect(remove()).toHaveClass('invisible');
    rerender(<List start={{ team: '01JF8Z6Q' }} />);
    expect(screen.getByText('01JF8Z6Q')).toBeInTheDocument();
    expect(remove()).not.toHaveClass('invisible');
  });

  it('name one that a link set, which has no field', async () => {
    render(<List start={{ team: 'Blue' }} />);
    expect(screen.getByText('Blue')).toBeInTheDocument();
    const { panel } = await openFilters();
    expect(within(panel).queryByText('Team')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove the filter Team' }));
    expect(seen).toHaveBeenLastCalledWith(expect.objectContaining({ team: '' }));
  });
});

describe('the focus, once a button that ends filters is gone with them', () => {
  const remove = (label: string) => {
    const button = screen.getByRole('button', { name: `Remove the filter ${label}` });
    button.focus();
    fireEvent.click(button);
  };
  const removal = (label: string) =>
    screen.getByRole('button', { name: `Remove the filter ${label}` });

  it('goes to the next filter, else to the one before, else to the Filter button', () => {
    render(<List start={{ team: 'Blue', state: 'running', owner: 'ada' }} />);
    remove('Team');
    expect(removal('State')).toHaveFocus();
    cleanup();
    render(<List start={{ team: 'Blue', state: 'running', owner: 'ada' }} />);
    remove('State');
    expect(removal('Owner')).toHaveFocus();
    remove('Owner');
    expect(removal('Team')).toHaveFocus();
    remove('Team');
    expect(screen.getByRole('button', { name: 'Filter' })).toHaveFocus();
  });

  it('goes to the Filter button from Clear filters', () => {
    render(<List start={{ team: 'Blue', state: 'running' }} />);
    const clear = screen.getByRole('button', { name: 'Clear filters' });
    clear.focus();
    fireEvent.click(clear);
    expect(screen.getByRole('button', { name: 'Filter' })).toHaveFocus();
  });

  it('stays where the reader has it when a filter ends some other way', async () => {
    render(<List start={{ state: 'running' }} />);
    const { panel } = await openFilters('Filter 1');
    const select = within(panel).getByRole('combobox', { name: 'State' });
    fireEvent.click(within(openSelect(select)).getByRole('option', { name: 'Any state' }));
    expect(screen.queryByRole('button', { name: /^Remove/ })).toBeNull();
    expect(panel).toContainElement(document.activeElement as HTMLElement);
  });
});

describe('ticked rows', () => {
  it.each([
    ['the box that ticks them all', 'Select all'],
    ['the search where there is no row to tick', null],
  ])('give the focus from Clear to %s', (_, box) => {
    function Rows() {
      const [count, setCount] = useState(2);
      return (
        <section>
          <div>
            <List selection={{ count, actions: [], onClear: () => setCount(0) }} />
            {box && (
              <table>
                <thead>
                  <tr>
                    <th>
                      <input type="checkbox" aria-label={box} />
                    </th>
                  </tr>
                </thead>
              </table>
            )}
          </div>
        </section>
      );
    }
    render(<Rows />);
    const clear = screen.getByRole('button', { name: 'Clear' });
    clear.focus();
    fireEvent.click(clear);
    expect(screen.queryByRole('group', { name: /selected$/ })).toBeNull();
    expect(box ? screen.getByRole('checkbox', { name: box }) : field()).toHaveFocus();
  });

  it('keep the first action a button, and have the others in a menu where they do not fit', () => {
    const action = (label: string, rest: Partial<ListAction> = {}) => ({
      label,
      onSelect: vi.fn(),
      ...rest,
    });
    const actions = [
      action('Stop'),
      action('Remove'),
      action('Restore', { disabled: true }),
      action('Delete', { destructive: true }),
    ];
    const buttons = (some: ListAction[]) => {
      cleanup();
      render(<List selection={{ count: 2, actions: some, onClear: vi.fn() }} />);
      return within(screen.getByRole('group', { name: '2 selected' }));
    };
    // No stylesheet is loaded here, so both ways to an action are found.
    let bar = buttons(actions.slice(0, 3));
    expect(bar.getByRole('button', { name: 'Stop' })).not.toHaveClass('list-phone:hidden');
    expect(bar.getByRole('button', { name: 'Remove' })).toHaveClass('list-phone:hidden');
    expect(bar.getByRole('button', { name: 'More' }).parentElement).toHaveClass(
      'hidden',
      'list-phone:contents',
    );
    // More than three do not fit in a narrow list either.
    bar = buttons(actions);
    expect(bar.getByRole('button', { name: 'Stop' })).not.toHaveClass('list-narrow:hidden');
    expect(bar.getByRole('button', { name: 'Remove' })).toHaveClass('list-narrow:hidden');
    const more = bar.getByRole('button', { name: 'More' });
    expect(more.parentElement).toHaveClass('hidden', 'list-narrow:contents');
    fireEvent.click(more);
    expect(screen.getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
      'Remove',
      'Restore',
      'Delete',
    ]);
    expect(screen.getByRole('menuitem', { name: 'Restore' })).toBeDisabled();
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }));
    expect(actions[3].onSelect).toHaveBeenCalledExactlyOnceWith(more);
  });

  it('hold the actions while other rows are read, and keep the focus where it is', () => {
    const actions = ['Stop', 'Remove'].map((label) => ({ label, onSelect: vi.fn() }));
    const at = (held: boolean) => (
      <List selection={{ count: 2, actions, held, onClear: vi.fn() }} />
    );
    const { rerender } = render(at(false));
    const more = screen.getByRole('button', { name: 'More' });
    fireEvent.click(more);
    screen.getByRole('menuitem', { name: 'Remove' }).focus();
    rerender(at(true));
    expect(screen.queryByRole('menu')).toBeNull();
    expect(more).toHaveFocus();
    for (const name of ['Stop', 'Remove', 'More']) {
      const button = screen.getByRole('button', { name });
      expect(button).toHaveAttribute('aria-disabled', 'true');
      fireEvent.click(button);
      fireEvent.keyDown(button, { key: 'ArrowDown' });
    }
    expect(screen.queryByRole('menu')).toBeNull();
    for (const { onSelect } of actions) expect(onSelect).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Clear' })).toBeEnabled();
    rerender(at(false));
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(actions[0].onSelect).toHaveBeenCalledOnce();
  });

  it('put what can be done with them in the place of the bar', () => {
    const onClear = vi.fn();
    const actions = [{ label: 'Stop', onSelect: vi.fn() }];
    const { rerender } = render(<List selection={{ count: 0, actions, onClear }} />);
    expect(field()).toBeVisible();
    rerender(<List selection={{ count: 3, actions, onClear }} />);
    const bar = screen.getByRole('group', { name: '3 selected' });
    fireEvent.click(within(bar).getByRole('button', { name: 'Stop' }));
    expect(actions[0].onSelect).toHaveBeenCalledOnce();
    // One action needs no menu.
    expect(within(bar).queryByRole('button', { name: 'More' })).toBeNull();
    // The bar keeps its place, unseen.
    expect(document.querySelector('[data-search-field]')!.parentElement).toHaveClass('invisible');
    fireEvent.click(within(bar).getByRole('button', { name: 'Clear' }));
    expect(onClear).toHaveBeenCalledOnce();
  });
});

it('speaks the words a translated page gives it', () => {
  render(
    <ListWordsProvider value={{ ...ENGLISH_LIST_WORDS, filter: '筛选', refresh: '刷新' }}>
      <List />
    </ListWordsProvider>,
  );
  expect(screen.getByRole('button', { name: '筛选' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '刷新' })).toBeInTheDocument();
});
