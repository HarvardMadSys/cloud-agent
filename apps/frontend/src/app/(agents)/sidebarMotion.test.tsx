// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { useState } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ListMotion } from '@/components/features/agents/sidebar/sidebarMotionSignal';
import { UI_DURATION_ENTER_MS, UI_DURATION_EXIT_MS, UI_EASE } from '@/lib/motion';
import { useSidebarMotion } from './sidebarMotion';

/**
 * jsdom lays nothing out and runs no Web Animations. These tests stand in for
 * the two things the hook reads, the frame's drawn width and the list's own
 * width, and for the animation the browser would run.
 */

const LIST_WIDTH = 260;

type FakeAnimation = {
  keyframes: Keyframe[];
  options: KeyframeAnimationOptions;
  cancelled: boolean;
  onfinish: (() => void) | null;
  cancel: () => void;
};

let animations: FakeAnimation[] = [];
/** Where a running motion has drawn the frame; null when nothing holds it. */
let drawn: number | null = null;
/** The rail's place as drawn, which grows as the list closes. */
let railNow = 0;
const RAIL_WIDTH = 48;
let reducedMotion = false;
/** What the layout last handed the page beside the list. */
let signal: ListMotion;

function installBrowser() {
  animations = [];
  drawn = null;
  railNow = 0;
  reducedMotion = false;
  Object.defineProperty(HTMLDivElement.prototype, 'animate', {
    configurable: true,
    value(keyframes: Keyframe[], options: KeyframeAnimationOptions) {
      const animation: FakeAnimation = {
        keyframes,
        options,
        cancelled: false,
        onfinish: null,
        cancel: () => {
          animation.cancelled = true;
          drawn = null;
        },
      };
      animations.push(animation);
      return animation as unknown as Animation;
    },
  });
  Object.defineProperty(HTMLDivElement.prototype, 'getBoundingClientRect', {
    configurable: true,
    value(this: HTMLDivElement) {
      const rail = { rail: railNow, 'rail-drawn': RAIL_WIDTH }[this.dataset.testid ?? ''];
      const width = rail ?? drawn ?? (this.querySelector('aside') ? LIST_WIDTH : 0);
      return { width, height: 0, top: 0, left: 0, right: width, bottom: 0, x: 0, y: 0 };
    },
  });
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches: reducedMotion && query.includes('reduce'),
      media: query,
    })),
  );
}

function removeBrowser() {
  delete (HTMLDivElement.prototype as unknown as { animate?: unknown }).animate;
  delete (HTMLDivElement.prototype as unknown as { getBoundingClientRect?: unknown })
    .getBoundingClientRect;
  vi.unstubAllGlobals();
}

/**
 * The layout in small: a toggle, and the list inside its frame; with `rail`,
 * the place of the rail a closed list leaves beside the page.
 */
function Shell({ enabled = true, startCollapsed = false, rail = false }) {
  const [collapsed, setCollapsed] = useState(startCollapsed);
  const motion = useSidebarMotion(collapsed, enabled);
  signal = motion.signal;
  return (
    <>
      <button
        type="button"
        onClick={() => {
          motion.start(collapsed ? 'open' : 'close');
          setCollapsed(!collapsed);
        }}
      >
        {collapsed ? 'Expand' : 'Collapse'}
      </button>
      <button type="button" onClick={() => motion.start(collapsed ? 'close' : 'open')}>
        Ask for no change
      </button>
      <output data-testid="moving">{String(motion.moving)}</output>
      <div ref={motion.frameRef} data-testid="frame">
        {collapsed && !motion.closing ? null : <aside data-testid="list">tasks</aside>}
      </div>
      {rail ? (
        <div ref={motion.railRef} data-testid="rail">
          {collapsed ? <div data-testid="rail-drawn" /> : null}
        </div>
      ) : null}
    </>
  );
}

const frame = () => screen.getByTestId('frame');
const list = () => screen.queryByTestId('list');
const toggle = () => screen.getByRole('button', { name: /Expand|Collapse/ });

beforeEach(installBrowser);
afterEach(() => {
  cleanup();
  removeBrowser();
});

describe('useSidebarMotion', () => {
  it('keeps a closing list drawn and out of reach until its frame has shrunk to nothing', () => {
    render(<Shell />);
    const shown = list();

    fireEvent.click(toggle());

    // The reader's change is made at once; only the drawing follows it.
    expect(toggle()).toHaveTextContent('Expand');
    expect(list()).toBe(shown);
    expect(frame()).toHaveAttribute('inert');
    expect(frame().style.overflow).toBe('hidden');
    expect(screen.getByTestId('moving')).toHaveTextContent('true');
    expect(animations).toHaveLength(1);
    expect(animations[0].keyframes).toEqual([{ width: `${LIST_WIDTH}px` }, { width: '0px' }]);
    // A closing list leaves, at the exit's pace.
    expect(animations[0].options).toMatchObject({
      duration: UI_DURATION_EXIT_MS,
      easing: UI_EASE,
      fill: 'forwards',
    });

    act(() => animations[0].onfinish?.());

    expect(list()).not.toBeInTheDocument();
    expect(animations[0].cancelled).toBe(true);
    expect(frame()).not.toHaveAttribute('inert');
    expect(frame().style.overflow).toBe('');
    expect(screen.getByTestId('moving')).toHaveTextContent('false');
  });

  it('draws an opening list at once and widens its frame from nothing', () => {
    render(<Shell startCollapsed />);
    expect(list()).not.toBeInTheDocument();

    fireEvent.click(toggle());

    expect(list()).toBeInTheDocument();
    expect(frame()).not.toHaveAttribute('inert');
    expect(animations[0].keyframes).toEqual([{ width: '0px' }, { width: `${LIST_WIDTH}px` }]);
    // An opening one arrives, at the entrance's.
    expect(animations[0].options).toMatchObject({
      duration: UI_DURATION_ENTER_MS,
      easing: UI_EASE,
      fill: 'forwards',
    });

    act(() => animations[0].onfinish?.());
    expect(list()).toBeInTheDocument();
    expect(animations[0].cancelled).toBe(true);
    expect(frame().style.overflow).toBe('');
  });

  it('turns back from where an interrupted motion is drawn, without redrawing the list', () => {
    render(<Shell />);
    const shown = list();
    fireEvent.click(toggle());
    drawn = 120;

    fireEvent.click(toggle());

    expect(animations[0].cancelled).toBe(true);
    expect(animations[1].keyframes).toEqual([{ width: '120px' }, { width: `${LIST_WIDTH}px` }]);
    expect(list()).toBe(shown);
    expect(frame()).not.toHaveAttribute('inert');

    // The first motion ending late changes nothing.
    act(() => animations[0].onfinish?.());
    expect(screen.getByTestId('moving')).toHaveTextContent('true');
    act(() => animations[1].onfinish?.());
    expect(screen.getByTestId('moving')).toHaveTextContent('false');
    expect(list()).toBe(shown);
  });

  it('lands at once for a reader who asked for reduced motion', () => {
    reducedMotion = true;
    render(<Shell />);

    fireEvent.click(toggle());

    expect(list()).not.toBeInTheDocument();
    expect(animations).toHaveLength(0);
    expect(screen.getByTestId('moving')).toHaveTextContent('false');
  });

  it('lands at once where the browser has no Web Animations, or the list is not beside the page', () => {
    const { unmount } = render(<Shell enabled={false} />);
    fireEvent.click(toggle());
    expect(list()).not.toBeInTheDocument();
    unmount();

    removeBrowser();
    render(<Shell />);
    fireEvent.click(toggle());
    expect(list()).not.toBeInTheDocument();
    expect(animations).toHaveLength(0);
  });

  it('lands a closing list at once when the window becomes a phone’s mid-motion', () => {
    const { rerender } = render(<Shell />);
    fireEvent.click(toggle());
    expect(screen.getByTestId('moving')).toHaveTextContent('true');

    rerender(<Shell enabled={false} />);

    expect(list()).not.toBeInTheDocument();
    expect(animations[0].cancelled).toBe(true);
    expect(frame()).not.toHaveAttribute('inert');
    expect(screen.getByTestId('moving')).toHaveTextContent('false');
  });

  it('tells the page how much it will grow until the motion ends', () => {
    const { unmount } = render(<Shell />);
    expect(signal.moving).toBe(false);
    expect(signal.pageGrowth()).toBeNull();

    // Closing: the page will gain what the list is still drawn at.
    fireEvent.click(toggle());
    expect(signal.moving).toBe(true);
    expect(signal.pageGrowth()).toBe(LIST_WIDTH);
    drawn = 100;
    expect(signal.pageGrowth()).toBe(100);
    const closing = signal;

    // Turned back: the same motion, now to the list's width.
    fireEvent.click(toggle());
    expect(signal).toBe(closing);
    drawn = 120;
    expect(signal.pageGrowth()).toBe(120 - LIST_WIDTH);

    act(() => animations[1].onfinish?.());
    expect(signal.moving).toBe(false);
    expect(signal.pageGrowth()).toBeNull();

    // A motion cut short by its unmounting leaves no end behind.
    fireEvent.click(toggle());
    const pageGrowth = signal.pageGrowth;
    expect(pageGrowth()).toBe(LIST_WIDTH);
    unmount();
    expect(pageGrowth()).toBeNull();
  });

  it('counts the rail a closed list leaves in how much the page will grow', () => {
    render(<Shell rail />);

    // Closing: the page gains what the list is still drawn at, less what the
    // rail's place has yet to grow.
    fireEvent.click(toggle());
    expect(signal.pageGrowth()).toBe(LIST_WIDTH - RAIL_WIDTH);
    drawn = 100;
    railNow = 30;
    expect(signal.pageGrowth()).toBe(100 - (RAIL_WIDTH - 30));
    drawn = null;
    act(() => animations[0].onfinish?.());

    // Opening: the page loses the list's width, less the rail's place it
    // gets back as that shrinks to nothing.
    railNow = RAIL_WIDTH;
    fireEvent.click(toggle());
    drawn = 0;
    expect(signal.pageGrowth()).toBe(RAIL_WIDTH - LIST_WIDTH);
  });

  it('starts nothing for a change that is not made', () => {
    render(<Shell />);
    fireEvent.click(screen.getByRole('button', { name: 'Ask for no change' }));
    expect(animations).toHaveLength(0);
    expect(screen.getByTestId('moving')).toHaveTextContent('false');
    expect(list()).toBeInTheDocument();
  });
});
