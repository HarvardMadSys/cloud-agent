// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SidebarMotionSignal, type ListMotion } from '../sidebar/sidebarMotionSignal';
import {
  headerRows,
  ONE_ROW_FITS_REM,
  ONE_ROW_FROM_REM,
  TITLE_LEAST_REM,
  useHeaderRows,
} from './useHeaderRows';

const fits = ONE_ROW_FITS_REM * 16;
const from = ONE_ROW_FROM_REM * 16;
const least = TITLE_LEAST_REM * 16;
const still = { rem: 16, needs: 0 };

describe('headerRows', () => {
  it('keeps one row down to the width that holds every control and the title', () => {
    expect(headerRows({ ...still, oneRow: true, width: fits })).toBe(true);
    expect(headerRows({ ...still, oneRow: true, width: fits - 1 })).toBe(false);
  });

  it('takes one row only from a little wider, so a header that just fits does not flip', () => {
    expect(fits).toBeLessThan(from);
    expect(headerRows({ ...still, oneRow: false, width: fits })).toBe(false);
    expect(headerRows({ ...still, oneRow: false, width: from - 1 })).toBe(false);
    expect(headerRows({ ...still, oneRow: false, width: from })).toBe(true);
  });

  it('judges a header beside a moving list at the width it will have once the list stops', () => {
    // An opening list that will leave too little room: two rows at once.
    const opening = { ...still, oneRow: true, width: from };
    expect(headerRows({ ...opening, growth: fits - from - 1 })).toBe(false);
    expect(headerRows({ ...opening, growth: fits - from })).toBe(true);
    // A closing list that will leave room: two rows until it has stopped.
    expect(headerRows({ ...still, oneRow: false, width: fits, growth: from - fits })).toBe(false);
  });

  it('keeps its rows while the list moves to a width not yet known', () => {
    expect(headerRows({ ...still, oneRow: true, width: 0, growth: null })).toBe(true);
    expect(headerRows({ ...still, oneRow: false, width: 10 * from, growth: null })).toBe(false);
  });

  it('reads the widths in rem', () => {
    const large = { rem: 20, needs: 0 };
    expect(headerRows({ ...large, oneRow: false, width: ONE_ROW_FROM_REM * 20 })).toBe(true);
    expect(headerRows({ ...large, oneRow: true, width: ONE_ROW_FITS_REM * 20 - 1 })).toBe(false);
  });

  it('takes two rows for a title cut below 10rem, and one again only where it has 10rem', () => {
    const wide = 2 * from;
    expect(headerRows({ ...still, oneRow: true, width: wide, cutTitle: least - 1 })).toBe(false);
    expect(headerRows({ ...still, oneRow: true, width: wide, cutTitle: least })).toBe(true);
    // A title that shows whole is not short, however narrow it is.
    expect(headerRows({ ...still, oneRow: true, width: wide })).toBe(true);
    expect(headerRows({ ...still, oneRow: false, width: wide - 1, needs: wide })).toBe(false);
    expect(headerRows({ ...still, oneRow: false, width: wide, needs: wide })).toBe(true);
  });
});

/**
 * jsdom lays nothing out. These stand in for what the hook reads: the
 * header's width, and a title of 600px beside controls of `rest` px in one
 * row, cut short where the row leaves it less.
 */
let width = 0;
let rest = 934;
const TITLE = 600;

class Observer {
  static all: Observer[] = [];
  observed: Element[] = [];
  disconnected = false;
  constructor(readonly callback: ResizeObserverCallback) {
    Observer.all.push(this);
  }
  observe(target: Element) {
    this.observed.push(target);
  }
  disconnect() {
    this.disconnected = true;
  }
}

/** The probe resizes: the header's width or the root font size changed. */
function resize(to = width) {
  width = to;
  act(() => {
    for (const observer of Observer.all) {
      if (!observer.disconnected) observer.callback([], observer as unknown as ResizeObserver);
    }
  });
}

const rows = () => screen.getByRole('banner').dataset.rows;

function measure(element: HTMLElement, property: 'clientWidth' | 'scrollWidth') {
  if (element.tagName === 'HEADER') return width;
  if (element.tagName !== 'H1') return 0;
  const room = rows() === 'one' ? Math.max(0, width - rest) : width;
  return property === 'scrollWidth' ? TITLE : Math.min(TITLE, room);
}

let fonts: EventTarget;

beforeEach(() => {
  width = 0;
  rest = 934;
  Observer.all = [];
  vi.stubGlobal('ResizeObserver', Observer);
  fonts = new EventTarget();
  Object.defineProperty(document, 'fonts', { configurable: true, value: fonts });
  for (const property of ['clientWidth', 'scrollWidth'] as const) {
    Object.defineProperty(HTMLElement.prototype, property, {
      configurable: true,
      get(this: HTMLElement) {
        return measure(this, property);
      },
    });
  }
  Object.defineProperty(HTMLHeadingElement.prototype, 'getBoundingClientRect', {
    configurable: true,
    value(this: HTMLElement) {
      const drawn = this.clientWidth;
      return { width: drawn, height: 0, top: 0, left: 0, right: drawn, bottom: 0, x: 0, y: 0 };
    },
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.documentElement.style.fontSize = '';
  delete (document as unknown as { fonts?: unknown }).fonts;
  delete (HTMLElement.prototype as unknown as { clientWidth?: unknown }).clientWidth;
  delete (HTMLElement.prototype as unknown as { scrollWidth?: unknown }).scrollWidth;
  delete (HTMLHeadingElement.prototype as unknown as { getBoundingClientRect?: unknown })
    .getBoundingClientRect;
});

function Header() {
  const { oneRow, headerRef, titleRef, probeRef } = useHeaderRows();
  return (
    <header ref={headerRef} data-rows={oneRow ? 'one' : 'two'}>
      <span ref={probeRef} data-testid="probe" />
      <h1 ref={titleRef}>A title</h1>
    </header>
  );
}

const stopped: ListMotion = { moving: false, pageGrowth: () => null };

/** The header beside a task list that moves as the layout's `ListMotion` says. */
function show() {
  const view = render(
    <SidebarMotionSignal.Provider value={stopped}>
      <Header />
    </SidebarMotionSignal.Provider>,
  );
  return {
    ...view,
    move: (motion: ListMotion) =>
      view.rerender(
        <SidebarMotionSignal.Provider value={motion}>
          <Header />
        </SidebarMotionSignal.Provider>,
      ),
  };
}

/**
 * A motion as the layout publishes it: its end is unknown until `end` is set,
 * when its animation starts, and the header's growth is measured from there.
 */
function motion() {
  const state = { end: null as number | null };
  return {
    state,
    signal: {
      moving: true,
      pageGrowth: () => (state.end === null ? null : state.end - width),
    } satisfies ListMotion,
  };
}

describe('useHeaderRows', () => {
  it('observes only the probe, whose size the rows do not change, and judges each resize', () => {
    width = from;
    show();
    expect(rows()).toBe('one');
    expect(Observer.all).toHaveLength(1);
    expect(Observer.all[0].observed).toEqual([screen.getByTestId('probe')]);

    resize(fits - 1);
    expect(rows()).toBe('two');
    resize(fits);
    expect(rows()).toBe('two');
    resize(from);
    expect(rows()).toBe('one');
  });

  it('waits for a closing list to stop before it takes one row', () => {
    width = fits;
    const { move } = show();
    const closing = motion();
    move(closing.signal);
    closing.state.end = from;
    resize(fits + 10);
    resize(from - 1);
    expect(rows()).toBe('two');
    // The animation has reached its end and is held there.
    resize(from);
    expect(rows()).toBe('two');

    move(stopped);
    expect(rows()).toBe('one');
  });

  it('takes two rows as soon as an opening list would leave too little room', () => {
    width = from;
    const { move } = show();
    const opening = motion();
    move(opening.signal);
    expect(rows()).toBe('one');

    opening.state.end = fits - 1;
    resize(from - 1);
    expect(rows()).toBe('two');
    move(stopped);
    expect(rows()).toBe('two');
  });

  it('keeps its rows until the list stops where the end of its motion is not known', () => {
    width = from;
    const { move } = show();
    move(motion().signal);
    resize(fits - 1);
    expect(rows()).toBe('one');

    move(stopped);
    expect(rows()).toBe('two');
  });

  it('judges a cancelled motion at the width the header is left with', () => {
    width = fits;
    const { move } = show();
    const closing = motion();
    move(closing.signal);
    closing.state.end = from;
    resize();
    expect(rows()).toBe('two');
    // Cut short where it started, as when the window becomes a phone's.
    move(stopped);
    expect(rows()).toBe('two');

    // Turned back by the reader: the motion goes on, to the other end.
    resize(from);
    expect(rows()).toBe('one');
    const opening = motion();
    move(opening.signal);
    opening.state.end = fits - 1;
    resize(from - 1);
    expect(rows()).toBe('two');
    opening.state.end = from;
    resize(from - 2);
    expect(rows()).toBe('two');
    resize(from);
    move(stopped);
    expect(rows()).toBe('one');
  });

  it('stops observing, and measures nothing, once it is unmounted', () => {
    width = from;
    const { move, unmount } = show();
    const opening = motion();
    move(opening.signal);
    const [observer] = Observer.all;
    unmount();
    expect(observer.disconnected).toBe(true);

    const measured = vi.spyOn(globalThis, 'getComputedStyle');
    opening.state.end = fits - 1;
    act(() => {
      observer.callback([], observer as unknown as ResizeObserver);
      fonts.dispatchEvent(new Event('loadingdone'));
    });
    expect(measured).not.toHaveBeenCalled();
  });

  it('takes two rows for a title cut below 10rem, and one again only where it has 10rem', () => {
    // Controls wider than the thresholds allow for leave the title 72px.
    rest = from - 72;
    width = from;
    show();
    expect(rows()).toBe('two');

    resize(from + least - 72 - 1);
    expect(rows()).toBe('two');
    resize(from + least - 72);
    expect(rows()).toBe('one');
    expect(screen.getByRole('heading').clientWidth).toBe(least);
  });

  it('judges again when fonts finish loading or the root font size changes', () => {
    width = from + 100;
    show();
    expect(rows()).toBe('one');

    // A wider font loads, and the title is cut short.
    rest = width - 50;
    act(() => {
      fonts.dispatchEvent(new Event('loadingdone'));
    });
    expect(rows()).toBe('two');

    // A larger root font. The probe is 1rem tall, so it resizes.
    rest = 934;
    document.documentElement.style.fontSize = '20px';
    resize();
    expect(rows()).toBe('two');
    document.documentElement.style.fontSize = '';
    resize();
    expect(rows()).toBe('one');
  });
});
