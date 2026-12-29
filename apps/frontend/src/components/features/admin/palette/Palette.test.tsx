// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

import { Palette, type PaletteGroup } from './Palette';

afterEach(cleanup);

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

it('clicks the marked link on Enter, and one for a new tab leaves the search open', () => {
  render(<Search groups={[group('Pages', 'Servers', 'Sandboxes')]} />);
  fireEvent.keyDown(field(), { key: 'ArrowDown' });
  const press = (keys: object) =>
    clicksOn(() => fireEvent.keyDown(field(), { key: 'Enter', ...keys }));
  expect(press({ ctrlKey: true })).toEqual([
    { href: '/admin/sandboxes', ctrlKey: true, metaKey: false },
  ]);
  expect(press({ metaKey: true })).toEqual([
    { href: '/admin/sandboxes', ctrlKey: false, metaKey: true },
  ]);
  expect(onClose).not.toHaveBeenCalled();
  expect(follow).not.toHaveBeenCalled();
  expect(press({})).toEqual([{ href: '/admin/sandboxes', ctrlKey: false, metaKey: false }]);
  expect(follow).toHaveBeenCalledExactlyOnceWith('/admin/sandboxes');
  expect(onClose).toHaveBeenCalledOnce();
});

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
