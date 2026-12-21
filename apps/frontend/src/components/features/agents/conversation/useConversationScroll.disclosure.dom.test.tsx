// @vitest-environment jsdom
//
// A disclosure the reader toggles in the transcript holds still through the
// layout change it causes (`heldDisclosure.ts`), whether the transcript was
// following the end or holding a reading position. As in
// `useConversationScroll.dom.test.tsx`, jsdom has no layout, so the boxes come
// from a table; `e2e/transcript-scroll.spec.ts` checks the same in a browser.

import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useConversationScroll } from './useConversationScroll';

const VIEWPORT = 600;
const COMPOSER = 100;

/** Content coordinates of what the boxes report. */
let layout: { content: number; toggle: number; row: number };

/** The browser lays out what the toggle opened, between it and the row after it. */
function opened(height: number): void {
  layout.content += height;
  layout.row += height;
  FakeResizeObserver.instances.forEach((observer) => observer.trigger());
}

class FakeResizeObserver {
  static instances: FakeResizeObserver[] = [];
  constructor(private readonly callback: ResizeObserverCallback) {
    FakeResizeObserver.instances.push(this);
  }
  observe(): void {
    queueMicrotask(() => this.trigger());
  }
  unobserve(): void {}
  disconnect(): void {}
  trigger(): void {
    this.callback([], this as unknown as ResizeObserver);
  }
}

function stubTop(element: Element, top: () => number, height = 20): void {
  Object.defineProperty(element, 'getBoundingClientRect', {
    configurable: true,
    value: () => ({ top: top(), bottom: top() + height, height, left: 0, right: 800, width: 800 }),
  });
}

function Harness() {
  const scroll = useConversationScroll({ turnKeys: ['t1', 't2'], conversationKey: 'c' });
  const [open, setOpen] = useState(false);
  return (
    <div>
      <div ref={scroll.containerRef} data-testid="container">
        <div>
          <section data-turn-key="t1" data-testid="turn-t1" />
          <section data-turn-key="t2" data-testid="turn-t2">
            <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
              Show tool calls
            </button>
            <div data-testid="row" data-block-key="t2:row" />
          </section>
        </div>
        <div ref={scroll.composerRef} data-testid="composer" />
      </div>
      <output data-testid="mode">{scroll.mode}</output>
      <output data-testid="new">{String(scroll.hasNewContent)}</output>
      <button type="button" onClick={() => scroll.jumpToTurn('t2')}>
        jump
      </button>
    </div>
  );
}

function renderTranscript() {
  render(<Harness />);
  const region = screen.getByTestId('container');
  Object.defineProperty(region, 'clientHeight', { configurable: true, get: () => VIEWPORT });
  Object.defineProperty(region, 'scrollHeight', { configurable: true, get: () => layout.content });
  stubTop(region, () => 0, VIEWPORT);
  stubTop(screen.getByTestId('composer'), () => VIEWPORT - COMPOSER, COMPOSER);
  stubTop(screen.getByTestId('turn-t1'), () => -region.scrollTop, 1000);
  stubTop(screen.getByTestId('turn-t2'), () => 1000 - region.scrollTop, 1000);
  const toggle = screen.getByRole('button', { name: 'Show tool calls' });
  stubTop(toggle, () => layout.toggle - region.scrollTop);
  stubTop(screen.getByTestId('row'), () => layout.row - region.scrollTop);
  return { region, toggle };
}

async function settle(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => {
      requestAnimationFrame(() => resolve(null));
    });
  });
}

beforeEach(() => {
  layout = { content: 2000, toggle: 1500, row: 1540 };
  FakeResizeObserver.instances = [];
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('a disclosure the reader toggles', () => {
  it('stays where it was while following the end, and the transcript then holds there', async () => {
    const { region, toggle } = renderTranscript();
    await settle();
    expect(region.scrollTop).toBe(1400);
    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    const before = toggle.getBoundingClientRect().top;

    fireEvent.click(toggle);
    opened(500);
    await settle();

    // Following would have put the end back in view, 500px further down,
    // and carried the toggle out of the top of the view.
    expect(toggle.getBoundingClientRect().top).toBe(before);
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
    // Opening it is not new output.
    expect(screen.getByTestId('new')).toHaveTextContent('false');
  });

  it('stays where it was above the reading line while holding a reading position', async () => {
    // The row after the toggle is under the reading line, so it is what a
    // reflow would otherwise keep in place.
    layout = { content: 2000, toggle: 1010, row: 1060 };
    const { toggle } = renderTranscript();
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump' }));
    await settle();
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
    const before = toggle.getBoundingClientRect().top;

    fireEvent.click(toggle);
    opened(300);
    await settle();

    expect(toggle.getBoundingClientRect().top).toBe(before);
  });

  it('lets go at the reader’s next gesture, and after a press that moved nothing', async () => {
    const now = vi.spyOn(performance, 'now').mockReturnValue(1000);
    const { region, toggle } = renderTranscript();
    await settle();

    // A wheel at the end after the press: the next change follows the end again.
    fireEvent.click(toggle);
    fireEvent.wheel(region);
    opened(500);
    await settle();
    expect(region.scrollTop).toBe(layout.content - VIEWPORT);
    expect(screen.getByTestId('mode')).toHaveTextContent('following');

    // A press that changed nothing does not hold still for output half a
    // second later, which the transcript follows.
    fireEvent.click(toggle);
    now.mockReturnValue(1600);
    layout.content += 300;
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();
    expect(region.scrollTop).toBe(layout.content - VIEWPORT);
    expect(screen.getByTestId('mode')).toHaveTextContent('following');
  });
});
