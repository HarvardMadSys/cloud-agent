// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { PaletteButton } from '@/components/features/admin/palette/PaletteButton';
import { keyboardShortcutsStorageKey } from '@/lib/keyboardShortcutPreferences';
import { DEFAULT_KEYBOARD_SHORTCUTS, type ShortcutBinding } from '@/lib/keyboardShortcuts';
import { onPlatform } from '@/lib/platformTestSupport';

const auth = vi.hoisted(() => ({ userId: '' }));
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => auth.userId,
}));
// What it finds is tested in `ConsoleSearch.test.tsx`.
vi.mock('./ConsoleSearch', async () => {
  const { PaletteFrame } = await import('@/components/features/admin/palette/PaletteFrame');
  return { ConsoleSearch: PaletteFrame };
});

import { AdminSearch } from './AdminSearch';

let accounts = 0;
beforeEach(() => {
  accounts += 1;
  auth.userId = `administrator-${accounts}`;
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const setSearch = (search: ShortcutBinding | null) =>
  localStorage.setItem(
    keyboardShortcutsStorageKey(auth.userId),
    JSON.stringify({ ...DEFAULT_KEYBOARD_SHORTCUTS, search }),
  );

const draw = () =>
  render(
    <>
      <PaletteButton />
      <AdminSearch />
      <textarea aria-label="Note" />
    </>,
  );
const button = () => screen.getByRole('button', { name: 'Search' });
const search = () => screen.queryByRole('dialog', { name: 'Search' });
const press = (keys: object) => act(async () => void fireEvent.keyDown(document.body, keys));

it('opens with Ctrl K, and gives focus back when it closes', async () => {
  draw();
  screen.getByLabelText('Note').focus();
  expect(button()).toHaveTextContent('Ctrl K');
  expect(button()).toHaveAttribute('aria-keyshortcuts', 'Control+K');
  await press({ key: 'k', ctrlKey: true });
  expect(search()).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Search' })).toHaveFocus();
  fireEvent.change(screen.getByRole('textbox', { name: 'Search' }), {
    target: { value: 'servers' },
  });
  await press({ key: 'Escape' });
  expect(search()).not.toBeInTheDocument();
  expect(screen.getByLabelText('Note')).toHaveFocus();
  // The next search begins with an empty field.
  await press({ key: 'k', ctrlKey: true });
  expect(screen.getByRole('textbox', { name: 'Search' })).toHaveValue('');
});

it('opens with the keys that the account has set for Search', async () => {
  setSearch({ key: 'g', shift: true });
  draw();
  expect(button()).toHaveTextContent('Ctrl Shift G');
  await press({ key: 'k', ctrlKey: true });
  expect(search()).not.toBeInTheDocument();
  await press({ key: 'G', ctrlKey: true, shiftKey: true });
  expect(search()).toBeVisible();
});

it('shows no key where the account has none, and the button opens it', async () => {
  setSearch(null);
  draw();
  expect(button().querySelector('kbd')).toBeNull();
  expect(button()).not.toHaveAttribute('aria-keyshortcuts');
  await press({ key: 'k', ctrlKey: true });
  expect(search()).not.toBeInTheDocument();
  await act(async () => void fireEvent.click(button()));
  expect(search()).toBeVisible();
});

it('shows the key of a Mac there', () => {
  onPlatform('MacIntel');
  draw();
  expect(button()).toHaveTextContent('⌘K');
});

it('does not open over another dialog', async () => {
  draw();
  const dialog = document.body.appendChild(document.createElement('div'));
  dialog.setAttribute('aria-modal', 'true');
  await press({ key: 'k', ctrlKey: true });
  expect(search()).not.toBeInTheDocument();
  dialog.remove();
});

it('is closed when the console is left', async () => {
  const view = draw();
  await press({ key: 'k', ctrlKey: true });
  expect(search()).toBeVisible();
  view.unmount();
  draw();
  expect(search()).not.toBeInTheDocument();
});
