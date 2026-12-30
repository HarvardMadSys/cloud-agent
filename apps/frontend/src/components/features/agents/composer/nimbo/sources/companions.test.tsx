// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  announceCompanionChosen,
  announceShelf,
} from '@/components/features/profile/companionEvents';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import NimboMind from '../NimboMind';
import { forgetNimboLines } from '../reactions';
import { talksStorageKey } from '../useNimboTalks';
import { forgetOfflineLine, OFFLINE_SAID_AFTER_MS } from './offline';

const onLook = vi.fn();
const taskBox = createRef<HTMLTextAreaElement>();

/** Nimbo's mind, with a button for its seat, for a newcomer (`hushed`). */
function show() {
  return render(
    <LocaleProvider>
      <button type="button" className="ui-nimbo" data-testid="nimbo" />
      <NimboMind account="reader" {...{ taskBox, onLook }} quiet={false} hushed played={0} />
    </LocaleProvider>,
  );
}
const line = () => document.querySelector('.ui-nimbo-line');
const feels = (mood?: string) =>
  expect(onLook).toHaveBeenLastCalledWith(expect.objectContaining({ feels: mood }));
/** The server has the pick; Nimbo answers once it is on its seat. */
const choose = () =>
  act(async () => {
    announceCompanionChosen('eevee');
    await vi.advanceTimersByTimeAsync(1);
  });

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date(2026, 5, 15, 12));
  forgetNimboLines();
  forgetOfflineLine();
  onLook.mockClear();
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
});

it('is curious for as long as the companions are open, and says nothing', () => {
  show();
  feels(undefined);
  const panel = document.body.appendChild(document.createElement('div'));
  let close = () => {};
  act(() => {
    close = announceShelf(panel);
  });
  feels('amazed');
  act(() => vi.advanceTimersByTime(60_000));
  feels('amazed');
  expect(line()).toBeNull();
  act(() => close());
  feels(undefined);
  panel.remove();
});

it('names the companion a newcomer chose', async () => {
  show();
  await choose();
  feels('happy');
  expect(line()).toHaveTextContent('Eevee');
});

it('is glad without a word while "Nimbo talks" is off', async () => {
  localStorage.setItem(talksStorageKey('reader'), '0');
  show();
  await choose();
  feels('happy');
  expect(line()).toBeNull();
});

it('names each pick at once, with no silence after what it said before', async () => {
  show();
  await choose();
  const before = line();
  expect(before).toHaveTextContent('Eevee');
  act(() => (before as HTMLElement).click());
  expect(line()).toBeNull();
  await choose();
  expect(line()).toHaveTextContent('Eevee');
});

it('says again, once it is back, what the reader needs and it broke off to look', async () => {
  const view = show();
  const nimbo = view.getByTestId('nimbo');
  act(() => void window.dispatchEvent(new Event('offline')));
  act(() => vi.advanceTimersByTime(OFFLINE_SAID_AFTER_MS + 100));
  const lost = line()?.textContent;
  expect(lost).toBeTruthy();
  await act(async () => nimbo.setAttribute('data-away', ''));
  expect(line()).toBeNull();
  await act(async () => nimbo.removeAttribute('data-away'));
  expect(line()).toHaveTextContent(lost!);
});
