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

/** Content coordinates of what the boxes report, and the height of what the toggle opens. */
let layout: { content: number; toggle: number; row: number; calls: number };

/** The browser lays out what the toggle opened, between it and the row after it. */
function opened(height: number): void {
  layout.content += height;
  layout.row += height;
  layout.calls += height;
  FakeResizeObserver.instances.forEach((observer) => observer.trigger());
}

/** Output streams in at the end, below everything the toggle touches. */
function streamed(height: number): void {
  layout.content += height;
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

function stubTop(element: Element, top: () => number, height: number | (() => number) = 20): void {
  Object.defineProperty(element, 'getBoundingClientRect', {
    configurable: true,
    value: () => {
      const tall = typeof height === 'number' ? height : height();
      return { top: top(), bottom: top() + tall, height: tall, left: 0, right: 800, width: 800 };
    },
  });
}

function Harness({ live }: { live: boolean }) {
  const scroll = useConversationScroll({ turnKeys: ['t1', 't2'], conversationKey: 'c', live });
  const [open, setOpen] = useState(false);
  return (
    <div>
      <div ref={scroll.containerRef} data-testid="container">
        <div>
          <section data-turn-key="t1" data-testid="turn-t1" />
          <section data-turn-key="t2" data-testid="turn-t2">
            <button
              type="button"
              aria-expanded={open}
              aria-controls="calls"
              onClick={() => setOpen(!open)}
            >
              Show tool calls
            </button>
            <div id="calls" data-testid="calls" />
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
      <button type="button" onClick={() => scroll.jumpToTurn('t3')}>
        jump to a turn not on the page
      </button>
    </div>
  );
}

function renderTranscript({ live = true } = {}) {
  render(<Harness live={live} />);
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
  stubTop(
    screen.getByTestId('calls'),
    () => layout.toggle + 20 - region.scrollTop,
    () => layout.calls,
  );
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
  layout = { content: 2000, toggle: 1500, row: 1540, calls: 0 };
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

  it('is not carried off by what it opened being added to the page', async () => {
    const { region, toggle } = renderTranscript();
    await settle();
    fireEvent.click(toggle);
    // The commit that adds it, before the browser has laid it out.
    layout.content += 500;
    await act(async () => void screen.getByTestId('calls').append('npm test'));
    expect(region.scrollTop).toBe(1400);
  });

  it('opens and stays where it was when the page moved before the release', async () => {
    const { toggle } = renderTranscript();
    await settle();
    const at = { clientX: 10, clientY: 10, detail: 1 };
    fireEvent.pointerDown(toggle, at);
    streamed(200);
    await settle();
    const before = toggle.getBoundingClientRect().top;

    // The browser gives the click to what holds both the toggle and what came under the pointer.
    fireEvent.click(screen.getByTestId('turn-t2'), at);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    opened(500);
    await settle();
    expect(toggle.getBoundingClientRect().top).toBe(before);
  });

  it('stays where it was above the reading line while holding a reading position', async () => {
    // The row after the toggle is under the reading line, so it is what a
    // reflow would otherwise keep in place.
    layout = { content: 2000, toggle: 1010, row: 1060, calls: 0 };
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
  it('keeps following when what opened is short, through output streaming in meanwhile', async () => {
    layout = { content: 2000, toggle: 1800, row: 1840, calls: 0 };
    const { region, toggle } = renderTranscript();
    await settle();
    expect(toggle.getBoundingClientRect().top).toBe(400);

    // Output alone, after a press that opened nothing yet.
    fireEvent.click(toggle);
    streamed(100);
    await settle();
    expect(region.scrollTop).toBe(layout.content - VIEWPORT);
    expect(screen.getByTestId('mode')).toHaveTextContent('following');

    // A press that opens 60px while more output streams in: following still
    // leaves the toggle on screen, so the transcript follows.
    fireEvent.click(toggle);
    opened(60);
    streamed(100);
    await settle();
    expect(region.scrollTop).toBe(layout.content - VIEWPORT);
    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(toggle.getBoundingClientRect().top).toBe(140);
  });

  it('stays where it was however little it opened once no run is adding output', async () => {
    layout = { content: 2000, toggle: 1800, row: 1840, calls: 0 };
    const { toggle } = renderTranscript({ live: false });
    await settle();
    expect(toggle.getBoundingClientRect().top).toBe(400);

    fireEvent.click(toggle);
    opened(60);
    await settle();
    expect(toggle.getBoundingClientRect().top).toBe(400);
  });

  it('holds nothing for a press while a jump is still landing', async () => {
    layout = { content: 2000, toggle: 1010, row: 1060, calls: 0 };
    const { toggle } = renderTranscript();
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump' }));
    await settle();
    const before = toggle.getBoundingClientRect().top;

    // The jump looks for its turn again on the next frame; the press comes first.
    fireEvent.click(screen.getByRole('button', { name: 'jump to a turn not on the page' }));
    fireEvent.click(toggle);
    await settle();
    opened(300);
    await settle();

    // Nothing held the toggle: the row at the reading line kept its place.
    expect(toggle.getBoundingClientRect().top).toBe(before - 300);
  });
});

describe('a level of Chat that closes the rows', () => {
  it('holds the row being read when the page gets shorter than the reader’s offset', async () => {
    layout = { content: 2000, toggle: 1010, row: 1060, calls: 0 };
    const { region } = renderTranscript();
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump' }));
    await settle();
    const before = screen.getByTestId('row').getBoundingClientRect().top;

    // The browser clamps the offset, and its scroll event comes before the observer's report.
    layout = { content: 1200, toggle: 310, row: 360, calls: 0 };
    region.scrollTop = 600;
    fireEvent.scroll(region);
    await settle();
    expect(screen.getByTestId('row').getBoundingClientRect().top).toBe(before);
  });
});
