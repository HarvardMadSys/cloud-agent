// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { act, cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import NimboMind from '../NimboMind';
import { forgetNimboLines, SILENCE_MS } from '../reactions';
import { forgetPromptReactions, SIGNS_AFTER_MS, WORDS_AFTER_MS } from './promptText';

const onLook = vi.fn();
const taskBox = createRef<HTMLTextAreaElement>();

function page({ draft = '', run = true } = {}) {
  return (
    <LocaleProvider>
      <div>
        <textarea ref={taskBox} defaultValue={draft} />
        <button type="button" className="ui-button ui-button-primary" disabled={run}>
          Run
        </button>
      </div>
      <NimboMind account="reader" taskBox={taskBox} quiet={false} played={0} onLook={onLook} />
    </LocaleProvider>
  );
}

const line = () => document.querySelector('.ui-nimbo-line');
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));
const feels = () => onLook.mock.lastCall?.[0].feels;
/** The reader changes the text to `value`, by keys or by a paste. */
function write(value: string, inputType = 'insertText') {
  const box = taskBox.current!;
  fireEvent(box, new InputEvent('beforeinput', { bubbles: true, inputType }));
  box.value = value;
  fireEvent(box, new InputEvent('input', { bubbles: true, inputType }));
}
const paste = (value: string) => write(value, 'insertFromPaste');
/** Its mood has passed and it may speak again. */
const later = () => pass(SILENCE_MS + 10_000);
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  vi.useFakeTimers();
  // A plain day and hour, at which nothing else has a word to say.
  vi.setSystemTime(new Date(2026, 5, 15, 12));
  vi.spyOn(Math, 'random').mockReturnValue(0);
  forgetNimboLines();
  forgetPromptReactions();
  onLook.mockClear();
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('is amazed once as the text grows past 1,200 letters, and again past 6,000', () => {
  render(page());
  write('a'.repeat(1_199));
  expect(feels()).toBeUndefined();
  write('a'.repeat(1_200));
  expect(feels()).toBe('amazed');
  expect(line()).toHaveTextContent('Ooh, a long one! Let me fluff up and read.');
  expect(line()).toHaveAttribute('aria-hidden', 'true');
  pass(2_500);
  expect(feels()).toBeUndefined();
  later();
  write('a'.repeat(1_100));
  write('a'.repeat(1_300));
  expect(feels()).toBeUndefined();
  write('a'.repeat(5_999));
  write('a'.repeat(6_000));
  expect(feels()).toBe('amazed');
  expect(line()).toHaveTextContent('Oh wow, a really big one! Might need a snack halfway.');
  later();
  write('a'.repeat(5_000));
  write('a'.repeat(6_001));
  expect(feels()).toBeUndefined();
});

it('says another of its lines at another visit', () => {
  vi.mocked(Math.random).mockReturnValue(0.99);
  render(page());
  write('a'.repeat(1_200));
  expect(line()).toHaveTextContent('Ooh, plenty to read! Tucking in my scarf first.');
});

it('is not amazed at a long draft that was there, nor at keys typed after it', () => {
  render(page({ draft: 'a'.repeat(3_000) }));
  pass(5_000);
  write('a'.repeat(3_001));
  pass(5_000);
  expect(onLook).not.toHaveBeenCalledWith(expect.objectContaining({ feels: 'amazed' }));
  expect(line()).not.toBeInTheDocument();
});

it('is not amazed at a text that something else put in the box', () => {
  render(page());
  write('short');
  taskBox.current!.value = 'a'.repeat(2_000);
  write('a'.repeat(2_001));
  expect(feels()).toBeUndefined();
});

it('answers a big paste as a paste, and not as a long text too', () => {
  render(page());
  paste('a'.repeat(799));
  expect(feels()).toBeUndefined();
  paste('a'.repeat(2_799));
  expect(feels()).toBe('amazed');
  expect(line()).toHaveTextContent('Whoa, it’s raining words! Catching every one.');
  later();
  // The first threshold is behind it now.
  write('a'.repeat(2_800));
  expect(feels()).toBeUndefined();
  expect(line()).not.toBeInTheDocument();
  // A second big paste is nothing new, and no long text either.
  write('a');
  paste('a'.repeat(3_000));
  expect(feels()).toBeUndefined();
});

it('takes a small paste across the threshold for a long text', () => {
  render(page());
  write('a'.repeat(1_000));
  paste('a'.repeat(1_500));
  expect(line()).toHaveTextContent('Ooh, a long one! Let me fluff up and read.');
});

it('is puzzled, without a word, by a text of only signs once the reader pauses', () => {
  render(page());
  write('?');
  write('??');
  write('???');
  pass(SIGNS_AFTER_MS - 100);
  expect(feels()).toBeUndefined();
  pass(200);
  expect(feels()).toBe('confused');
  expect(line()).not.toBeInTheDocument();
  pass(2_500);
  expect(feels()).toBeUndefined();
  // More of the same is no new puzzle.
  write('????');
  pass(SIGNS_AFTER_MS + 100);
  expect(feels()).toBeUndefined();
  write('???? what is this');
  pass(SIGNS_AFTER_MS + 100);
  write('...');
  pass(SIGNS_AFTER_MS + 100);
  expect(feels()).toBe('confused');
});

it.each(['ok', 'fix', '修一下', '??', 'asdfgh', '```'])(
  'is never puzzled by the short text %j',
  (text) => {
    render(page());
    write(text);
    pass(10_000);
    expect(onLook).not.toHaveBeenCalledWith(expect.objectContaining({ feels: 'confused' }));
  },
);

it('asks what to make at Enter, or a press on Run, with nothing in the box', () => {
  render(page());
  const box = taskBox.current!;
  fireEvent.keyDown(box, { key: 'Enter', shiftKey: true });
  fireEvent.keyDown(box, { key: 'Enter', isComposing: true });
  expect(feels()).toBeUndefined();
  fireEvent.keyDown(box, { key: 'Enter' });
  expect(feels()).toBe('confused');
  expect(line()).toHaveTextContent('Hmm? Nothing in there yet! Tell me what we’re making.');
  pass(2_500);
  expect(feels()).toBeUndefined();
  write('   ');
  fireEvent.pointerDown(document.querySelector('button')!);
  expect(feels()).toBe('confused');
});

it('is not puzzled at Enter or Run when there is a task, or when Run is ready', () => {
  const { rerender } = render(page());
  write('fix the login page');
  fireEvent.keyDown(taskBox.current!, { key: 'Enter' });
  fireEvent.pointerDown(document.querySelector('button')!);
  write('');
  rerender(page({ run: false }));
  fireEvent.pointerDown(document.querySelector('button')!);
  expect(onLook).not.toHaveBeenCalledWith(expect.objectContaining({ feels: 'confused' }));
});

it('is glad to read its name, once', () => {
  render(page());
  write('ask nimbostratus');
  pass(WORDS_AFTER_MS + 100);
  expect(feels()).toBeUndefined();
  write('hey Nimbo');
  pass(WORDS_AFTER_MS - 100);
  expect(feels()).toBeUndefined();
  pass(200);
  expect(feels()).toBe('happy');
  expect(line()).toHaveTextContent('Ooh, that’s me! My curl just perked up.');
  later();
  write('hey');
  pass(WORDS_AFTER_MS + 100);
  write('hey Nimbo');
  pass(WORDS_AFTER_MS + 100);
  expect(feels()).toBeUndefined();
});

it('blushes at a kind word, once and without a line', () => {
  render(page());
  write('fix it please');
  pass(WORDS_AFTER_MS + 100);
  expect(feels()).toBe('happy');
  expect(line()).not.toBeInTheDocument();
  pass(1_900);
  expect(feels()).toBeUndefined();
  write('fix it');
  pass(WORDS_AFTER_MS + 100);
  write('fix it, thanks');
  pass(WORDS_AFTER_MS + 100);
  expect(feels()).toBeUndefined();
});

it('does not blush at a kind word that was in the draft', () => {
  render(page({ draft: 'please fix it' }));
  write('please fix it now');
  pass(WORDS_AFTER_MS + 100);
  expect(feels()).toBeUndefined();
});

it('does not take the words of a paste, or of a text put in the box, for typed ones', () => {
  render(page());
  paste('the log says: please try again, nimbo');
  pass(WORDS_AFTER_MS + 100);
  expect(feels()).toBeUndefined();
  taskBox.current!.value = 'thanks';
  write('thanks!');
  pass(WORDS_AFTER_MS + 100);
  expect(feels()).toBeUndefined();
  // What the reader types after it still counts.
  write('thanks! Nimbo');
  pass(WORDS_AFTER_MS + 100);
  expect(feels()).toBe('happy');
});

it('keeps a line that waits to be said when a face without words follows', () => {
  render(page());
  fireEvent.keyDown(taskBox.current!, { key: 'Enter' });
  expect(line()).toBeInTheDocument();
  // That line has ended, and the silence after it has two seconds left.
  pass(25_000);
  expect(line()).not.toBeInTheDocument();
  write('a'.repeat(1_199));
  write('a'.repeat(1_200));
  write(`${'a'.repeat(1_200)} please`);
  pass(WORDS_AFTER_MS + 100);
  expect(feels()).toBe('happy');
  expect(line()).not.toBeInTheDocument();
  pass(2_500);
  expect(line()).toHaveTextContent('Ooh, a long one! Let me fluff up and read.');
});

it.each([
  ['en', undefined],
  ['zh-CN', 'happy'],
] as const)('reads 请 as a kind word only in Chinese (%s)', (locale, mood) => {
  localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  render(page());
  write('请帮我看看');
  pass(WORDS_AFTER_MS + 100);
  expect(feels()).toBe(mood);
});

it('says a quiet word when a long text is deleted to nothing, once', () => {
  render(page());
  write('a'.repeat(199));
  write('');
  expect(line()).not.toBeInTheDocument();
  write('a'.repeat(200));
  write('a'.repeat(20));
  write('');
  expect(feels()).toBe('calm');
  expect(line()).toHaveTextContent('Poof, clear skies! Ready when you are.');
  later();
  write('a'.repeat(300));
  write('');
  expect(line()).not.toBeInTheDocument();
});

it('says nothing when the text empties because a task was started', () => {
  render(page());
  write('a'.repeat(300));
  // Run empties the box itself, and the reader then types and deletes one letter.
  taskBox.current!.value = '';
  write('a');
  write('');
  expect(line()).not.toBeInTheDocument();
});

it('never takes the caret from the box', () => {
  render(page());
  taskBox.current!.focus();
  write('a'.repeat(1_200));
  expect(line()).toBeInTheDocument();
  expect(taskBox.current).toHaveFocus();
});
