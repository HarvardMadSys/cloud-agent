// @vitest-environment jsdom
//
// Behaviour of the scroll controller itself.
//
// jsdom has no layout, so this file supplies one: the container reports a fixed
// viewport, each turn reports a position from a mutable table, and the composer
// floats over the last hundred pixels. That is enough to pin the decisions the
// hook makes — where a jump lands, which turn the reader is on, whether new
// output follows or holds — without pretending the arithmetic was measured in a
// browser. Real geometry still needs a real browser; see
// "Checking it in a browser" in `docs/developer/web-app.md`.

import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useConversationScroll } from './useConversationScroll';

const VIEWPORT_HEIGHT = 600;
const COMPOSER_HEIGHT = 100;
const CONTENT_HEIGHT = 2000;
/** Content coordinate of each turn's anchor. */
const TURN_TOPS: Record<string, number> = { t1: 0, t2: 400, t3: 1200 };

/** The layout table the stubs read, so a test can simulate a reflow. */
interface Layout {
  containerHeight: number;
  contentHeight: number;
  turnTops: Record<string, number>;
  /** Stored turns the browser is not laying out (`content-visibility: auto`). */
  skipped: string[];
  composerHeight: number;
}

let layout: Layout;

class FakeResizeObserver {
  static instances: FakeResizeObserver[] = [];
  private readonly callback: ResizeObserverCallback;

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback;
    FakeResizeObserver.instances.push(this);
  }

  observe(): void {
    // A real ResizeObserver delivers the initial state of everything it
    // observes, which is how the hook learns the page's starting height.
    queueMicrotask(() => this.trigger());
  }

  unobserve(): void {}
  disconnect(): void {}

  /** Report a layout change the way a browser would, after it happened. */
  trigger(): void {
    this.callback([], this as unknown as ResizeObserver);
  }
}

function stubRect(element: HTMLElement, rect: () => { top: number; height: number }): void {
  Object.defineProperty(element, 'getBoundingClientRect', {
    configurable: true,
    value: () => {
      const { top, height } = rect();
      return {
        top,
        bottom: top + height,
        height,
        left: 0,
        right: 800,
        width: 800,
        x: 0,
        y: top,
        toJSON: () => ({}),
      };
    },
  });
}

function Harness({
  turnKeys,
  withProcess = false,
  withPrompts = false,
}: {
  turnKeys: string[];
  withProcess?: boolean;
  withPrompts?: boolean;
}) {
  const scroll = useConversationScroll({ turnKeys, conversationKey: 'conversation' });
  return (
    <div>
      <div ref={scroll.containerRef} data-testid="container">
        <div>
          {turnKeys.map((key) => (
            <section key={key} data-testid={`turn-${key}`} data-turn-key={key}>
              {withPrompts ? (
                <div data-testid={`prompt-${key}`} data-block-key={`${key}:prompt`} />
              ) : null}
              {withProcess && key === 't3' ? (
                <>
                  <div data-testid="answer" data-block-key="t3:answer">
                    Final answer
                  </div>
                  <div data-testid="process" hidden>
                    <div data-testid="process-row" data-block-key="t3:process">
                      Recorded usage
                    </div>
                  </div>
                </>
              ) : null}
            </section>
          ))}
        </div>
        <div ref={scroll.composerRef} data-testid="composer" />
      </div>
      <output data-testid="active">{scroll.activeKey ?? ''}</output>
      <output data-testid="mode">{scroll.mode}</output>
      <output data-testid="away">{String(scroll.awayFromBottom)}</output>
      <output data-testid="new">{String(scroll.hasNewContent)}</output>
      <output data-testid="unavailable">{scroll.unavailableKey ?? ''}</output>
      <button type="button" onClick={() => scroll.jumpToTurn('t1')}>
        jump-first
      </button>
      <button type="button" onClick={() => scroll.jumpToTurn('t2')}>
        jump-middle
      </button>
      <button type="button" onClick={() => scroll.jumpToTurn('t3')}>
        jump-last
      </button>
      <button type="button" onClick={() => scroll.jumpToTurn('gone')}>
        jump-missing
      </button>
      <button type="button" onClick={scroll.returnToBottom}>
        bottom
      </button>
    </div>
  );
}

const container = () => screen.getByTestId('container');

/** One animation frame, inside `act`, which is where the hook measures. */
async function settle(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => {
      requestAnimationFrame(() => resolve(null));
    });
  });
}

beforeEach(() => {
  layout = {
    containerHeight: VIEWPORT_HEIGHT,
    contentHeight: CONTENT_HEIGHT,
    turnTops: { ...TURN_TOPS },
    skipped: [],
    composerHeight: COMPOSER_HEIGHT,
  };
  FakeResizeObserver.instances = [];
  vi.stubGlobal('ResizeObserver', FakeResizeObserver);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Render the rail's host, then give it the layout above. */
function renderConversation(
  turnKeys = ['t1', 't2', 't3'],
  withProcess = false,
  withPrompts = false,
) {
  render(<Harness turnKeys={turnKeys} withProcess={withProcess} withPrompts={withPrompts} />);
  const region = container();
  Object.defineProperty(region, 'clientHeight', {
    configurable: true,
    get: () => layout.containerHeight,
  });
  Object.defineProperty(region, 'scrollHeight', {
    configurable: true,
    get: () => layout.contentHeight,
  });
  stubRect(region, () => ({ top: 0, height: layout.containerHeight }));
  stubRect(screen.getByTestId('composer'), () => ({
    top: layout.containerHeight - layout.composerHeight,
    height: layout.composerHeight,
  }));
  for (const key of turnKeys) {
    const turn = screen.getByTestId(`turn-${key}`);
    // The rect is in viewport coordinates: where the turn is in the content,
    // less how far the content has been scrolled.
    stubRect(turn, () => ({
      top: layout.turnTops[key] - region.scrollTop,
      height: 200,
    }));
  }
  if (withPrompts) {
    for (const key of turnKeys) {
      const prompt = screen.getByTestId(`prompt-${key}`);
      stubRect(prompt, () => ({ top: layout.turnTops[key] - region.scrollTop, height: 40 }));
      // A skipped turn's own box is drawn; what the browser skips is its contents.
      Object.defineProperty(prompt, 'checkVisibility', {
        configurable: true,
        value: (options?: CheckVisibilityOptions) =>
          !(options?.contentVisibilityAuto && layout.skipped.includes(key)),
      });
    }
  }
  if (withProcess) {
    stubRect(screen.getByTestId('answer'), () => ({
      top: layout.turnTops.t3 + 40 - region.scrollTop,
      height: 60,
    }));
    stubRect(screen.getByTestId('process-row'), () =>
      screen.getByTestId('process').hidden
        ? { top: 0, height: 0 }
        : { top: layout.turnTops.t3 + 100 - region.scrollTop, height: 100 },
    );
  }
  return region;
}

describe('opening a conversation', () => {
  it('starts at the end and marks the newest turn', async () => {
    const region = renderConversation();
    await settle();

    expect(region.scrollTop).toBe(layout.contentHeight - layout.containerHeight);
    expect(screen.getByTestId('active')).toHaveTextContent('t3');
    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(screen.getByTestId('away')).toHaveTextContent('false');
  });
});

describe('jumping to a turn', () => {
  it('leaves the turn just below the top of the reading area', async () => {
    const region = renderConversation();
    await settle();

    fireEvent.click(screen.getByRole('button', { name: 'jump-last' }));
    await settle();

    // Turn 3 opens at 1200 in the content; the jump asks for 24px of clearance.
    expect(region.scrollTop).toBe(TURN_TOPS.t3 - 24);
    expect(screen.getByTestId('active')).toHaveTextContent('t3');
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });

  it('keeps reading even when the newest turn does not fill the page', async () => {
    layout.contentHeight = layout.containerHeight;
    const region = renderConversation();
    await settle();

    fireEvent.click(screen.getByRole('button', { name: 'jump-last' }));
    await settle();

    // The scroll clamps to the end, which must not be read as "follow again".
    expect(region.scrollTop).toBe(0);
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });

  it('says so instead of landing somewhere else when the turn is gone', async () => {
    renderConversation();
    await settle();

    fireEvent.click(screen.getByRole('button', { name: 'jump-missing' }));
    await settle();
    await settle();

    expect(screen.getByTestId('unavailable')).toHaveTextContent('gone');
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });
});

describe('reading while the conversation grows', () => {
  it('anchors the visible answer rather than a folded process row during reflow and disclosure', async () => {
    const region = renderConversation(['t1', 't2', 't3'], true);
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-last' }));
    await settle();
    const answerOffset = screen.getByTestId('answer').getBoundingClientRect().top;
    // A retained hidden row has a zero browser rect; it must not replace the
    // visible answer as the reading anchor simply because it is later in the DOM.
    expect(screen.getByTestId('process-row').getBoundingClientRect().top).toBe(0);
    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 120,
      turnTops: { ...layout.turnTops, t3: layout.turnTops.t3 + 120 },
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();
    expect(screen.getByTestId('answer').getBoundingClientRect().top).toBe(answerOffset);

    const heldAt = region.scrollTop;
    screen.getByTestId('process').hidden = false;
    layout = { ...layout, contentHeight: layout.contentHeight + 100 };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();
    expect(region.scrollTop).toBe(heldAt);
    screen.getByTestId('process').hidden = true;
    layout = { ...layout, contentHeight: layout.contentHeight - 100 };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();
    expect(screen.getByTestId('answer').getBoundingClientRect().top).toBe(answerOffset);
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });
  it('holds the reader place and reports the new content', async () => {
    const region = renderConversation();
    await settle();

    // Read turn 3, then a longer reply arrives below it.
    fireEvent.click(screen.getByRole('button', { name: 'jump-last' }));
    await settle();
    const settledAt = region.scrollTop;

    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 300,
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(region.scrollTop).toBe(settledAt);
    expect(screen.getByTestId('new')).toHaveTextContent('true');
    expect(screen.getByTestId('away')).toHaveTextContent('true');
  });

  it('follows new output when the reader is at the end', async () => {
    const region = renderConversation();
    await settle();

    layout = { ...layout, contentHeight: layout.contentHeight + 300 };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(region.scrollTop).toBe(layout.contentHeight - layout.containerHeight);
    expect(screen.getByTestId('mode')).toHaveTextContent('following');
  });

  it('keeps the reading position when earlier content reflows', async () => {
    const region = renderConversation();
    await settle();

    fireEvent.click(screen.getByRole('button', { name: 'jump-last' }));
    await settle();
    const anchored = TURN_TOPS.t3 - region.scrollTop;

    // A tool row above the reader's line expands by 120px.
    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 120,
      turnTops: { ...layout.turnTops, t3: layout.turnTops.t3 + 120 },
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(TURN_TOPS.t3 + 120 - region.scrollTop).toBe(anchored);
  });
});

describe('following the live end', () => {
  it('measures no turn or row while the output grows', async () => {
    const region = renderConversation(['t1', 't2', 't3'], true);
    await settle();
    let measured = 0;
    for (const element of region.querySelectorAll<HTMLElement>(
      '[data-turn-key], [data-block-key]',
    )) {
      const read = element.getBoundingClientRect.bind(element);
      Object.defineProperty(element, 'getBoundingClientRect', {
        configurable: true,
        value: () => {
          measured += 1;
          return read();
        },
      });
    }

    // Every streamed piece makes the page taller. Following the end needs no
    // row's position, so none is read for any of them.
    for (let piece = 0; piece < 3; piece += 1) {
      layout = { ...layout, contentHeight: layout.contentHeight + 100 };
      FakeResizeObserver.instances.forEach((observer) => observer.trigger());
      await settle();
    }

    expect(region.scrollTop).toBe(layout.contentHeight - layout.containerHeight);
    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(screen.getByTestId('active')).toHaveTextContent('t3');
    expect(measured).toBe(0);
  });

  it('measures the turns where they are once the reader scrolls away', async () => {
    const region = renderConversation();
    await settle();
    // While the view follows, output above moves turns 2 and 3 down, unmeasured.
    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 300,
      turnTops: { ...layout.turnTops, t2: 700, t3: 1500 },
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    // The reading line lands at 1150 + 96: below where turn 3 used to start,
    // above where it starts now.
    region.scrollTop = 1150;
    fireEvent.wheel(region);
    fireEvent.scroll(region);
    await settle();
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
    expect(screen.getByTestId('active')).toHaveTextContent('t2');

    // That measurement is what holds the reader's place when output above grows.
    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 120,
      turnTops: { ...layout.turnTops, t2: 820, t3: 1620 },
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();
    expect(region.scrollTop).toBe(1150 + 120);
  });
});

describe('stored turns the browser has not laid out', () => {
  it('keeps a jump on its turn while the turns around it take their real size', async () => {
    // A link to turn 2, whose box and turn 1's still hold a guess. Turn 2's
    // guess is short enough that turn 3, the newest stored turn, shows below
    // it. Turn 4 is the live turn.
    layout = { ...layout, turnTops: { t1: 0, t2: 400, t3: 700, t4: 900 }, skipped: ['t1', 't2'] };
    const region = renderConversation(['t1', 't2', 't3', 't4'], false, true);
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-middle' }));
    await settle();
    expect(region.scrollTop).toBe(400 - 24);

    // Both take their real size: turn 1 is 300px taller, turn 2 1000px.
    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 1300,
      turnTops: { t1: 0, t2: 700, t3: 2000, t4: 2200 },
      skipped: [],
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(region.scrollTop).toBe(700 - 24);
    expect(screen.getByTestId('active')).toHaveTextContent('t2');
    // Nothing arrived at the live end.
    expect(screen.getByTestId('new')).toHaveTextContent('false');
  });

  it('holds what the browser scrolled to while the turn above it lays out', async () => {
    layout = { ...layout, turnTops: { t1: 0, t2: 400, t3: 900 }, skipped: ['t2'] };
    const region = renderConversation(['t1', 't2', 't3'], false, true);
    await settle();

    // Find in page reveals turn 3's opening, with no wheel, touch or key. The
    // reading line falls in turn 2 above it, still blank.
    region.scrollTop = 500;
    fireEvent.scroll(region);
    await settle();
    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 1000,
      turnTops: { ...layout.turnTops, t3: 1900 },
      skipped: [],
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(layout.turnTops.t3 - region.scrollTop).toBe(900 - 500);
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });

  it('does not report a turn taking its real size below the reader as new content', async () => {
    // Turn 4 is the live turn and turn 3 the newest stored one, which the
    // browser always lays out.
    layout = { ...layout, turnTops: { t1: 0, t2: 400, t3: 1200, t4: 1600 } };
    const region = renderConversation(['t1', 't2', 't3', 't4']);
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-first' }));
    await settle();

    // Turn 2, between the reader and the newest turns, takes its real size.
    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 500,
      turnTops: { ...layout.turnTops, t3: 1700, t4: 2100 },
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();
    expect(region.scrollTop).toBe(0);
    expect(screen.getByTestId('new')).toHaveTextContent('false');

    // Output arriving at the live end is news.
    layout = { ...layout, contentHeight: layout.contentHeight + 300 };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();
    expect(screen.getByTestId('new')).toHaveTextContent('true');
  });

  it('reports the newest stored turn growing, as it can still be running behind a queued one', async () => {
    const region = renderConversation();
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-first' }));
    await settle();

    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 300,
      turnTops: { ...layout.turnTops, t3: layout.turnTops.t3 + 300 },
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(region.scrollTop).toBe(0);
    expect(screen.getByTestId('new')).toHaveTextContent('true');
  });

  it('keeps following when a finished turn first lays out at its guessed size', async () => {
    const region = renderConversation();
    await settle();
    expect(region.scrollTop).toBe(layout.contentHeight - layout.containerHeight);

    // A follow-up mounts the finished turn afresh as a stored one. Laid out at
    // a guess first, it shrinks the page and clamps the offset, then takes its
    // real size in the same frame. The first the hook hears is the observer.
    layout = { ...layout, contentHeight: layout.contentHeight + 100 };
    region.scrollTop = 500;
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(region.scrollTop).toBe(layout.contentHeight - layout.containerHeight);
    expect(screen.getByTestId('away')).toHaveTextContent('false');
  });

  it('still holds a reader whose own scroll lays out the turn above them', async () => {
    layout = {
      ...layout,
      contentHeight: 1700,
      turnTops: { t1: 0, t2: 500, t3: 1100 },
      skipped: ['t1'],
    };
    const region = renderConversation(['t1', 't2', 't3'], false, true);
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-middle' }));
    await settle();
    expect(region.scrollTop).toBe(500 - 24);

    // A wheel up by 200px moves through the layout on screen. Turn 1, now near
    // the view, takes its real size in the next frame. The observer is the
    // first to see it: in Chrome a scroll never brings such a layout first.
    fireEvent.wheel(region, { deltaY: -200 });
    region.scrollTop = 500 - 24 - 200;
    fireEvent.scroll(region);
    layout = {
      ...layout,
      contentHeight: 3700,
      turnTops: { t1: 0, t2: 2500, t3: 3100 },
      skipped: [],
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(layout.turnTops.t2 - region.scrollTop).toBe(24 + 200);
  });

  it('holds the reader through a fling that outlasts the touch that started it', async () => {
    let clock = 1000;
    vi.spyOn(performance, 'now').mockImplementation(() => clock);
    layout = { ...layout, contentHeight: 1700, turnTops: { t1: 0, t2: 500, t3: 1100 } };
    const region = renderConversation(['t1', 't2', 't3'], false, true);
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-middle' }));
    await settle();

    // The finger flicks upward and lifts. The page keeps scrolling a step a
    // frame with no touch event, well past the window a touch opens.
    fireEvent.touchMove(region);
    for (let step = 1; step <= 40; step += 1) {
      clock += 16;
      region.scrollTop = 476 - step;
      fireEvent.scroll(region);
    }
    // Turn 1, above the reader, grows (an image arriving late), and the next
    // step's first layout read is the first to see it.
    clock += 16;
    region.scrollTop = 476 - 41;
    layout = { ...layout, contentHeight: 3700, turnTops: { t1: 0, t2: 2500, t3: 3100 } };
    fireEvent.scroll(region);
    await settle();

    expect(layout.turnTops.t2 - region.scrollTop).toBe(500 - (476 - 41));
  });
});

describe('a scroll with no input event', () => {
  it('holds a reader while the newest stored turn grows above them, and reports it', async () => {
    let clock = 1000;
    vi.spyOn(performance, 'now').mockImplementation(() => clock);
    // Turn 3 is the newest stored turn, laid out and still able to grow; turn 4
    // is the live turn, where the reader is.
    layout = {
      ...layout,
      contentHeight: 3000,
      turnTops: { t1: 0, t2: 400, t3: 800, t4: 1200 },
      skipped: ['t1'],
    };
    const region = renderConversation(['t1', 't2', 't3', 't4'], false, true);
    await settle();
    region.scrollTop = 1400;
    fireEvent.wheel(region, { deltaY: 1400 });
    fireEvent.scroll(region);
    await settle();
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');

    // Long after the wheel, an autoscroll, a pen or a resumed scrollbar drag
    // moves the view 20px, and its first layout read is the first to see turn 3
    // 2000px taller: its outputs arrived.
    clock += 1000;
    region.scrollTop = 1420;
    layout = { ...layout, contentHeight: 5000, turnTops: { ...layout.turnTops, t4: 3200 } };
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(layout.turnTops.t4 - region.scrollTop).toBe(1200 - 1420);
    expect(screen.getByTestId('new')).toHaveTextContent('true');
  });

  it('holds a reader when focus that does not scroll lays out a turn far above them', async () => {
    layout = {
      ...layout,
      contentHeight: 3000,
      turnTops: { t1: 0, t2: 400, t3: 1400, t4: 1800 },
      skipped: ['t1'],
    };
    const region = renderConversation(['t1', 't2', 't3', 't4'], false, true);
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-last' }));
    await settle();
    expect(layout.turnTops.t3 - region.scrollTop).toBe(24);

    // A script scrolls the view 300px up and, in the same task, focuses a
    // control in turn 1 without scrolling to it. The browser lays turn 1 out
    // 250px taller, far above the view, and this scroll event is the first to
    // see it. Nothing was revealed: the reader moves by the script's 300px.
    layout = {
      ...layout,
      contentHeight: 3250,
      turnTops: { t1: 0, t2: 650, t3: 1650, t4: 2050 },
      skipped: [],
    };
    region.scrollTop = 1376 - 300;
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(layout.turnTops.t3 - region.scrollTop).toBe(24 + 300);
  });

  it('holds a reader when focus that does not scroll lays out a turn that fills the view', async () => {
    layout = {
      ...layout,
      contentHeight: 3000,
      turnTops: { t1: 0, t2: 400, t3: 1400, t4: 1800 },
      skipped: ['t1'],
    };
    const region = renderConversation(['t1', 't2', 't3', 't4'], false, true);
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-last' }));
    await settle();

    // The same script, but turn 1 is laid out 5000px taller: its rows now fill
    // the view while the control focused at its top stays far above it. Focus
    // laid turn 1 out without scrolling to it, so nothing was revealed.
    const control = screen.getByTestId('prompt-t1');
    control.tabIndex = -1;
    control.focus({ preventScroll: true });
    layout = {
      ...layout,
      contentHeight: 8000,
      turnTops: { t1: 0, t2: 5400, t3: 6400, t4: 6800 },
      skipped: [],
    };
    region.scrollTop = 1376 - 300;
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(layout.turnTops.t3 - region.scrollTop).toBe(24 + 300);
    expect(screen.getByTestId('new')).toHaveTextContent('false');
  });
});

describe('a scroll that leaves the end while output streams', () => {
  /** At the end, at rest: the landing write's own scroll event is spent. */
  async function restAtEnd(): Promise<HTMLElement> {
    const region = renderConversation();
    await settle();
    expect(region.scrollTop).toBe(1400);
    fireEvent.scroll(region);
    await settle();
    return region;
  }

  it('keeps a reveal into a turn laid out at the size it had, with output in that frame', async () => {
    layout = {
      ...layout,
      contentHeight: 2400,
      turnTops: { t1: 0, t2: 400, t3: 1400, t4: 1800 },
      skipped: ['t2'],
    };
    const region = renderConversation(['t1', 't2', 't3', 't4'], false, true);
    await settle();
    expect(region.scrollTop).toBe(1800);

    // Find in page lays turn 2 out at the size the browser kept for it, so no
    // turn moves, and scrolls to a match in it. 50px of output reached the
    // live end since the last frame, and this scroll event is the first to
    // see it.
    layout = { ...layout, contentHeight: 2450, skipped: [] };
    region.scrollTop = 500;
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(region.scrollTop).toBe(500);
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });

  it('lets an autoscroll step leave the end when output lands in its frame', async () => {
    const region = renderConversation(['t1', 't2', 't3'], false, true);
    await settle();
    expect(region.scrollTop).toBe(1400);

    // A selection or middle-button autoscroll moves the view 8px up, and its
    // scroll event is the first to see 50px of output.
    layout = { ...layout, contentHeight: 2050 };
    region.scrollTop = 1392;
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(region.scrollTop).toBe(1392);
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });

  it('keeps a reveal into a turn skipped since it was measured, laid out at a new size', async () => {
    layout = { ...layout, contentHeight: 2400, turnTops: { t1: 0, t2: 400, t3: 1400, t4: 1800 } };
    const region = renderConversation(['t1', 't2', 't3', 't4'], false, true);
    await settle();
    expect(region.scrollTop).toBe(1800);

    // Turn 2 was laid out when the hook measured it. The browser skips it
    // now, at the size it had, and following the end measures nothing.
    layout = { ...layout, skipped: ['t2'] };
    await settle();
    // It gained rows meanwhile, so focus lays it out 1000px taller and
    // scrolls to a control in it, in one task. No output arrives.
    layout = {
      ...layout,
      contentHeight: 3400,
      turnTops: { t1: 0, t2: 400, t3: 2400, t4: 2800 },
      skipped: [],
    };
    region.scrollTop = 1100;
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(region.scrollTop).toBe(1100);
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });

  it('keeps following when the composer shrinks under the end before more output', async () => {
    const region = renderConversation();
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-first' }));
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'bottom' }));
    await settle();
    expect(region.scrollTop).toBe(1400);

    // Back at the end, the back-to-bottom control hides and the composer is
    // 40px shorter. A layout read clamps the offset to the shorter page, and a
    // token lands before the next frame. A scroll event sees both before the
    // observer does: while output streams, the one from the hook's own last
    // write is pending at the start of every frame.
    layout = { ...layout, composerHeight: COMPOSER_HEIGHT - 40, contentHeight: 1960 };
    region.scrollTop = 1360;
    layout = { ...layout, contentHeight: 2010 };
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(region.scrollTop).toBe(1410);
  });

  it('lets a script scroll leave the end at rest as the composer shrinks', async () => {
    const region = await restAtEnd();

    // At rest, the composer is 60px shorter, 80px of output lands and a script
    // scrolls 30px up, all in one task. The script's scroll event comes before
    // the observer, while a clamp at rest reaches the observer first, which
    // marks the event to come. So this one, which nothing marked, carries the
    // script's move, though it is no larger than the shrink.
    layout = { ...layout, composerHeight: COMPOSER_HEIGHT - 60, contentHeight: 2020 };
    region.scrollTop = 1370;
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(region.scrollTop).toBe(1370);
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });

  it('keeps following when a clamp at rest is followed by another and output before its scroll event', async () => {
    const region = await restAtEnd();

    // At rest, the composer is 30px shorter and a layout read clamps the
    // offset. The observer sees the clamp first and keeps the end without a
    // write. The clamp's scroll event comes a frame later.
    layout = { ...layout, composerHeight: COMPOSER_HEIGHT - 30, contentHeight: 1970 };
    region.scrollTop = 1370;
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();
    expect(screen.getByTestId('mode')).toHaveTextContent('following');

    // Before it, the composer is 40px shorter again, a second read clamps the
    // offset and 80px of output lands. The event sees all of it first.
    layout = { ...layout, composerHeight: COMPOSER_HEIGHT - 70, contentHeight: 1930 };
    region.scrollTop = 1330;
    layout = { ...layout, contentHeight: 2010 };
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(region.scrollTop).toBe(1410);
  });

  it('keeps following when its own frame is the first to see a composer clamp at rest', async () => {
    const region = await restAtEnd();

    // A notification that needs no write (the composer getting wider) queues the
    // hook's frame. Before it runs, one task makes the composer 40px shorter, reads
    // layout, which clamps the offset, and lands 50px of output. The frame sees it
    // before the observer and before the clamp's scroll event, a frame late in Chrome.
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    layout = { ...layout, composerHeight: COMPOSER_HEIGHT - 40, contentHeight: 1960 };
    region.scrollTop = 1360;
    layout = { ...layout, contentHeight: 2010 };
    await settle();
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    fireEvent.scroll(region);
    await settle();

    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(region.scrollTop).toBe(1410);
  });

  it("handles a script scroll in a frame callback alike, with or without the hook's frame queued", async () => {
    const start = layout;
    const outcome = async (queued: boolean) => {
      layout = { ...start };
      FakeResizeObserver.instances = [];
      const region = await restAtEnd();
      // A frame callback makes the composer 60px shorter, lands 80px of output
      // and scrolls 30px up. The hook's frame, queued after it, sees this first;
      // with no frame queued, the observer does. The scroll event comes after.
      requestAnimationFrame(() => {
        layout = { ...layout, composerHeight: COMPOSER_HEIGHT - 60, contentHeight: 2020 };
        region.scrollTop = 1370;
      });
      if (queued) FakeResizeObserver.instances.forEach((observer) => observer.trigger());
      await settle();
      FakeResizeObserver.instances.forEach((observer) => observer.trigger());
      fireEvent.scroll(region);
      await settle();
      const seen = { top: region.scrollTop, mode: screen.getByTestId('mode').textContent };
      cleanup();
      return seen;
    };

    expect(await outcome(true)).toEqual(await outcome(false));
  });

  it('keeps following when a clamp at rest is followed by a composer clamp and output before its scroll event', async () => {
    const region = await restAtEnd();

    // At rest, the newest stored turn gets 300px shorter and a layout read clamps
    // the offset. The observer sees it first; its scroll event comes a frame later.
    layout = { ...layout, contentHeight: 1700 };
    region.scrollTop = 1100;
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());

    // Before it, the composer is 40px shorter, a second read clamps the offset
    // and 80px of output lands. The event sees all of it first.
    layout = { ...layout, composerHeight: COMPOSER_HEIGHT - 40, contentHeight: 1660 };
    region.scrollTop = 1060;
    layout = { ...layout, contentHeight: 1740 };
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(region.scrollTop).toBe(1140);
  });

  it('keeps following through composer clamps in consecutive frames, with output in the last', async () => {
    const region = await restAtEnd();

    // At rest, the composer gets 20px shorter with a layout read in each of
    // three frames. The observer sees the first clamp first. Each clamp's
    // scroll event comes a frame later and carries the next clamp with it.
    layout = { ...layout, composerHeight: COMPOSER_HEIGHT - 20, contentHeight: 1980 };
    region.scrollTop = 1380;
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    layout = { ...layout, composerHeight: COMPOSER_HEIGHT - 40, contentHeight: 1960 };
    region.scrollTop = 1360;
    fireEvent.scroll(region);
    await settle();
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    // The third clamp comes with 80px of output.
    layout = { ...layout, composerHeight: COMPOSER_HEIGHT - 60, contentHeight: 1940 };
    region.scrollTop = 1340;
    layout = { ...layout, contentHeight: 2020 };
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(region.scrollTop).toBe(1420);
  });
});

describe('a stored turn the browser lays out to reveal something in it', () => {
  // Turn 2 is an older stored turn the browser never laid out: its box holds a
  // 1000px guess for 5000px of rows. Turn 3 is the newest stored turn, turn 4
  // the live one. Focus, find in page or assistive technology lays turn 2 out
  // and scrolls to a match 2700px into it in one task. The scroll event
  // arrives with that layout, before the observer does.
  function reveal(region: HTMLElement) {
    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 4000,
      turnTops: { t1: 0, t2: 400, t3: 5400, t4: 5800 },
      skipped: [],
    };
    region.scrollTop = 3100;
    fireEvent.scroll(region);
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
  }

  beforeEach(() => {
    layout = {
      ...layout,
      contentHeight: 2400,
      turnTops: { t1: 0, t2: 400, t3: 1400, t4: 1800 },
      skipped: ['t2'],
    };
  });

  it('leaves a reader where the browser put them', async () => {
    const region = renderConversation(['t1', 't2', 't3', 't4'], false, true);
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-first' }));
    await settle();
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');

    reveal(region);
    await settle();

    expect(region.scrollTop).toBe(3100);
    expect(screen.getByTestId('active')).toHaveTextContent('t2');
    expect(screen.getByTestId('new')).toHaveTextContent('false');
  });

  it('leaves them there right after a step of their own scroll', async () => {
    const region = renderConversation(['t1', 't2', 't3', 't4'], false, true);
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-first' }));
    await settle();
    fireEvent.wheel(region, { deltaY: 100 });
    region.scrollTop = 100;
    fireEvent.scroll(region);
    await settle();

    // The reveal comes well within the window the wheel opened.
    reveal(region);
    await settle();

    expect(region.scrollTop).toBe(3100);
    expect(screen.getByTestId('active')).toHaveTextContent('t2');
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });

  it('stops following there, past the old end, instead of snapping to the new one', async () => {
    const region = renderConversation(['t1', 't2', 't3', 't4'], false, true);
    await settle();
    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(region.scrollTop).toBe(1800);

    reveal(region);
    await settle();

    expect(region.scrollTop).toBe(3100);
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
    expect(screen.getByTestId('away')).toHaveTextContent('true');
  });
});

describe('the hook and the reader together', () => {
  it('does not read its own compensation as the reader returning to the end', async () => {
    const region = renderConversation();
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-last' }));
    await settle();

    // A wheel, then a reflow inside the gesture window. The write that holds
    // the reader's place is this hook's, not theirs, and a clamped landing must
    // not be mistaken for the reader asking to follow the end again.
    fireEvent.wheel(region);
    layout = {
      ...layout,
      contentHeight: layout.contentHeight + 120,
      turnTops: { ...layout.turnTops, t3: layout.turnTops.t3 + 120 },
    };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    region.scrollTop = layout.contentHeight - layout.containerHeight;
    fireEvent.scroll(region);
    await settle();

    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });
});

describe('a stale write flag', () => {
  it('still resumes following when the compensation moved nothing', async () => {
    const region = renderConversation();
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-last' }));
    await settle();

    // Output arrives below the reader, so holding their place writes the offset
    // it already has. That write produces no scroll event, and the flag it left
    // behind must not swallow the reader's own next scroll.
    layout = { ...layout, contentHeight: layout.contentHeight + 300 };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');

    region.scrollTop = layout.contentHeight - layout.containerHeight;
    fireEvent.wheel(region);
    fireEvent.scroll(region);
    await waitFor(() => expect(screen.getByTestId('mode')).toHaveTextContent('following'));
  });
});

describe('a viewport that shrinks', () => {
  it('keeps following when the reader was at the end', async () => {
    const region = renderConversation();
    await settle();
    expect(region.scrollTop).toBe(layout.contentHeight - layout.containerHeight);

    // A shorter window is not the reader leaving the end: the bottom of the
    // page is still what they were looking at.
    layout = { ...layout, containerHeight: 400 };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(region.scrollTop).toBe(layout.contentHeight - layout.containerHeight);
  });
});

describe('layout changes before the next scroll frame', () => {
  it('keeps the latest manual position when output arrives before the next frame', async () => {
    const region = renderConversation();
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-first' }));
    await settle();

    fireEvent.wheel(region, { deltaY: 1000 });
    region.scrollTop = 1000;
    fireEvent.scroll(region);
    // Streaming or composer layout can be reported before the queued frame
    // has sampled the reader's new position.
    layout = { ...layout, contentHeight: layout.contentHeight + 120 };
    act(() => FakeResizeObserver.instances.forEach((observer) => observer.trigger()));

    expect(region.scrollTop).toBe(1000);
    await settle();
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
  });

  it('keeps following when reaching the bottom shrinks the content', async () => {
    const region = renderConversation();
    await settle();
    fireEvent.click(screen.getByRole('button', { name: 'jump-first' }));
    await settle();

    fireEvent.wheel(region, { deltaY: 1400 });
    region.scrollTop = layout.contentHeight - layout.containerHeight;
    fireEvent.scroll(region);
    // Hiding the back-to-bottom control can shrink the sticky composer.
    // Browsers clamp the scroll offset to the new maximum before notifying
    // ResizeObserver, so it is now below the previous maximum.
    layout = { ...layout, contentHeight: layout.contentHeight - 40 };
    region.scrollTop = layout.contentHeight - layout.containerHeight;
    act(() => FakeResizeObserver.instances.forEach((observer) => observer.trigger()));
    await settle();

    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    layout = { ...layout, contentHeight: layout.contentHeight + 120 };
    act(() => FakeResizeObserver.instances.forEach((observer) => observer.trigger()));
    await settle();
    expect(region.scrollTop).toBe(layout.contentHeight - layout.containerHeight);
    expect(screen.getByTestId('away')).toHaveTextContent('false');
  });
});

describe('going back to the bottom', () => {
  it('returns to the end and resumes following', async () => {
    const region = renderConversation();
    await settle();

    fireEvent.click(screen.getByRole('button', { name: 'jump-first' }));
    await settle();
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');

    fireEvent.click(screen.getByRole('button', { name: 'bottom' }));
    await settle();

    expect(region.scrollTop).toBe(layout.contentHeight - layout.containerHeight);
    expect(screen.getByTestId('mode')).toHaveTextContent('following');
    expect(screen.getByTestId('away')).toHaveTextContent('false');
  });
});

describe('a reader who scrolls', () => {
  it('stops following as soon as they take the scroll wheel', async () => {
    const region = renderConversation();
    await settle();

    region.scrollTop = 400;
    fireEvent.wheel(region);
    fireEvent.scroll(region);
    await settle();

    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
    expect(screen.getByTestId('away')).toHaveTextContent('true');
  });

  it('does not fight a scroll the browser performed itself', async () => {
    const region = renderConversation();
    await settle();

    // Focus moving to a control inside an older turn scrolls it into view with
    // no wheel, touch or scroll key from the reader. Snapping back to the end
    // would fight the focus ring on every frame the run keeps producing output.
    region.scrollTop = 400;
    fireEvent.scroll(region);
    await settle();
    expect(screen.getByTestId('mode')).toHaveTextContent('following');

    layout = { ...layout, contentHeight: layout.contentHeight + 300 };
    FakeResizeObserver.instances.forEach((observer) => observer.trigger());
    await settle();

    expect(region.scrollTop).toBe(400);
    expect(screen.getByTestId('mode')).toHaveTextContent('reading');
    expect(screen.getByTestId('active')).toHaveTextContent('t2');
  });

  it('follows again once they scroll back to the end themselves', async () => {
    const region = renderConversation();
    await settle();

    region.scrollTop = 400;
    fireEvent.wheel(region);
    fireEvent.scroll(region);
    await settle();

    region.scrollTop = layout.contentHeight - layout.containerHeight;
    fireEvent.wheel(region);
    fireEvent.scroll(region);
    await waitFor(() => expect(screen.getByTestId('mode')).toHaveTextContent('following'));
  });
});
