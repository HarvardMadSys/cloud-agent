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

/** Lets a test say how long each frame takes: the function it returns ends one after `ms`. */
function framesByHand() {
  let waiting: FrameRequestCallback | null = null;
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    waiting = callback;
    return 1;
  });
  vi.stubGlobal('cancelAnimationFrame', () => (waiting = null));
  return (ms: number) =>
    act(() => {
      vi.advanceTimersByTime(ms);
      const callback = waiting;
      waiting = null;
      callback?.(performance.now());
    });
}

/** How often the text changes while each of six pieces is drawn, in frames of `length` ms. */
function stepsPerPiece(length: (drew: boolean) => number) {
  const frame = framesByHand();
  const { drawn, pass, show } = start();
  pass(250);
  return Array.from({ length: 6 }, (_, index) => {
    show(FIRST + PIECE.repeat(index + 1));
    let steps = 0;
    let drew = false;
    for (let at = 0; at < 250; ) {
      const before = drawn();
      const ms = length(drew);
      frame(ms);
      at += ms;
      drew = drawn() !== before;
      if (drew) steps += 1;
    }
    return steps;
  });
}

it('takes as many steps on a screen that draws 30 frames a second', () => {
  for (const steps of stepsPerPiece(() => 1000 / 30)) expect(steps).toBeGreaterThan(4);
});

it('takes fewer steps where drawing them holds up the frames', () => {
  for (const held of [34, 50, 80]) {
    const steps = stepsPerPiece((drew) => (drew ? held : 1000 / 60));
    for (const count of steps.slice(2)) expect(count).toBeLessThan(4);
    cleanup();
  }
});

it('cuts no word where the Markdown is longer than what it writes', () => {
  const { drawn, pass, show } = start();
  pass(250);
  const text = `${FIRST}Q&amp;A \\*one\\* and\n\n> ${'quoted words &amp; more\n> '.repeat(4)}end`;
  show(text);
  pass(1000);
  const whole = drawn();
  show(FIRST);
  show(text);
  const steps = new Set<string>();
  for (let at = 0; at < 260; at += 16) {
    pass(16);
    const now = drawn().trimEnd();
    expect(whole.startsWith(now)).toBe(true);
    expect(whole.slice(now.length)).toMatch(/^(?:\s|$)/);
    steps.add(now);
  }
  expect(steps.size).toBeGreaterThan(4);
});

it('cuts no character in two, in Markdown longer than what it writes and without spaces', () => {
  const { drawn, pass, show } = start();
  pass(250);
  show(`${FIRST}\\*${'\u{1f600}'.repeat(60)}`);
  const steps = new Set<string>();
  for (let at = 0; at < 260; at += 16) {
    pass(16);
    expect(drawn()).not.toMatch(/\p{Surrogate}/u);
    steps.add(drawn());
  }
  expect(steps.size).toBeGreaterThan(4);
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
