// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { useRef } from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  UI_DURATION_ENTER_MS,
  UI_DURATION_EXIT_MS,
  UI_DURATION_FAST_MS,
  UI_EASE,
} from '@/lib/motion';
import { SwapFade } from './SwapFade';

const settle = () => new Promise<void>((resolve) => setTimeout(resolve));
const copies = () => [...document.querySelectorAll<HTMLElement>('[data-exit-ghost]')];

interface Played {
  element: Element;
  frames: Keyframe[];
  timing: KeyframeEffectOptions;
  cancel: ReturnType<typeof vi.fn>;
  finish: () => void;
}

/** A browser that lays out and runs Web Animations, for a reader who wants motion, or not. */
function browser({ reduced = false } = {}): Played[] {
  const played: Played[] = [];
  Element.prototype.animate = function (this: Element, frames: unknown, timing: unknown) {
    let finish = () => {};
    const finished = new Promise<void>((resolve) => (finish = resolve));
    const cancel = vi.fn();
    played.push({
      element: this,
      frames: frames as Keyframe[],
      timing: timing as KeyframeEffectOptions,
      cancel,
      finish,
    });
    return { finished, cancel } as unknown as Animation;
  } as Element['animate'];
  window.matchMedia = vi.fn(() => ({ matches: reduced })) as unknown as typeof window.matchMedia;
  vi.spyOn(Element.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
  return played;
}

function Slot({ says, ...how }: { says: string; fast?: boolean; align?: 'end' }) {
  const target = useRef<HTMLDivElement>(null);
  return (
    <div className="relative">
      <div ref={target} id="target">
        <button type="submit">{says}</button>
      </div>
      <SwapFade on={says} target={target} {...how} />
    </div>
  );
}

const animate = Element.prototype.animate;
const matchMedia = window.matchMedia;
beforeEach(() => vi.restoreAllMocks());
afterEach(() => {
  cleanup();
  Element.prototype.animate = animate;
  window.matchMedia = matchMedia;
});

describe('SwapFade', () => {
  it('shows the new content at once and fades the old out as a copy that is no control', async () => {
    const played = browser();
    const { rerender } = render(<Slot says="Send" />);
    expect(played).toEqual([]);
    rerender(<Slot says="Queue" />);

    expect(screen.getAllByRole('button')).toHaveLength(1);
    expect(screen.getByRole('button', { name: 'Queue' })).toBeEnabled();
    const [copy] = copies();
    expect(copy).toHaveTextContent('Send');
    expect(copy).toHaveAttribute('inert');
    expect(copy).toHaveAttribute('aria-hidden', 'true');
    expect(copy).not.toHaveAttribute('id');
    expect(copy.style.position).toBe('absolute');

    const [out, into] = played;
    expect(out.element).toBe(copy);
    expect(out.frames[1]).toEqual({ opacity: 0 });
    expect(out.timing).toMatchObject({ duration: UI_DURATION_EXIT_MS, easing: UI_EASE });
    expect(into.element).toBe(document.getElementById('target'));
    expect(into.timing).toMatchObject({ duration: UI_DURATION_ENTER_MS, easing: UI_EASE });

    out.finish();
    await settle();
    expect(copies()).toEqual([]);
  });

  it('starts a second change from what is drawn, and ends the first fade-in', () => {
    const played = browser();
    const { rerender } = render(<Slot says="Send" />);
    rerender(<Slot says="Queue" />);
    const target = document.getElementById('target')!;
    // Half way through its fade-in, as the browser would report it.
    target.style.opacity = '0.5';
    rerender(<Slot says="Send" />);
    const [, firstIn, secondOut] = played;
    expect(secondOut.frames[0]).toEqual({ opacity: '0.5' });
    expect(firstIn.cancel).toHaveBeenCalledOnce();
    // Copies are made of the content alone, never of a copy.
    expect(copies().map((copy) => copy.textContent)).toEqual(['Queue', 'Send']);
  });

  it.each([
    ['with reduced motion', { reduced: true }, {}],
    ['where it is asked to', {}, { fast: true }],
  ])('fades both ways over the short length %s', (_name, reader, props) => {
    const played = browser(reader);
    const { rerender } = render(<Slot says="Send" {...props} />);
    rerender(<Slot says="Queue" {...props} />);
    expect(played.map(({ timing }) => timing.duration)).toEqual([
      UI_DURATION_FAST_MS,
      UI_DURATION_FAST_MS,
    ]);
    // Only opacity: nothing moves.
    expect(played.flatMap(({ frames }) => frames.flatMap(Object.keys))).toEqual(
      Array(4).fill('opacity'),
    );
  });

  it('holds the copy by the edge it shares, should the element narrow during the fade', () => {
    browser();
    const { rerender } = render(<Slot says="Send" />);
    rerender(<Slot says="Queue" />);
    expect(copies()[0].style).toMatchObject({ left: '0px', right: '' });
    cleanup();
    const { rerender: again } = render(<Slot says="Send" align="end" />);
    again(<Slot says="Queue" align="end" />);
    expect(copies()[0].style).toMatchObject({ left: '', right: '0px' });
  });

  it('changes at once where the browser has no Web Animations', () => {
    const { rerender } = render(<Slot says="Send" />);
    rerender(<Slot says="Queue" />);
    expect(copies()).toEqual([]);
    expect(screen.getByRole('button', { name: 'Queue' })).toBeVisible();
  });
});
