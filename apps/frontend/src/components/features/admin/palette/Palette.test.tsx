// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

import { onPlatform } from '@/lib/platformTestSupport';

import { Palette, type PaletteGroup } from './Palette';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const item = (label: string) => ({ label, href: `/admin/${label.toLowerCase()}` });
const group = (name: string, ...labels: string[]): PaletteGroup => ({
  key: name.toLowerCase(),
  name,
  items: labels.map(item),
});
const waiting = (name: string): PaletteGroup => ({ key: name.toLowerCase(), name, items: null });

const onClose = vi.fn();
const follow = vi.fn(() => false);

/** The search with `groups`, whatever is typed. */
function Search({ groups, first = '' }: { groups: PaletteGroup[]; first?: string }) {
  const [query, setQuery] = useState(first);
  return (
    <Palette query={query} onQuery={setQuery} groups={groups} follow={follow} onClose={onClose} />
  );
}

const field = () => screen.getByRole('combobox', { name: 'Search' });
const names = () => screen.getAllByRole('option').map((option) => option.textContent);
const headings = () => screen.getAllByRole('group').map((one) => one.firstChild?.textContent);
/** The marked row, which the field names as its current one. */
const marked = () => {
  const [row] = screen.getAllByRole('option', { selected: true });
  expect(field()).toHaveAttribute('aria-activedescendant', row.id);
  return row.textContent;
};

/** What a click on a link would have done. */
function clicksOn(run: () => void) {
  const clicks: { href: string | null; ctrlKey: boolean; metaKey: boolean }[] = [];
  const see = (event: globalThis.MouseEvent) => {
    const { ctrlKey, metaKey } = event;
    const link = (event.target as Element).closest('a');
    clicks.push({ href: link?.getAttribute('href') ?? null, ctrlKey, metaKey });
    event.preventDefault();
  };
  document.addEventListener('click', see);
  run();
  document.removeEventListener('click', see);
  return clicks;
}

it('marks the first result, and moves the mark with the arrow keys, Home and End', () => {
  render(<Search groups={[group('Pages', 'Servers', 'Sandboxes'), group('Settings', 'Size')]} />);
  expect(field()).toHaveFocus();
  expect(names()).toEqual(['Servers', 'Sandboxes', 'Size']);
  expect(marked()).toBe('Servers');
  const press = (key: string) => {
    fireEvent.keyDown(field(), { key });
    return marked();
  };
  expect(press('ArrowDown')).toBe('Sandboxes');
  expect(press('ArrowDown')).toBe('Size');
  // It stops at the ends, as a list to search does.
  expect(press('ArrowDown')).toBe('Size');
  expect(press('Home')).toBe('Servers');
  expect(press('ArrowUp')).toBe('Servers');
  expect(press('End')).toBe('Size');
  expect(field()).toHaveFocus();
  // Shift with a key selects in the field.
  expect(fireEvent.keyDown(field(), { key: 'Home', shiftKey: true })).toBe(true);
  expect(marked()).toBe('Size');
});

it('marks the first result again for other words', () => {
  render(<Search groups={[group('Pages', 'Servers', 'Sandboxes')]} />);
  fireEvent.keyDown(field(), { key: 'End' });
  expect(marked()).toBe('Sandboxes');
  fireEvent.change(field(), { target: { value: 's' } });
  expect(marked()).toBe('Servers');
});

it.each([
  ['Linux x86_64', 'ctrlKey', 'metaKey'],
  ['MacIntel', 'metaKey', 'ctrlKey'],
])(
  'clicks the marked link on Enter, for a new tab only with the key of %s',
  (platform, own, other) => {
    onPlatform(platform);
    render(<Search groups={[group('Pages', 'Servers', 'Sandboxes')]} />);
    fireEvent.keyDown(field(), { key: 'ArrowDown' });
    const press = (keys: object) =>
      clicksOn(() => fireEvent.keyDown(field(), { key: 'Enter', ...keys }));
    const plain = { href: '/admin/sandboxes', ctrlKey: false, metaKey: false };
    expect(press({ [own]: true })).toEqual([{ ...plain, [own]: true }]);
    // The search stays, with the page under it.
    expect(onClose).not.toHaveBeenCalled();
    expect(follow).not.toHaveBeenCalled();
    expect(press({})).toEqual([plain]);
    expect(follow).toHaveBeenCalledExactlyOnceWith('/admin/sandboxes');
    expect(onClose).toHaveBeenCalledOnce();
    // As a plain Enter, which the page's question about unsaved changes hears.
    expect(press({ [other]: true })).toEqual([plain]);
    expect(follow).toHaveBeenCalledTimes(2);
  },
);

it('leaves Enter to an input method that has not finished a word', () => {
  render(<Search groups={[group('Pages', 'Servers')]} />);
  expect(
    clicksOn(() => fireEvent.keyDown(field(), { key: 'Enter', isComposing: true, keyCode: 229 })),
  ).toEqual([]);
});

it('draws a later answer under those that are there, and keeps the mark', () => {
  const [pages, settings] = [group('Pages', 'Servers'), group('Settings', 'Size')];
  const users = group('Users', 'Ada');
  const view = render(<Search groups={[pages, waiting('Settings'), waiting('Users')]} first="s" />);
  expect(headings()).toEqual(['Pages']);
  expect(screen.getAllByText('Searching…')).toHaveLength(2);
  expect(screen.getByRole('status')).toBeEmptyDOMElement();

  view.rerender(<Search groups={[pages, waiting('Settings'), users]} />);
  expect(headings()).toEqual(['Pages', 'Users']);
  fireEvent.keyDown(field(), { key: 'End' });
  expect(marked()).toBe('Ada');

  view.rerender(<Search groups={[pages, settings, users]} />);
  expect(headings()).toEqual(['Pages', 'Users', 'Settings']);
  expect(marked()).toBe('Ada');
  expect(screen.queryByText('Searching…')).not.toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('3 results');

  // All of them are there as the next words are typed, so they stand as they are meant to.
  fireEvent.change(field(), { target: { value: 'se' } });
  expect(headings()).toEqual(['Pages', 'Settings', 'Users']);
});

it('keeps the mark on its first result when a later answer puts others above it', () => {
  const view = render(<Search groups={[group('Users', 'Brad')]} first="br" />);
  expect(marked()).toBe('Brad');
  view.rerender(<Search groups={[group('Users', 'Bryn', 'Brad', 'Abra')]} />);
  expect(names()).toEqual(['Bryn', 'Brad', 'Abra']);
  expect(marked()).toBe('Brad');
  expect(clicksOn(() => fireEvent.keyDown(field(), { key: 'Enter' }))).toMatchObject([
    { href: '/admin/brad' },
  ]);
  // Without it, the first one again.
  view.rerender(<Search groups={[group('Users', 'Bryn', 'Abra')]} />);
  expect(marked()).toBe('Bryn');
});

it('says that a group without results is still read, and draws what comes under the rest', () => {
  const [pages, old] = [group('Pages', 'Servers'), { ...group('Settings'), reading: true }];
  const servers = group('Servers', 'elm');
  const view = render(<Search groups={[group('Pages'), old, group('Servers')]} first="e" />);
  expect(screen.getByText('Searching…')).toBeVisible();
  expect(screen.queryByText('Nothing matches.')).not.toBeInTheDocument();
  view.rerender(<Search groups={[pages, old, servers]} />);
  expect(headings()).toEqual(['Pages', 'Servers']);
  view.rerender(<Search groups={[pages, group('Settings', 'Size'), servers]} />);
  expect(headings()).toEqual(['Pages', 'Servers', 'Settings']);
  expect(screen.queryByText('Searching…')).not.toBeInTheDocument();
});

it('keeps the results of the last answer with what could not be read', () => {
  const failed = 'Could not refresh the servers: no connection';
  render(<Search groups={[group('Pages'), { ...group('Servers', 'elm'), failed }]} />);
  expect(names()).toEqual(['elm']);
  expect(screen.getByText(failed)).toBeVisible();
  // It is no result.
  expect(screen.getByRole('listbox')).not.toHaveTextContent('Could not');
  expect(screen.getByRole('status')).toHaveTextContent(`1 result. ${failed}`);
});

it('says why a group has no answer, and that nothing matches once all have one', () => {
  const failed = { ...waiting('Settings'), failed: 'Could not read the settings: no connection' };
  const view = render(<Search groups={[group('Pages'), failed]} />);
  const [shown] = screen.getAllByText(/Could not read the settings: no connection/);
  expect(shown).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('0 results. Could not read the settings');
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  expect(field()).toHaveAttribute('aria-expanded', 'false');

  view.rerender(<Search groups={[group('Pages'), group('Settings')]} />);
  expect(within(screen.getByRole('dialog')).getByRole('status')).toHaveTextContent(
    'Nothing matches.',
  );
});

it('names what a row is, and the former name that found it', () => {
  const found = { ...item('Memory'), kind: 'Sandboxes settings › Size', former: 'RAM' };
  render(<Search groups={[{ key: 'settings', name: 'Settings', items: [found] }]} />);
  expect(names()).toEqual(['Memory was RAMSandboxes settings › Size']);
});

const people = (state: Partial<PaletteGroup>, ...labels: string[]): PaletteGroup => ({
  ...group('Users', ...labels),
  people: true,
  ...state,
});
const asked = people({ items: null });
const enter = (keys = {}) => fireEvent.keyDown(field(), { key: 'Enter', ...keys });

it('puts people whose name begins with the words over what only has them, and marks the first', () => {
  const [settings, servers] = [group('Settings', 'Metadata'), group('Servers', 'nadar')];
  const view = render(<Search groups={[settings, servers, asked]} first="ada" />);
  expect(marked()).toBe('Metadata');
  view.rerender(<Search groups={[settings, servers, people({ named: true }, 'Ada', 'Nada')]} />);
  expect(headings()).toEqual(['Users', 'Settings', 'Servers']);
  expect(marked()).toBe('Ada');
  // They stay there while they are read again.
  view.rerender(<Search groups={[settings, servers, people({}, 'Ada')]} />);
  expect(headings()).toEqual(['Users', 'Settings', 'Servers']);
});

it('leaves people under a group that is named so itself, and under a row that the reader chose', () => {
  const ada = people({ named: true }, 'Ada');
  const adapter = { ...group('Settings', 'Adapter'), named: true };
  const servers = group('Servers', 'nadar');
  const view = render(<Search groups={[adapter, servers, asked]} first="ada" />);
  view.rerender(<Search groups={[adapter, servers, ada]} />);
  expect(headings()).toEqual(['Settings', 'Users', 'Servers']);
  expect(marked()).toBe('Adapter');

  for (const choose of [
    () => fireEvent.keyDown(field(), { key: 'ArrowUp' }),
    () => fireEvent.pointerMove(screen.getByRole('option', { name: 'nadar' })),
  ]) {
    cleanup();
    const other = render(<Search groups={[servers, asked]} first="ada" />);
    choose();
    other.rerender(<Search groups={[servers, ada]} />);
    expect(headings()).toEqual(['Servers', 'Users']);
    expect(marked()).toBe('nadar');
  }
});

it('opens the first row after an Enter once the people are there', () => {
  const settings = group('Settings', 'Metadata');
  const view = render(<Search groups={[settings, asked]} first="ada" />);
  expect(clicksOn(enter)).toEqual([]);
  const answered = <Search groups={[settings, people({ named: true }, 'Ada')]} />;
  expect(clicksOn(() => view.rerender(answered))).toMatchObject([{ href: '/admin/ada' }]);
  // Once.
  expect(clicksOn(() => view.rerender(<Search groups={[settings]} />))).toEqual([]);
  cleanup();

  // Where nobody is found it is the first of the rest, in a new tab if that was asked for.
  const other = render(<Search groups={[settings, asked]} first="ada" />);
  onPlatform('Linux x86_64');
  expect(clicksOn(() => enter({ ctrlKey: true }))).toEqual([]);
  expect(clicksOn(() => other.rerender(<Search groups={[settings, people({})]} />))).toMatchObject([
    { href: '/admin/metadata', ctrlKey: true },
  ]);
});

it('opens the first row of the answer after an Enter, and not the one that is shown before it', () => {
  const before = people({ reading: true }, 'Xqqzed', 'Yqqz');
  const view = render(<Search groups={[before]} first="qqz" />);
  expect(clicksOn(enter)).toEqual([]);
  const answered = <Search groups={[people({ named: true }, 'Qqz', 'Xqqzed')]} />;
  expect(clicksOn(() => view.rerender(answered))).toMatchObject([{ href: '/admin/qqz' }]);
  cleanup();

  // One whose name begins with the words too: another may come first.
  const named = render(<Search groups={[{ ...before, named: true }]} first="xq" />);
  expect(clicksOn(enter)).toEqual([]);
  // The one that the reader marks then is not the one that the Enter was for.
  fireEvent.keyDown(field(), { key: 'ArrowDown' });
  expect(clicksOn(() => named.rerender(answered))).toEqual([]);
});

it('says once that it searches, under the group or beside the field while an Enter waits', () => {
  const seen = () =>
    screen.queryAllByText('Searching…').filter((one) => one.getAttribute('role') !== 'status');
  render(<Search groups={[{ ...people({}), items: null }]} first="ada" />);
  expect(seen()).toHaveLength(1);
  expect(screen.getByText('Users')).toBeInTheDocument();
  enter();
  expect(seen()).toHaveLength(1);
  expect(screen.queryByText('Users')).not.toBeInTheDocument();
  expect(screen.queryByText('Nothing matches.')).not.toBeInTheDocument();
});

it('says that it searches for as long as an Enter waits', () => {
  const before = people({ reading: true }, 'Xqqzed');
  render(<Search groups={[before]} first="qqz" />);
  expect(screen.queryByText('Searching…')).not.toBeInTheDocument();
  enter();
  expect(screen.getAllByText('Searching…')).toHaveLength(2);
  expect(screen.getByRole('status')).toHaveTextContent('Searching…');
  fireEvent.change(field(), { target: { value: 'qq' } });
  expect(screen.queryByText('Searching…')).not.toBeInTheDocument();
});

it.each([
  ['other words', () => fireEvent.change(field(), { target: { value: 'adam' } }), {}],
  ['another row', () => fireEvent.keyDown(field(), { key: 'ArrowDown' }), {}],
  ['a failed search', () => {}, { items: null, failed: 'Could not search the users: no answer' }],
])('does not open a row for an Enter before %s', (_, change, answer) => {
  const settings = group('Settings', 'Metadata', 'Shadar');
  const view = render(<Search groups={[settings, asked]} first="ada" />);
  enter();
  const found = people({ named: true, ...answer }, 'Ada');
  expect(
    clicksOn(() => {
      change();
      view.rerender(
        <Search groups={[settings, 'failed' in answer ? { ...found, ...answer } : found]} />,
      );
    }),
  ).toEqual([]);
});

it('opens a row at once that no answer to come can take the place of', () => {
  const pages = { ...group('Pages', 'Servers', 'Observers'), named: true };
  const [settings, servers] = [group('Settings', 'Metadata', 'Shadar'), group('Servers', 'elm')];
  render(<Search groups={[pages, asked]} first="serv" />);
  expect(clicksOn(enter)).toMatchObject([{ href: '/admin/servers' }]);
  cleanup();
  // The one that the reader chose.
  render(<Search groups={[settings, asked]} first="ada" />);
  fireEvent.keyDown(field(), { key: 'ArrowDown' });
  expect(clicksOn(enter)).toMatchObject([{ href: '/admin/shadar' }]);
  cleanup();
  // A list that has answered and is read again keeps nobody.
  render(<Search groups={[settings, { ...servers, reading: true }]} first="ada" />);
  expect(clicksOn(enter)).toMatchObject([{ href: '/admin/metadata' }]);
});

it('has the way to the rest as the last row of a group, which is no result', () => {
  const more = { label: 'More in Users', href: '/admin/users?q=ada' };
  render(<Search groups={[people({ more }, 'Ada'), group('Servers', 'elm')]} first="ada" />);
  expect(names()).toEqual(['Ada', 'More in Users', 'elm']);
  fireEvent.keyDown(field(), { key: 'ArrowDown' });
  expect(marked()).toBe('More in Users');
  expect(clicksOn(enter)).toMatchObject([{ href: '/admin/users?q=ada' }]);
  expect(screen.getByRole('status')).toHaveTextContent(/^2 results\. More in Users$/);
});

it('ends each reason with one full stop for a screen reader', () => {
  const failed = (name: string) => ({
    ...waiting(name),
    failed: `Could not read the ${name.toLowerCase()}: The service is not ready.`,
  });
  render(<Search groups={[failed('Settings'), failed('Servers')]} first="e" />);
  expect(screen.getByRole('status')).toHaveTextContent(
    '0 results. Could not read the settings: The service is not ready. Could not read the servers',
  );
});

it('takes no more than the server searches for', () => {
  render(<Search groups={[]} />);
  expect(field()).toHaveAttribute('maxlength', '320');
});

it('cuts off what a row is, and never its state', () => {
  const found = { ...item('Kaya'), kind: 'kaya@example.test', state: 'Suspended' };
  render(<Search groups={[{ ...group('Users'), items: [found] }]} />);
  expect(names()).toEqual(['Kayakaya@example.test · Suspended']);
  expect(screen.getByText('kaya@example.test')).toHaveClass('truncate');
  expect(screen.getByText(/Suspended/)).not.toHaveClass('truncate');
  expect(screen.getByText(/Suspended/)).toHaveClass('shrink-0');
});
