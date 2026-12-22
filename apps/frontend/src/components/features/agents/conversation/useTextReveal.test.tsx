// @vitest-environment jsdom
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { AssistantMessage } from './MessageBubbles';

const FIRST = 'The parser now reads both forms. ';
const PIECE = 'It keeps the older one for the files that were written before this change came in. ';

let reduced = false;

beforeEach(() => {
  reduced = false;
  vi.useFakeTimers({
    toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'performance', 'setTimeout'],
  });
  vi.stubGlobal('matchMedia', () => ({ matches: reduced }));
  Element.prototype.animate = vi.fn() as never;
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  delete (Element.prototype as Partial<Element>).animate;
});

function reply(text: string, streaming = true) {
  return <AssistantMessage text={text} streaming={streaming} />;
}

function start() {
  const { container, rerender } = render(reply(FIRST));
  const drawn = () => container.querySelector('[data-markdown]')!.textContent!;
  const pass = (ms: number) => act(() => void vi.advanceTimersByTime(ms));
  return {
    drawn,
    pass,
    show: (text: string, streaming = true) => rerender(reply(text, streaming)),
  };
}

it('draws a piece word by word over the time the next one takes to come', () => {
  const { drawn, pass, show } = start();
  expect(drawn()).toBe(FIRST.trimEnd());
  pass(250);
  const text = FIRST + PIECE;
  show(text);
  expect(drawn()).toBe(FIRST.trimEnd());

  const steps = new Set<string>();
  for (let at = 0; at < 260; at += 16) {
    pass(16);
    const now = drawn().trimEnd();
    expect(text.startsWith(now)).toBe(true);
    // No word is cut.
    expect(text.slice(now.length)).toMatch(/^(?:\s|$)/);
    steps.add(now);
  }
  expect(steps.size).toBeGreaterThan(4);
  expect(drawn()).toBe(text.trimEnd());
});

it('draws text without spaces a few characters at a time', () => {
  const { drawn, pass, show } = start();
  pass(250);
  const text = FIRST + '解析器现在两种形式都能读取并且保留旧的那一种'.repeat(4);
  show(text);
  const steps = new Set<string>();
  for (let at = 0; at < 260; at += 16) {
    pass(16);
    steps.add(drawn());
  }
  expect(steps.size).toBeGreaterThan(4);
  expect(drawn()).toBe(text);
});

it('goes on from where it is when the next piece comes early', () => {
  const { drawn, pass, show } = start();
  pass(250);
  show(FIRST + PIECE);
  pass(120);
  const held = drawn();
  expect(held.length).toBeGreaterThan(FIRST.length);
  expect(held.length).toBeLessThan(FIRST.length + PIECE.length - 20);
  show(FIRST + PIECE + PIECE);
  expect(drawn()).toBe(held);
  pass(420);
  expect(drawn()).toBe((FIRST + PIECE + PIECE).trimEnd());
});

it('draws the complete message at once', () => {
  const { drawn, pass, show } = start();
  pass(250);
  show(FIRST + PIECE);
  pass(50);
  expect(drawn().length).toBeLessThan(FIRST.length + PIECE.length - 20);
  show(FIRST + PIECE, false);
  expect(drawn()).toBe((FIRST + PIECE).trimEnd());
});

it('draws at once with reduced motion', () => {
  reduced = true;
  const { drawn, show } = start();
  show(FIRST + PIECE);
  expect(drawn()).toBe((FIRST + PIECE).trimEnd());
});

it('draws at once on a hidden page, for a replaced text and for one long after a gap', () => {
  const { drawn, show } = start();
  const visible = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
  show(FIRST + PIECE);
  expect(drawn()).toBe((FIRST + PIECE).trimEnd());
  visible.mockRestore();
  show(PIECE);
  expect(drawn()).toBe(PIECE.trimEnd());
  show(PIECE + PIECE.repeat(40));
  expect(drawn()).toBe(PIECE.repeat(41).trimEnd());
});

it('copies all that has arrived, drawn or not', async () => {
  const writeText = vi.fn(async () => {});
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
  const { container, rerender } = render(
    <AssistantMessage text={FIRST} streaming footer={<span>Usage</span>} />,
  );
  act(() => void vi.advanceTimersByTime(250));
  rerender(<AssistantMessage text={FIRST + PIECE} streaming footer={<span>Usage</span>} />);
  await act(async () => container.querySelector('button')!.click());
  expect(writeText).toHaveBeenCalledWith(FIRST + PIECE);
});
