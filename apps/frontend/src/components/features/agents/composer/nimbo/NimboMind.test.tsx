// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import NimboMind from './NimboMind';
import { BAND, forgetNimboLines, type NimboReaction } from './reactions';
import { tricksStorageKey } from './found';
import { AWAY_MS } from './sources/backAfterAway';
import { talksStorageKey } from './useNimboTalks';

const given = vi.hoisted(() => ({ sources: undefined as unknown[] | undefined }));
vi.mock('./sources', async (original) => {
  const real = await original<typeof import('./sources')>();
  return {
    ...real,
    useNimboSources: (room: Parameters<typeof real.useNimboSources>[0]) => {
      const sources = real.useNimboSources(room);
      return given.sources ?? sources;
    },
  };
});

const HELLO: NimboReaction = {
  id: 'hello',
  mood: 'amazed',
  says: 'nimbo.sky.partly_cloudy',
  priority: BAND.GREETING,
};
const FAILURE: NimboReaction = {
  id: 'failure',
  mood: 'sad',
  says: 'nimbo.weather.turnOff',
  informs: true,
  priority: BAND.SERVICE,
};

const onLook = vi.fn();
const taskBox = createRef<HTMLTextAreaElement>();

function page({ played = 0, quiet = false, hushed = false } = {}) {
  return (
    <LocaleProvider>
      <NimboMind account="reader" {...{ taskBox, quiet, hushed, played, onLook }} />
    </LocaleProvider>
  );
}

const line = () => document.querySelector('.ui-nimbo-line');
const announced = () => document.querySelector('[aria-live="polite"]');
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));

beforeEach(() => {
  vi.useFakeTimers();
  // A day and an hour that are nothing special to it (`sources/lateNight.ts`, `newYear.ts`).
  vi.setSystemTime(new Date(2026, 5, 15, 12));
  forgetNimboLines();
  onLook.mockClear();
  given.sources = undefined;
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('says a line beside it that screen readers pass over and that takes no focus', () => {
  given.sources = [HELLO];
  render(page());
  expect(line()).toHaveTextContent('Partly cloudy');
  expect(line()).toHaveAttribute('aria-hidden', 'true');
  expect(line()).not.toHaveAttribute('data-long');
  expect(announced()).toBeEmptyDOMElement();
  expect(document.body).toHaveFocus();
  expect(onLook).toHaveBeenLastCalledWith(
    expect.objectContaining({ feels: 'amazed', wakeful: false }),
  );
});

it('has a line that informs read out, and keeps Nimbo awake for it', () => {
  given.sources = [FAILURE];
  render(page());
  expect(line()).toHaveAttribute('data-long');
  expect(announced()).toHaveTextContent('You can turn this off in My settings.');
  expect(onLook).toHaveBeenLastCalledWith(expect.objectContaining({ feels: 'sad', wakeful: true }));
  pass(9_100);
  expect(announced()).toBeEmptyDOMElement();
});

it('keeps the caret where it is when the line is pressed', () => {
  given.sources = [HELLO];
  render(page());
  expect(fireEvent.mouseDown(line()!)).toBe(false);
  cleanup();
  forgetNimboLines();
  given.sources = [{ ...HELLO, onPress: () => undefined }];
  render(page());
  expect(fireEvent.mouseDown(line()!)).toBe(false);
});

it.each([
  ['a press on the line', () => fireEvent.click(line()!)],
  ['Escape', () => fireEvent.keyDown(window, { key: 'Escape' })],
])('sends the line away at %s', (_name, press) => {
  given.sources = [HELLO];
  render(page());
  press();
  expect(line()).not.toBeInTheDocument();
});

it('leaves Escape to whatever else listens for it', () => {
  given.sources = [HELLO];
  render(page());
  const heard = vi.fn((event: KeyboardEvent) => event.defaultPrevented);
  document.addEventListener('keydown', heard);
  fireEvent.keyDown(document.body, { key: 'Escape' });
  document.removeEventListener('keydown', heard);
  expect(heard).toHaveReturnedWith(false);
  expect(line()).not.toBeInTheDocument();
});

it('sends the line away when the reader plays with Nimbo, and says nothing while quiet', () => {
  given.sources = [HELLO, FAILURE];
  const { rerender } = render(page());
  expect(line()).toBeInTheDocument();
  rerender(page({ played: 1 }));
  expect(line()).not.toBeInTheDocument();
  rerender(page({ played: 1, quiet: true }));
  pass(60_000);
  expect(line()).not.toBeInTheDocument();
  rerender(page({ played: 1 }));
  expect(line()).toHaveTextContent('Partly cloudy');
});

it('is a button named by its words where a press does something', () => {
  const onPress = vi.fn();
  given.sources = [{ ...HELLO, onPress }];
  render(page());
  const button = screen.getByRole('button', { name: 'Partly cloudy' });
  expect(button).not.toHaveAttribute('aria-hidden');
  fireEvent.click(button);
  expect(onPress).toHaveBeenCalledOnce();
  expect(line()).not.toBeInTheDocument();
});

it('waits under a mouse, and not under a finger that never leaves', () => {
  given.sources = [HELLO];
  render(page());
  fireEvent.pointerEnter(line()!, { pointerType: 'touch' });
  pass(9_100);
  expect(line()).not.toBeInTheDocument();
});

it('keeps a number with the word after it, and marks the title of a task', () => {
  given.sources = [{ ...HELLO, says: 'nimbo.task.done', values: { title: 'Fix login 2 times' } }];
  render(page());
  expect(line()).toHaveTextContent('Yay, all done! ‘Fix login 2 times’ is ready for you.');
  // The reader's title is left as it is.
  expect(line()!.querySelector('.ui-nimbo-title')!.textContent).toBe('Fix login 2 times');
  cleanup();
  forgetNimboLines();
  given.sources = [{ ...HELLO, says: 'nimbo.task.manyDone', values: { n: '1,000' } }];
  render(page());
  expect(line()!.textContent).toContain('1,000\u00a0tasks');
});

it('waits while the keyboard is on a line that can be pressed, and hands the focus to Nimbo', () => {
  given.sources = [{ ...HELLO, onPress: vi.fn() }];
  const nimbo = document.createElement('button');
  nimbo.className = 'ui-nimbo';
  document.body.append(nimbo);
  try {
    render(page());
    const button = screen.getByRole('button', { name: 'Partly cloudy' });
    act(() => button.focus());
    // A mouse that passes over it does not end the wait.
    fireEvent.pointerEnter(button, { pointerType: 'mouse' });
    fireEvent.pointerLeave(button, { pointerType: 'mouse' });
    pass(60_000);
    expect(button).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(line()).not.toBeInTheDocument();
    expect(nimbo).toHaveFocus();
  } finally {
    nimbo.remove();
  }
});

it('says nothing while it is in the hand or in flight, and says it when it is back', async () => {
  given.sources = [HELLO];
  // What watches Nimbo is told after the change, not in it.
  const seen = () => act(() => vi.advanceTimersByTimeAsync(1));
  const nimbo = document.createElement('button');
  nimbo.className = 'ui-nimbo';
  nimbo.dataset.mood = 'held';
  document.body.append(nimbo);
  try {
    render(page());
    expect(line()).not.toBeInTheDocument();
    expect(onLook).toHaveBeenLastCalledWith(expect.objectContaining({ feels: 'amazed' }));
    nimbo.dataset.mood = 'calm';
    nimbo.dataset.flying = '';
    await seen();
    expect(line()).not.toBeInTheDocument();
    delete nimbo.dataset.flying;
    await seen();
    expect(line()).toHaveTextContent('Partly cloudy');
  } finally {
    nimbo.remove();
  }
});

it('says only what informs for an account that turned talking off', () => {
  localStorage.setItem(talksStorageKey('reader'), '0');
  given.sources = [HELLO];
  const { rerender } = render(page());
  expect(line()).not.toBeInTheDocument();
  expect(onLook).toHaveBeenLastCalledWith(expect.objectContaining({ feels: 'amazed' }));
  given.sources = [HELLO, FAILURE];
  rerender(page());
  expect(line()).toHaveTextContent('You can turn this off in My settings.');
});

it('is glad, without a word, of a reader who comes back to a tab left for five minutes', () => {
  const hidden = vi.spyOn(document, 'hidden', 'get');
  const turn = (away: boolean) => {
    hidden.mockReturnValue(away);
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
  };
  hidden.mockReturnValue(false);
  render(page());
  turn(true);
  pass(AWAY_MS - 1_000);
  turn(false);
  expect(onLook).not.toHaveBeenCalledWith(expect.objectContaining({ feels: 'happy' }));
  turn(true);
  pass(AWAY_MS);
  turn(false);
  expect(onLook).toHaveBeenLastCalledWith(expect.objectContaining({ feels: 'happy' }));
  expect(line()).not.toBeInTheDocument();
  pass(1_900);
  expect(onLook).toHaveBeenLastCalledWith(expect.objectContaining({ feels: undefined }));
});

it('notes the tricks among what it shows and says, and nothing of trouble', () => {
  const PASTED: NimboReaction = { ...HELLO, id: 'prompt.paste', priority: BAND.PROMPT };
  given.sources = [PASTED, FAILURE];
  render(page());
  // The failure is what shows, and what it says first.
  expect(localStorage.getItem(tricksStorageKey('reader'))).toBeNull();
  given.sources = [PASTED];
  render(page());
  expect(JSON.parse(localStorage.getItem(tricksStorageKey('reader'))!)).toEqual({
    paste: '2026-06-15',
  });
});

it('says only what informs while it is hushed, and the rest once it is not', () => {
  given.sources = [HELLO];
  const view = render(page({ hushed: true }));
  expect(line()).not.toBeInTheDocument();
  view.rerender(page());
  expect(line()).toHaveTextContent('Partly cloudy');
  cleanup();
  forgetNimboLines();
  given.sources = [FAILURE];
  render(page({ hushed: true }));
  expect(announced()).toHaveTextContent('You can turn this off in My settings.');
});
