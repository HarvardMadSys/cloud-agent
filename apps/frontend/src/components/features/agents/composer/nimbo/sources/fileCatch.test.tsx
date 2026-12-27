// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { act, cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { AttachmentStrip } from '../../../attachments/AttachmentStrip';
import type { AttachmentEntry } from '../../../attachments/useAttachments';
import { useFileDrop } from '../../../attachments/useFileDrop';
import NimboMind from '../NimboMind';
import { forgetNimboLines, SILENCE_MS } from '../reactions';
import { forgetPromptReactions } from './promptText';

const onLook = vi.fn();
const taskBox = createRef<HTMLTextAreaElement>();

/** The task box as New task draws it: the real outline of a drop and the real chips. */
function Box({ files, disabled }: { files: AttachmentEntry[]; disabled: boolean }) {
  const drop = useFileDrop({ disabled, onDrop: () => {} });
  return (
    <div data-testid="frame" {...drop.handlers} className={`ui-composer ${drop.className}`}>
      <AttachmentStrip entries={files} onRemove={() => {}} disabled={false} />
      <textarea ref={taskBox} />
    </div>
  );
}

function page(files: AttachmentEntry[] = [], disabled = false) {
  return (
    <LocaleProvider>
      <Box files={files} disabled={disabled} />
      <NimboMind account="reader" taskBox={taskBox} quiet={false} played={0} onLook={onLook} />
    </LocaleProvider>
  );
}

const line = () => document.querySelector('.ui-nimbo-line');
/** Time passes, and what it watches the page with has told it of the changes. */
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const feels = () => onLook.mock.lastCall?.[0].feels;
const later = () => pass(SILENCE_MS + 10_000);
const file = (key: string, status: AttachmentEntry['status'], path = `${key}.txt`) => ({
  key,
  path,
  size: 1,
  status,
  ...(status === 'rejected' ? { error: 'Too large' } : {}),
});
const drag = (type: 'dragOver' | 'dragLeave' | 'drop', types = ['Files']) =>
  fireEvent[type](document.querySelector('[data-testid=frame]')!, { dataTransfer: { types } });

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

it('watches a file over the box for as long as it is there', async () => {
  render(page());
  drag('dragOver');
  await pass(0);
  expect(feels()).toBe('amazed');
  await pass(30_000);
  expect(feels()).toBe('amazed');
  drag('dragLeave');
  await pass(0);
  expect(feels()).toBeUndefined();
  drag('dragOver');
  await pass(0);
  drag('drop');
  await pass(0);
  expect(feels()).toBeUndefined();
});

it('does not look up at text that is dragged, nor at files a busy box will not take', async () => {
  const { rerender } = render(page());
  drag('dragOver', ['text/plain']);
  await pass(0);
  rerender(page([], true));
  drag('dragOver');
  await pass(0);
  expect(onLook).not.toHaveBeenCalledWith(expect.objectContaining({ feels: 'amazed' }));
});

it('is glad of a file that is attached, and says so the first time', async () => {
  const { rerender } = render(page());
  rerender(page([file('a', 'uploading')]));
  await pass(0);
  expect(feels()).toBe('happy');
  expect(line()).toHaveTextContent('Caught it! Tucked safe under my scarf.');
  expect(line()).toHaveAttribute('aria-hidden', 'true');
  // The upload landing is no second catch.
  rerender(page([file('a', 'ready')]));
  await later();
  expect(feels()).toBeUndefined();
  rerender(page([file('a', 'ready'), file('b', 'uploading')]));
  await pass(0);
  expect(feels()).toBe('happy');
  expect(line()).not.toBeInTheDocument();
});

it('is glad once of a folder, whose files share a chip', async () => {
  const { rerender } = render(page());
  rerender(page([file('a', 'ready', 'docs/a.txt'), file('b', 'ready', 'docs/b.txt')]));
  await pass(0);
  expect(feels()).toBe('happy');
  await pass(1_900);
  rerender(
    page([
      file('a', 'ready', 'docs/a.txt'),
      file('b', 'ready', 'docs/b.txt'),
      file('c', 'ready', 'docs/c.txt'),
    ]),
  );
  await pass(0);
  expect(feels()).toBeUndefined();
});

it('is sorry, without a word, for a file that is refused', async () => {
  const { rerender } = render(page());
  rerender(page([file('a', 'rejected')]));
  await pass(0);
  expect(feels()).toBe('sad');
  expect(line()).not.toBeInTheDocument();
  await pass(1_900);
  expect(feels()).toBeUndefined();
  // An upload that fails after it was taken.
  rerender(page([file('a', 'rejected'), file('b', 'uploading')]));
  await pass(1_900);
  rerender(page([file('a', 'rejected'), file('b', 'rejected')]));
  await pass(0);
  expect(feels()).toBe('sad');
});

it('is glad when one file of several is taken, though another is refused', async () => {
  const { rerender } = render(page());
  rerender(page([file('a', 'rejected'), file('b', 'uploading')]));
  await pass(0);
  expect(feels()).toBe('happy');
});

it('makes nothing of files that were attached before it looked, or that are removed', async () => {
  const { rerender } = render(page([file('a', 'ready'), file('b', 'rejected')]));
  await pass(0);
  rerender(page([]));
  await pass(5_000);
  expect(onLook).not.toHaveBeenCalledWith(expect.objectContaining({ feels: 'happy' }));
  expect(onLook).not.toHaveBeenCalledWith(expect.objectContaining({ feels: 'sad' }));
});
