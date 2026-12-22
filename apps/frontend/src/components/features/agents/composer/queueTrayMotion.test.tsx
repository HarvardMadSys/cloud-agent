// @vitest-environment jsdom
import { useLayoutEffect, useRef } from 'react';
import { cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { UI_DURATION_EXIT_MS, UI_DURATION_FAST_MS } from '@/lib/motion';
import { QueueTrayMotion } from './queueTrayMotion';

const settle = () => new Promise<void>((resolve) => setTimeout(resolve));
const copies = () => [...document.querySelectorAll<HTMLElement>('[data-exit-ghost]')];
const animate = Element.prototype.animate;
const matchMedia = window.matchMedia;
let played: { element: Element; frames: Keyframe[]; timing: KeyframeEffectOptions }[];

function browser(reduced = false) {
  Element.prototype.animate = function (this: Element, frames: unknown, timing: unknown) {
    played.push({
      element: this,
      frames: frames as Keyframe[],
      timing: timing as KeyframeEffectOptions,
    });
    return { finished: new Promise(() => {}), cancel: () => {} } as unknown as Animation;
  } as Element['animate'];
  window.matchMedia = vi.fn(() => ({ matches: reduced })) as unknown as typeof window.matchMedia;
}

function Dock({ loaded, tray }: { loaded: boolean; tray: boolean }) {
  const read = useRef(false);
  useLayoutEffect(() => {
    read.current = loaded;
  }, [loaded]);
  return (
    <div>
      {tray ? (
        <section aria-label="Queued messages">
          A message
          <QueueTrayMotion read={read} />
        </section>
      ) : null}
    </div>
  );
}

beforeEach(() => {
  played = [];
  browser();
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({
    top: 100,
    left: 20,
    width: 300,
    height: 40,
  } as DOMRect);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  Element.prototype.animate = animate;
  window.matchMedia = matchMedia;
});

describe('the queue tray', () => {
  it('rises into place when a message joins a queue already read', () => {
    const { rerender } = render(<Dock loaded tray={false} />);
    rerender(<Dock loaded tray />);
    const frames = played.map((animation) => animation.frames[0]);
    expect(frames).toEqual([{ opacity: 0 }, { transform: 'translateY(8px)' }]);
  });

  it('is simply there when the page opens on a waiting message', () => {
    const { rerender } = render(<Dock loaded={false} tray={false} />);
    rerender(<Dock loaded tray />);
    expect(played).toEqual([]);
  });

  it('goes at once and fades out as an inert copy that holds no room', async () => {
    const { rerender } = render(<Dock loaded tray />);
    rerender(<Dock loaded tray={false} />);
    expect(document.querySelector('section[aria-label]')).toBeNull();
    await settle();
    const [copy] = copies();
    expect(copy.style.position).toBe('fixed');
    expect(copy.hasAttribute('inert')).toBe(true);
    expect(copy.hasAttribute('aria-label')).toBe(false);
    expect(played.at(-1)!.timing.duration).toBe(UI_DURATION_EXIT_MS);
    expect(played.at(-1)!.frames[1]).toEqual({ opacity: 0, transform: 'translateY(8px)' });
  });

  it('leaves no copy when another conversation takes the page', async () => {
    const { rerender } = render(<Dock loaded tray />);
    rerender(<Dock loaded={false} tray={false} />);
    await settle();
    expect(copies()).toEqual([]);
  });

  it('only fades, and briefly, with reduced motion', async () => {
    browser(true);
    const { rerender } = render(<Dock loaded tray={false} />);
    rerender(<Dock loaded tray />);
    rerender(<Dock loaded tray={false} />);
    await settle();
    expect(played).toHaveLength(2);
    for (const { frames, timing } of played) {
      expect(timing.duration).toBe(UI_DURATION_FAST_MS);
      expect(frames.flatMap(Object.keys)).toEqual(['opacity', 'opacity']);
    }
  });
});
