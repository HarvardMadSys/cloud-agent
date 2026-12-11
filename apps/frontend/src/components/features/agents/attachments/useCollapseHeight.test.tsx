// @vitest-environment jsdom
import { act, cleanup, render } from '@testing-library/react';
import { flushSync } from 'react-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useCollapseHeight } from './useCollapseHeight';

/**
 * jsdom has no layout engine: every element measures zero. These tests stand in
 * for the two things the hook reads — the content's natural height and the
 * frame's current height — and for the Web Animation the browser would run.
 */

const CONTENT_HEIGHT = 100;

type FakeAnimation = {
  cancel: () => void;
  onfinish: (() => void) | null;
  finished: boolean;
  keyframes: Keyframe[];
};

let animations: FakeAnimation[] = [];

function installAnimationSupport() {
  animations = [];
  Object.defineProperty(HTMLDivElement.prototype, 'animate', {
    configurable: true,
    value(this: HTMLDivElement, keyframes: Keyframe[]) {
      const animation: FakeAnimation = {
        keyframes,
        finished: false,
        onfinish: null,
        cancel: () => {
          animation.finished = true;
        },
      };
      animations.push(animation);
      return animation as unknown as Animation;
    },
  });
}

function removeAnimationSupport() {
  delete (HTMLDivElement.prototype as unknown as { animate?: unknown }).animate;
}

/** Every element reports `contentHeight` as its content and the frame its drawn height. */
let drawnHeight = 0;
let contentHeight = CONTENT_HEIGHT;
/**
 * How the frame was styled each time the contents were measured. In a browser
 * that read lays the page out, so this is the height the composer had in that
 * layout.
 */
let reads: { height: string; overflow: string }[] = [];
function installMeasurements() {
  drawnHeight = 0;
  contentHeight = CONTENT_HEIGHT;
  reads = [];
  Object.defineProperty(HTMLElement.prototype, 'offsetHeight', {
    configurable: true,
    get(this: HTMLElement) {
      const frame = this.parentElement;
      if (frame?.hasAttribute('data-frame')) {
        reads.push({ height: frame.style.height, overflow: frame.style.overflow });
      }
      return contentHeight;
    },
  });
  Object.defineProperty(HTMLElement.prototype, 'getBoundingClientRect', {
    configurable: true,
    value(this: HTMLElement) {
      const height = this.hasAttribute('data-frame') ? drawnHeight : contentHeight;
      return { height, width: 0, top: 0, left: 0, right: 0, bottom: height, x: 0, y: 0 };
    },
  });
}

function Probe({ count, shape }: { count: number; shape?: number }) {
  const { frameRef, contentRef, mounted } = useCollapseHeight(count, shape);
  return (
    <div>
      <div ref={frameRef} data-frame="">
        {mounted ? <div ref={contentRef}>{count > 0 ? 'strip' : null}</div> : null}
      </div>
      <span data-state={String(mounted)} />
    </div>
  );
}

function state(): string {
  return document.querySelector('[data-state]')!.getAttribute('data-state')!;
}

function frameStyle(): { height: string; overflow: string } {
  const frame = document.querySelector<HTMLElement>('[data-frame]')!;
  return { height: frame.style.height, overflow: frame.style.overflow };
}

/** Stands in for ResizeObserver; the test calls the callbacks as the browser would. */
function observeResizes(): ResizeObserverCallback[] {
  const observers: ResizeObserverCallback[] = [];
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: ResizeObserverCallback) {
        observers.push(callback);
      }
      observe() {}
      disconnect() {}
    },
  );
  return observers;
}

beforeEach(() => {
  installMeasurements();
  vi.stubGlobal(
    'matchMedia',
    vi.fn(() => ({ matches: false }) as MediaQueryList),
  );
});

afterEach(() => {
  cleanup();
  removeAnimationSupport();
  vi.unstubAllGlobals();
  delete (HTMLElement.prototype as unknown as { offsetHeight?: unknown }).offsetHeight;
  delete (HTMLElement.prototype as unknown as { getBoundingClientRect?: unknown })
    .getBoundingClientRect;
});

describe('useCollapseHeight', () => {
  it('draws nothing while empty, and mounts as soon as something is attached', () => {
    const { rerender } = render(<Probe count={0} />);
    expect(state()).toBe('false');

    installAnimationSupport();
    rerender(<Probe count={1} />);
    expect(state()).toBe('true');
    // The first motion starts at zero: there was no height to grow from.
    expect(animations[0]!.keyframes).toEqual([{ height: '0px' }, { height: '100px' }]);
  });

  it('animates a removal from the height on screen down to nothing', () => {
    installAnimationSupport();
    const { rerender } = render(<Probe count={1} />);
    drawnHeight = CONTENT_HEIGHT;
    animations = [];

    // The contents are already gone; the box closes from the height they had.
    rerender(<Probe count={0} />);
    expect(state()).toBe('true');
    expect(animations).toHaveLength(1);
    expect(animations[0]!.keyframes).toEqual([{ height: '100px' }, { height: '0px' }]);

    act(() => animations[0]!.onfinish?.());
    expect(state()).toBe('false');
  });

  it('continues from where an interrupted motion was, rather than restarting', () => {
    installAnimationSupport();
    const { rerender } = render(<Probe count={1} />);
    drawnHeight = CONTENT_HEIGHT;
    animations = [];

    // A quick remove, then a quick add before the first motion finished.
    rerender(<Probe count={0} />);
    drawnHeight = 40; // where the closing motion had got to
    rerender(<Probe count={1} />);

    // The second motion begins at the cut height, not at zero or at full size.
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '40px' }, { height: '100px' }]);
    // And the superseded motion was cancelled, so it cannot settle later.
    expect(animations[0]!.finished).toBe(true);
  });

  it('treats two items filling the same row as no height change', () => {
    installAnimationSupport();
    const { rerender } = render(<Probe count={1} />);
    drawnHeight = CONTENT_HEIGHT;
    animations = [];

    rerender(<Probe count={2} />);
    // Nothing moved, so no motion is started — and the strip stays up.
    expect(animations).toHaveLength(0);
    expect(state()).toBe('true');
    // The frame was held while the contents were measured; with nothing to
    // animate, that hold is let go in the same task.
    expect(frameStyle()).toEqual({ height: '', overflow: '' });
  });

  it('keeps the change continuous when a row wraps onto a second line', () => {
    installAnimationSupport();
    const { rerender } = render(<Probe count={3} />);
    drawnHeight = CONTENT_HEIGHT;
    act(() => animations.at(-1)?.onfinish?.());
    animations = [];

    // As in a browser: by the time the effect runs, the new row is laid out
    // and the unstyled frame already measures it. The motion must still start
    // from the height that was on screen.
    contentHeight = CONTENT_HEIGHT * 2;
    drawnHeight = CONTENT_HEIGHT * 2;
    rerender(<Probe count={4} />);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '100px' }, { height: '200px' }]);
  });

  it('keeps the change continuous when a second row empties', () => {
    installAnimationSupport();
    contentHeight = CONTENT_HEIGHT * 2;
    const { rerender } = render(<Probe count={4} />);
    act(() => animations.at(-1)?.onfinish?.());
    animations = [];

    contentHeight = CONTENT_HEIGHT;
    drawnHeight = CONTENT_HEIGHT;
    rerender(<Probe count={3} />);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '200px' }, { height: '100px' }]);
  });

  it('closes from the height on screen after the strip resized on its own', () => {
    installAnimationSupport();
    const observers: ResizeObserverCallback[] = [];
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(callback: ResizeObserverCallback) {
          observers.push(callback);
        }
        observe() {}
        disconnect() {}
      },
    );
    const { rerender } = render(<Probe count={1} />);
    act(() => animations.at(-1)?.onfinish?.());
    animations = [];

    // The picture could not be decoded and became a short chip: no count
    // change, so only the resize is there to say so. The strip eases down to
    // it rather than snapping.
    contentHeight = 40;
    drawnHeight = 40;
    act(() => observers.forEach((callback) => callback([], {} as ResizeObserver)));
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '100px' }, { height: '40px' }]);
    act(() => animations.at(-1)!.onfinish?.());
    animations = [];

    // Removing it then closes from the chip's height, not the picture's.
    rerender(<Probe count={0} />);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '40px' }, { height: '0px' }]);
  });

  it('retargets a running motion when the contents resize in the middle of it', () => {
    installAnimationSupport();
    const observers: ResizeObserverCallback[] = [];
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(callback: ResizeObserverCallback) {
          observers.push(callback);
        }
        observe() {}
        disconnect() {}
      },
    );
    const { rerender } = render(<Probe count={0} />);
    rerender(<Probe count={1} />);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '0px' }, { height: '100px' }]);

    // Part-way through growing to the picture, it falls back to a chip.
    drawnHeight = 30;
    contentHeight = 40;
    act(() => observers.forEach((callback) => callback([], {} as ResizeObserver)));
    // The motion continues from where it was to the chip's height.
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '30px' }, { height: '40px' }]);
    expect(animations.at(-2)!.finished).toBe(true);
  });

  it('lands at once under prefers-reduced-motion instead of animating', () => {
    installAnimationSupport();
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => ({ matches: true }) as MediaQueryList),
    );
    const { rerender } = render(<Probe count={1} />);
    drawnHeight = CONTENT_HEIGHT;
    animations = [];

    rerender(<Probe count={0} />);
    // No motion at all, and the space is already closed.
    expect(animations).toHaveLength(0);
    expect(state()).toBe('false');
  });

  it('lands at once where the browser has no Web Animations API', () => {
    removeAnimationSupport();
    const { rerender } = render(<Probe count={1} />);
    drawnHeight = CONTENT_HEIGHT;

    // A first add still needs no motion; a removal must not wait for one to
    // finish either, or the strip would hang on screen forever.
    rerender(<Probe count={0} />);
    expect(state()).toBe('false');
  });
});

/**
 * The contents are measured after React has committed them, and in a browser
 * that read lays the page out. With the frame unstyled, the composer would
 * already be at its new height in that layout, before the motion that starts
 * from the old one, and a transcript at its end would have its scroll offset
 * clamped: it takes that for the reader leaving the end and stops following.
 */
describe('useCollapseHeight while it measures the contents', () => {
  it('holds the frame at the height it rested at when one of several is removed', () => {
    installAnimationSupport();
    contentHeight = CONTENT_HEIGHT * 2;
    drawnHeight = CONTENT_HEIGHT * 2;
    const { rerender } = render(<Probe count={2} />);
    reads = [];

    // The removed one is already unmounted, so an unstyled frame would lay out
    // at the shorter height as soon as what is left is measured.
    contentHeight = CONTENT_HEIGHT;
    rerender(<Probe count={1} />);
    expect(reads).toEqual([{ height: '200px', overflow: 'hidden' }]);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '200px' }, { height: '100px' }]);
    // The hold gives way to the motion's own target, and that to nothing.
    expect(frameStyle()).toEqual({ height: '100px', overflow: 'hidden' });
    act(() => animations.at(-1)!.onfinish?.());
    expect(frameStyle()).toEqual({ height: '', overflow: '' });
  });

  it('holds the frame at zero while the strip appears', () => {
    const { rerender } = render(<Probe count={0} />);
    installAnimationSupport();

    rerender(<Probe count={1} />);
    expect(reads).toEqual([{ height: '0px', overflow: 'hidden' }]);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '0px' }, { height: '100px' }]);
  });

  it('holds the frame where a motion was cut short, not where cancelling it snaps to', () => {
    installAnimationSupport();
    contentHeight = CONTENT_HEIGHT * 3;
    drawnHeight = CONTENT_HEIGHT * 3;
    const { rerender } = render(<Probe count={3} />);
    contentHeight = CONTENT_HEIGHT * 2;
    rerender(<Probe count={2} />);

    // A second removal while the first is still closing: cancelling that motion
    // leaves the frame at its target, which is not the height on screen.
    drawnHeight = 260;
    contentHeight = CONTENT_HEIGHT;
    reads = [];
    rerender(<Probe count={1} />);
    expect(reads).toEqual([{ height: '260px', overflow: 'hidden' }]);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '260px' }, { height: '100px' }]);
  });

  it('holds the frame at the height it rested at when the contents resize on their own', () => {
    installAnimationSupport();
    const observers = observeResizes();
    drawnHeight = CONTENT_HEIGHT;
    render(<Probe count={1} />);

    // A picture that cannot be decoded becomes a short chip.
    contentHeight = 40;
    drawnHeight = 40;
    act(() => observers.forEach((callback) => callback([], {} as ResizeObserver)));
    expect(reads.at(-1)).toEqual({ height: '100px', overflow: 'hidden' });
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '100px' }, { height: '40px' }]);
  });

  it('holds the frame where the motion was when the contents resize in the middle of it', () => {
    installAnimationSupport();
    const observers = observeResizes();
    const { rerender } = render(<Probe count={0} />);
    rerender(<Probe count={1} />);

    drawnHeight = 30;
    contentHeight = 40;
    act(() => observers.forEach((callback) => callback([], {} as ResizeObserver)));
    expect(reads.at(-1)).toEqual({ height: '30px', overflow: 'hidden' });
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '30px' }, { height: '40px' }]);
  });

  it('measures a strip that mounts with contents at its own height, and lets go', () => {
    installAnimationSupport();
    drawnHeight = CONTENT_HEIGHT;
    render(<Probe count={1} />);

    // Nothing was drawn before it, so nothing moves and nothing keeps the hold.
    expect(reads).toEqual([{ height: '100px', overflow: 'hidden' }]);
    expect(animations).toHaveLength(0);
    expect(frameStyle()).toEqual({ height: '', overflow: '' });
  });

  it('lets go of the frame at once under prefers-reduced-motion', () => {
    installAnimationSupport();
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => ({ matches: true }) as MediaQueryList),
    );
    contentHeight = CONTENT_HEIGHT * 2;
    drawnHeight = CONTENT_HEIGHT * 2;
    const { rerender } = render(<Probe count={2} />);
    reads = [];

    contentHeight = CONTENT_HEIGHT;
    rerender(<Probe count={1} />);
    expect(reads).toEqual([{ height: '200px', overflow: 'hidden' }]);
    // No motion follows, so nothing may keep the old height: the frame lands
    // on the new one at once.
    expect(animations).toHaveLength(0);
    expect(frameStyle()).toEqual({ height: '', overflow: '' });
  });

  it('lets go of the frame at once where the browser has no Web Animations API', () => {
    removeAnimationSupport();
    contentHeight = CONTENT_HEIGHT * 2;
    drawnHeight = CONTENT_HEIGHT * 2;
    const { rerender } = render(<Probe count={2} />);
    reads = [];

    contentHeight = CONTENT_HEIGHT;
    rerender(<Probe count={1} />);
    expect(reads).toEqual([{ height: '200px', overflow: 'hidden' }]);
    expect(frameStyle()).toEqual({ height: '', overflow: '' });
  });

  it('measures nothing when the last one goes, and closes from the height on screen', () => {
    installAnimationSupport();
    drawnHeight = CONTENT_HEIGHT;
    const { rerender } = render(<Probe count={1} />);
    reads = [];

    rerender(<Probe count={0} />);
    expect(reads).toEqual([]);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '100px' }, { height: '0px' }]);
    expect(frameStyle()).toEqual({ height: '0px', overflow: 'hidden' });
    act(() => animations.at(-1)!.onfinish?.());
    expect(state()).toBe('false');
  });
});

/**
 * An emptied strip asks React to unmount it once it has closed, and React does
 * that a little later, after the browser may have drawn a frame. Until then the
 * strip must stay closed: let go, it takes its contents' own height (their
 * padding) for that frame, and the composer grows and shrinks again under a
 * transcript that is following its end.
 */
describe('useCollapseHeight once an emptied strip has closed', () => {
  it('holds the frame at nothing until the strip is unmounted', () => {
    installAnimationSupport();
    drawnHeight = CONTENT_HEIGHT;
    const { rerender } = render(<Probe count={1} />);
    rerender(<Probe count={0} />);
    const closing = animations.at(-1)!;

    act(() => {
      closing.onfinish?.();
      // React has not unmounted it yet.
      expect(state()).toBe('true');
      expect(frameStyle()).toEqual({ height: '0px', overflow: 'hidden' });
    });
    expect(state()).toBe('false');

    // Attached again later: it grows from nothing, and lets go once grown.
    reads = [];
    rerender(<Probe count={1} />);
    expect(reads).toEqual([{ height: '0px', overflow: 'hidden' }]);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '0px' }, { height: '100px' }]);
    act(() => animations.at(-1)!.onfinish?.());
    expect(frameStyle()).toEqual({ height: '', overflow: '' });
  });

  it('keeps the strip up when something is attached before it is unmounted', () => {
    installAnimationSupport();
    drawnHeight = CONTENT_HEIGHT;
    const { rerender } = render(<Probe count={1} />);
    rerender(<Probe count={0} />);
    const closing = animations.at(-1)!;
    const contents = document.querySelector('[data-frame] > div');
    reads = [];

    act(() => {
      closing.onfinish?.();
      // An attachment arrives before React gets to the unmount, from an input
      // event that React renders straight away.
      flushSync(() => rerender(<Probe count={1} />));
    });
    // The unmount was taken back rather than done and undone: the same
    // contents, and one motion, growing from where the frame was held.
    expect(state()).toBe('true');
    expect(document.querySelector('[data-frame] > div')).toBe(contents);
    expect(reads).toEqual([{ height: '0px', overflow: 'hidden' }]);
    expect(animations.slice(animations.indexOf(closing) + 1)).toHaveLength(1);
    const growing = animations.at(-1)!;
    expect(growing.keyframes).toEqual([{ height: '0px' }, { height: '100px' }]);
    expect(growing.finished).toBe(false);

    // Nothing holds it once it has grown, and nothing takes it down.
    act(() => growing.onfinish?.());
    expect(frameStyle()).toEqual({ height: '', overflow: '' });
    expect(state()).toBe('true');
  });

  it('grows from nothing when something is attached as the strip is unmounted', () => {
    installAnimationSupport();
    drawnHeight = CONTENT_HEIGHT;
    const { rerender } = render(<Probe count={1} />);
    rerender(<Probe count={0} />);
    const closing = animations.at(-1)!;
    reads = [];

    act(() => {
      closing.onfinish?.();
      // This time React handles the attachment together with the unmount.
      rerender(<Probe count={1} />);
    });
    expect(state()).toBe('true');
    expect(reads).toEqual([{ height: '0px', overflow: 'hidden' }]);
    expect(animations.slice(animations.indexOf(closing) + 1)).toHaveLength(1);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '0px' }, { height: '100px' }]);
    act(() => animations.at(-1)!.onfinish?.());
    expect(frameStyle()).toEqual({ height: '', overflow: '' });
  });

  it('closes at once under prefers-reduced-motion, held at nothing', () => {
    installAnimationSupport();
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => ({ matches: true }) as MediaQueryList),
    );
    drawnHeight = CONTENT_HEIGHT;
    const { rerender } = render(<Probe count={1} />);

    rerender(<Probe count={0} />);
    expect(animations).toHaveLength(0);
    expect(state()).toBe('false');
    // Straight from where it was drawn to nothing, never to its contents' own
    // height. (This probe keeps the frame; the strip unmounts it.)
    expect(frameStyle()).toEqual({ height: '0px', overflow: 'hidden' });
  });

  it('closes at once where the browser has no Web Animations API, held at nothing', () => {
    removeAnimationSupport();
    drawnHeight = CONTENT_HEIGHT;
    const { rerender } = render(<Probe count={1} />);

    rerender(<Probe count={0} />);
    expect(state()).toBe('false');
    expect(frameStyle()).toEqual({ height: '0px', overflow: 'hidden' });
  });
});

/**
 * Left to the ResizeObserver, a change of shape that keeps the count is drawn
 * once before the motion starts: the frame is unstyled, so the composer takes
 * the new height for a frame, and a transcript at its end has its offset
 * clamped. A caller that knows about the change says so through `shape`.
 */
describe('useCollapseHeight when the contents change shape without a change in count', () => {
  it('starts the motion in the same commit, held at the height it rested at', () => {
    installAnimationSupport();
    const observers = observeResizes();
    drawnHeight = CONTENT_HEIGHT;
    const { rerender } = render(<Probe count={2} shape={1} />);
    reads = [];

    // The picture could not be decoded and is a chip now: the same two items,
    // in less height.
    contentHeight = 40;
    rerender(<Probe count={2} shape={0} />);
    expect(reads).toEqual([{ height: '100px', overflow: 'hidden' }]);
    expect(animations.map((animation) => animation.keyframes)).toEqual([
      [{ height: '100px' }, { height: '40px' }],
    ]);

    // The observer then finds the contents where the motion is already going,
    // and starts nothing more.
    act(() => observers.forEach((callback) => callback([], {} as ResizeObserver)));
    expect(animations).toHaveLength(1);
  });

  it('continues from where a running motion was cut', () => {
    installAnimationSupport();
    const { rerender } = render(<Probe count={0} shape={0} />);
    rerender(<Probe count={2} shape={1} />);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '0px' }, { height: '100px' }]);

    // Part-way through appearing, the picture turns into a chip.
    drawnHeight = 30;
    contentHeight = 40;
    reads = [];
    rerender(<Probe count={2} shape={0} />);
    expect(reads).toEqual([{ height: '30px', overflow: 'hidden' }]);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '30px' }, { height: '40px' }]);
    expect(animations.at(-2)!.finished).toBe(true);
  });
});

describe('useCollapseHeight when the contents resize on their own under reduced motion', () => {
  it('reads the contents the observer resized without holding the old height', () => {
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => ({ matches: true }) as MediaQueryList),
    );
    animations = [];
    const observers = observeResizes();
    drawnHeight = CONTENT_HEIGHT;
    render(<Probe count={2} />);
    reads = [];

    // A narrower window wraps the row; the browser has drawn the taller contents.
    contentHeight = 140;
    drawnHeight = 140;
    act(() => observers.forEach((callback) => callback([], {} as ResizeObserver)));
    expect(reads.at(-1)).toEqual({ height: '', overflow: '' });
    expect(frameStyle()).toEqual({ height: '', overflow: '' });
    expect(animations).toHaveLength(0);
  });

  it('holds the frame where a motion was cut when reduced motion came on during it', () => {
    installAnimationSupport();
    const observers = observeResizes();
    contentHeight = CONTENT_HEIGHT * 2;
    drawnHeight = CONTENT_HEIGHT * 2;
    const { rerender } = render(<Probe count={2} />);
    contentHeight = CONTENT_HEIGHT;
    rerender(<Probe count={1} />);
    expect(animations.at(-1)!.keyframes).toEqual([{ height: '200px' }, { height: '100px' }]);

    // Part-way down, reduced motion is switched on and the row wraps again.
    drawnHeight = 160;
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => ({ matches: true }) as MediaQueryList),
    );
    reads = [];
    contentHeight = 140;
    act(() => observers.forEach((callback) => callback([], {} as ResizeObserver)));
    // Unheld, the read would lay the frame out at the cancelled motion's 100 px target:
    // shorter than what was drawn (160 px) and than what follows (140 px).
    expect(reads.at(-1)).toEqual({ height: '160px', overflow: 'hidden' });
    expect(frameStyle()).toEqual({ height: '', overflow: '' });
    expect(animations.filter((animation) => !animation.finished)).toHaveLength(0);
  });
});
