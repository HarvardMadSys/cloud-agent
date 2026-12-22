// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { useState } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { UI_DURATION_ENTER_MS, UI_DURATION_EXIT_MS, UI_EASE } from '@/lib/motion';
import { useHeaderMotion, useSidebarMotion } from './sidebarMotion';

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
let reducedMotion = false;

function installBrowser() {
  animations = [];
  drawn = null;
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
      const width = drawn ?? (this.querySelector('aside') ? LIST_WIDTH : 0);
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

/** The layout in small: a toggle, and the list inside its frame. */
function Shell({ enabled = true, startCollapsed = false }) {
  const [collapsed, setCollapsed] = useState(startCollapsed);
  const motion = useSidebarMotion(collapsed, enabled);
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

  it('starts nothing for a change that is not made', () => {
    render(<Shell />);
    fireEvent.click(screen.getByRole('button', { name: 'Ask for no change' }));
    expect(animations).toHaveLength(0);
    expect(screen.getByTestId('moving')).toHaveTextContent('false');
    expect(list()).toBeInTheDocument();
  });
});

describe('the slim header beside a moving task list', () => {
  const HEIGHT = 52;
  type Phase = 'steady' | 'entering' | 'leaving';
  let moves: FakeAnimation[] = [];
  /** Where a running motion has drawn the header; null when nothing holds it. */
  let drawnHeight: number | null = null;

  beforeEach(() => {
    moves = [];
    drawnHeight = null;
    Object.defineProperty(HTMLElement.prototype, 'animate', {
      configurable: true,
      value(keyframes: Keyframe[], options: KeyframeAnimationOptions) {
        const animation: FakeAnimation = {
          keyframes,
          options,
          cancelled: false,
          onfinish: null,
          cancel: () => {
            animation.cancelled = true;
            drawnHeight = null;
          },
        };
        moves.push(animation);
        return animation as unknown as Animation;
      },
    });
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
      () => ({ height: drawnHeight ?? HEIGHT }) as DOMRect,
    );
  });
  afterEach(() => {
    cleanup();
    delete (HTMLElement.prototype as unknown as { animate?: unknown }).animate;
    vi.restoreAllMocks();
  });

  function Header({ phase }: { phase: Phase }) {
    return <header ref={useHeaderMotion(phase)} />;
  }
  const header = () => document.querySelector('header')!;

  it("grows from nothing as the list closes, over the list's time, and lets go when it has", () => {
    const view = render(<Header phase="entering" />);
    expect(moves).toHaveLength(1);
    expect(moves[0].keyframes).toEqual([
      { height: '0px', opacity: 0 },
      { height: `${HEIGHT}px`, opacity: 1 },
    ]);
    // The list leaves at the exit's pace, and the header arrives with it.
    expect(moves[0].options).toMatchObject({
      duration: UI_DURATION_EXIT_MS,
      easing: UI_EASE,
      fill: 'forwards',
    });
    expect(header().style.overflow).toBe('hidden');
    expect(header()).not.toHaveAttribute('inert');

    view.rerender(<Header phase="steady" />);
    expect(moves[0].cancelled).toBe(true);
    expect(header().style.overflow).toBe('');
  });

  it('shrinks to nothing, out of reach, as the list opens', () => {
    const view = render(<Header phase="steady" />);
    expect(moves).toHaveLength(0);

    view.rerender(<Header phase="leaving" />);
    expect(moves[0].keyframes).toEqual([
      { height: `${HEIGHT}px`, opacity: 1 },
      { height: '0px', opacity: 0 },
    ]);
    // The list arrives at the entrance's pace, and the header leaves with it.
    expect(moves[0].options).toMatchObject({ duration: UI_DURATION_ENTER_MS, easing: UI_EASE });
    expect(header()).toHaveAttribute('inert');
  });

  it('turns back from where it was cut short', () => {
    const view = render(<Header phase="entering" />);
    drawnHeight = 13;
    view.rerender(<Header phase="leaving" />);
    expect(moves[1].keyframes).toEqual([
      { height: '13px', opacity: 0.25 },
      { height: '0px', opacity: 0 },
    ]);
  });

  it('stays as it is where the browser has no Web Animations', () => {
    delete (HTMLElement.prototype as unknown as { animate?: unknown }).animate;
    render(<Header phase="leaving" />);
    expect(moves).toHaveLength(0);
    expect(header()).not.toHaveAttribute('inert');
    expect(header().style.overflow).toBe('');
  });
});
