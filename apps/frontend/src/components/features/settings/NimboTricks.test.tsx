// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import {
  TRICKS,
  tricksStorageKey,
  type TricksFound,
} from '@/components/features/agents/composer/nimbo/found';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import '@/lib/i18n/dictionaries/nimbo';
import { SettingsGroup } from '@/components/ui/SettingsRows';
import { NimboTricks } from './NimboTricks';

/** Every trick but the weather, which is one only for an account that can meet it. */
const ALWAYS = TRICKS.length - 1;

afterEach(() => {
  cleanup();
  localStorage.clear();
});

const keep = (found: TricksFound, account = 'reader') =>
  localStorage.setItem(tricksStorageKey(account), JSON.stringify(found));

const show = ({ account = 'reader', weather = false } = {}) =>
  render(
    <LocaleProvider>
      <SettingsGroup>
        <NimboTricks account={account} weather={weather} />
      </SettingsGroup>
    </LocaleProvider>,
  );

const list = () => screen.getByRole('list', { name: 'Tricks' });
const tiles = () => within(list()).getAllByRole('listitem');
const names = () => tiles().map((tile) => tile.textContent);

it('shows every trick as not found yet, with no name and nothing that tells which it is', () => {
  show();
  expect(screen.getByText(`0 of ${ALWAYS} found`)).toBeInTheDocument();
  expect(tiles()).toHaveLength(ALWAYS);
  expect(new Set(names())).toEqual(new Set(['Not found yet']));
  for (const tile of tiles()) {
    expect(tile.querySelector('[data-unfound]')).not.toBeNull();
    expect(tile.querySelector('[data-mood]')).toBeNull();
    expect(tile).not.toHaveAttribute('title');
  }
});

it('draws a found trick as Nimbo looks in it, under its name, in the place it has in the list', () => {
  keep({ dizzy: '2026-06-15', paste: '2026-06-16', nightcap: '2026-06-17' });
  show();
  expect(screen.getByText(`3 of ${ALWAYS} found`)).toBeInTheDocument();
  const found = names().filter((name) => name !== 'Not found yet');
  expect(found).toEqual(['Dizzy', 'Word shower', 'Nightcap']);
  expect(names().indexOf('Dizzy')).toBe(TRICKS.indexOf('dizzy'));
  const dizzy = screen.getByText('Dizzy').closest('li')!;
  expect(dizzy.querySelector('.ui-nimbo-tile')).toHaveAttribute('data-mood', 'dizzy');
  expect(dizzy.querySelector('.ui-nimbo-tile')).toHaveAttribute('aria-hidden', 'true');
  // Tiles are pictures: nothing in the list can be pressed or takes focus.
  expect(within(list()).queryAllByRole('button')).toEqual([]);
  expect(list().querySelector('[tabindex]')).toBeNull();
});

it('follows a trick that another tab finds', () => {
  keep({ poke: '2026-06-15' });
  show();
  expect(screen.getByText(`1 of ${ALWAYS} found`)).toBeInTheDocument();
  const key = tricksStorageKey('reader');
  keep({ poke: '2026-06-15', fling: '2026-06-16' });
  act(() => void window.dispatchEvent(new StorageEvent('storage', { key })));
  expect(screen.getByText(`2 of ${ALWAYS} found`)).toBeInTheDocument();
  expect(names()).toContain('Glide');
});

it("shows nothing of another account's tricks", () => {
  keep({ poke: '2026-06-15', spin: '2026-06-15' }, 'other');
  show();
  expect(screen.getByText(`0 of ${ALWAYS} found`)).toBeInTheDocument();
  expect(names()).not.toContain('A poke');
});

it('counts the weather where the account can meet it, or has', () => {
  const { unmount } = show({ weather: true });
  expect(screen.getByText(`0 of ${TRICKS.length} found`)).toBeInTheDocument();
  expect(tiles()).toHaveLength(TRICKS.length);
  unmount();
  keep({ weather: '2026-06-15' });
  show({ weather: false });
  expect(screen.getByText(`1 of ${TRICKS.length} found`)).toBeInTheDocument();
  expect(names()).toContain('Weather wear');
});

it('says all are found when the last is', () => {
  keep(Object.fromEntries(TRICKS.map((trick) => [trick, '2026-06-15'])));
  show({ weather: true });
  expect(screen.getByText(`${TRICKS.length} of ${TRICKS.length} found`)).toBeInTheDocument();
  expect(names()).not.toContain('Not found yet');
  expect(new Set(names()).size).toBe(TRICKS.length);
});

it('explains itself only behind its info button', () => {
  show();
  expect(screen.getByRole('button', { name: 'About Tricks' })).toBeInTheDocument();
  expect(screen.queryByText(/Nimbo reacts to what you do/)).not.toBeInTheDocument();
});
