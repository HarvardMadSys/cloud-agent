// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { AppRouterContext } from 'next/dist/shared/lib/app-router-context.shared-runtime';
import { createRef, type ContextType } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { forgetOwnTasks, noteKeptTasks } from '../ownTasks';
import NimboMind from '../NimboMind';
import { forgetNimboLines } from '../reactions';
import { talksStorageKey } from '../useNimboTalks';
import { forgetOfflineLine, OFFLINE_AFTER_MS, OFFLINE_SAID_AFTER_MS } from './offline';
import { ENDED_TOGETHER_MS } from './ownTasks';
import { forgetFullLine } from './serviceLoad';

// The lines of the service's state as a reader of the page gets them: in the bubble, and once
// each in the live region.

const service = vi.hoisted(() => ({ level: 'normal' }));
vi.mock('../useServiceLoad', () => ({
  SERVICE_LOAD_KEY: ['service-load'],
  useServiceLoad: () => service.level,
}));
const router = { push: vi.fn() };

const onLook = vi.fn();
const taskBox = createRef<HTMLTextAreaElement>();
/** Everything the live region was given to read, in order. */
let read: string[] = [];
let watch: MutationObserver | undefined;

function page(starting = false) {
  return (
    <LocaleProvider>
      <AppRouterContext.Provider value={router as unknown as ContextType<typeof AppRouterContext>}>
        <NimboMind
          account="reader"
          taskBox={taskBox}
          starting={starting}
          quiet={false}
          played={0}
          onLook={onLook}
        />
      </AppRouterContext.Provider>
    </LocaleProvider>
  );
}

function open() {
  const view = render(page());
  const region = document.querySelector('[aria-live="polite"]')!;
  const note = () => {
    const text = region.textContent ?? '';
    if (text && text !== read[read.length - 1]) read.push(text);
  };
  watch = new MutationObserver(note);
  watch.observe(region, { childList: true, characterData: true, subtree: true });
  note();
  return view;
}

/** How it was last told to look: its mood, whether that keeps it awake, and what it has by it. */
function look() {
  const { feels, wakeful, art } = onLook.mock.lastCall?.[0] ?? {};
  return { feels, wakeful, behind: Boolean(art?.behind), front: Boolean(art?.front) };
}
const plain = { behind: false, front: false };

const line = () => document.querySelector('.ui-nimbo-line');
const pass = async (ms: number) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
};
const kept = (key: string, state: string, title: string) => ({
  job: {
    id: `job-${key}`,
    thread_id: key,
    title,
    state,
    conversation_state: state === 'running' ? state : 'idle',
  },
});
beforeEach(() => {
  vi.useFakeTimers();
  // A plain day and hour, at which nothing else has a word to say.
  vi.setSystemTime(new Date(2026, 5, 15, 12));
  forgetNimboLines();
  forgetFullLine();
  forgetOfflineLine();
  forgetOwnTasks();
  service.level = 'normal';
  read = [];
  onLook.mockClear();
  router.push.mockClear();
});
afterEach(() => {
  watch?.disconnect();
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('says once that it is busy, has that read out once, and stays busy and awake after the line', async () => {
  service.level = 'busy';
  const view = open();
  await pass(0);
  const words = 'Puffing as fast as I can—your task might start a bit slower.';
  expect(line()).toHaveTextContent(words);
  expect(look()).toEqual({ feels: 'busy', wakeful: true, ...plain });
  await pass(10_000);
  expect(line()).toBeNull();
  view.rerender(page());
  await pass(60_000);
  expect(line()).toBeNull();
  expect(read).toEqual([words]);
  expect(look()).toEqual({ feels: 'busy', wakeful: true, ...plain });
});

it('says that it is full with "Nimbo talks" off too, behind its papers', async () => {
  localStorage.setItem(talksStorageKey('reader'), '0');
  service.level = 'full';
  open();
  await pass(0);
  expect(read).toEqual(['My sky’s all full right now! I’ll grab yours the second a spot opens.']);
  expect(look()).toEqual({ feels: 'busy', wakeful: true, ...plain, behind: true });
});

it('reads out the lost connection and its return, once each', async () => {
  open();
  act(() => void window.dispatchEvent(new Event('offline')));
  await pass(OFFLINE_AFTER_MS);
  expect(look()).toEqual({ feels: 'sad', wakeful: true, ...plain });
  expect(line()).toBeNull();
  await pass(OFFLINE_SAID_AFTER_MS - OFFLINE_AFTER_MS);
  expect(line()).toHaveTextContent(
    'Uh-oh, I can’t see you through the fog! Check your connection?',
  );
  expect(look()).toEqual({ feels: 'sad', wakeful: true, ...plain });
  act(() => void window.dispatchEvent(new Event('online')));
  await pass(0);
  expect(look()).toEqual({ feels: 'happy', wakeful: true, ...plain });
  // One line at a time: the news that it is back follows the line before it.
  await pass(8_000);
  expect(line()).toHaveTextContent('There you are! The fog’s cleared and I can see you again.');
  await pass(20_000);
  expect(line()).toBeNull();
  expect(read).toEqual([
    'Uh-oh, I can’t see you through the fog! Check your connection?',
    'There you are! The fog’s cleared and I can see you again.',
  ]);
});

it('tells of a finished task in a button that opens it', async () => {
  act(() => noteKeptTasks('reader', [kept('a', 'running', 'Fix the login page')]));
  // Read again, and still running: the first copy alone could be an old one.
  act(() => noteKeptTasks('reader', [kept('a', 'running', 'Fix the login page')]));
  open();
  await pass(0);
  expect(look()).toEqual({ feels: undefined, wakeful: false, ...plain, front: true });
  act(() => noteKeptTasks('reader', [kept('a', 'succeeded', 'Fix the login page')]));
  await pass(ENDED_TOGETHER_MS);
  const told = screen.getByRole('button', {
    name: 'Yay, all done! ‘Fix the login page’ is ready for you.',
  });
  expect(look()).toEqual({ feels: 'happy', wakeful: true, ...plain });
  fireEvent.click(told);
  expect(router.push).toHaveBeenCalledWith('/job-a');
  expect(line()).toBeNull();
  expect(read).toEqual(['Yay, all done! ‘Fix the login page’ is ready for you.']);
});

it('is sad, and silent, about a start that failed', async () => {
  const view = open();
  await pass(0);
  view.rerender(page(true));
  await pass(0);
  view.rerender(page(false));
  await pass(0);
  expect(look()).toEqual({ feels: 'sad', wakeful: true, ...plain });
  expect(line()).toBeNull();
  await pass(4_000);
  expect(look()).toEqual({ feels: undefined, wakeful: false, ...plain });
  expect(read).toEqual([]);
});
