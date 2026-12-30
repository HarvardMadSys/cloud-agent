// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { attemptLog, call, text } from '@/test/trajectories';
import { Harness } from '@/test/trajectoryHarness';
import { OVERVIEW_EXPANDED_STORAGE_KEY } from './overviewPreference';

beforeEach(() => {
  localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, '1');
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  localStorage.clear();
});

/** A pointer event built from a mouse event, for a jsdom without PointerEvent. */
function fallbackPointer(type: string, init: PointerEventInit): PointerEvent {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true });
  for (const [key, value] of Object.entries(init)) {
    Object.defineProperty(event, key, { value, configurable: true });
  }
  return event as PointerEvent;
}

const at = (second: number) => ({
  started_at: new Date(Date.UTC(2026, 7, 19, 10, 0, second)).toISOString(),
});
/** A run of `count` messages, each a step. */
const messages = (count: number, fields: (index: number) => object = at) => [
  attemptLog(Array.from({ length: count }, (_, index) => text(`step ${index + 1}`, fields(index)))),
];
const MANY = messages(8);
const GROWN = messages(9);

/** A build that took 15 seconds, the reply, and a call that never came back: an instant. */
const TIMED_REPLY = [
  attemptLog([
    call('Bash', { command: 'cargo build' }, 'Compiling', { ...at(0), duration_ms: 15_000 }),
    text('the build passes', at(16)),
    call('Bash', { command: 'cargo test' }, null, { ...at(16), state: 'open' }),
  ]),
];

describe('TrajectoryView overview', () => {
  function domain(): HTMLElement {
    const node = document.querySelector<HTMLElement>('[data-timeline-domain]');
    if (node === null) throw new Error('the overview rendered no domain layer');
    return node;
  }

  function track(): HTMLElement {
    return screen.getByRole('group', { name: /execution overview/i });
  }

  /** jsdom lays nothing out, so the track is given the width a card would have. */
  function withTrackWidth(width = 400): void {
    track().getBoundingClientRect = () =>
      ({ left: 0, right: width, top: 0, bottom: 40, width, height: 40, x: 0, y: 0 }) as DOMRect;
  }

  /** Dispatch a wheel step and report whether the overview took it. */
  function wheel(deltaY: number): boolean {
    const event = new WheelEvent('wheel', { deltaY, bubbles: true, cancelable: true });
    act(() => {
      track().dispatchEvent(event);
    });
    return event.defaultPrevented;
  }

  function pointer(type: string, init: PointerEventInit): void {
    const event =
      typeof PointerEvent === 'function'
        ? new PointerEvent(type, { bubbles: true, cancelable: true, ...init })
        : fallbackPointer(type, init);
    act(() => {
      track().dispatchEvent(event);
    });
  }

  /** A left-button drag across the track, in client pixels. */
  function drag(fromX: number, toX: number): void {
    pointer('pointerdown', { button: 0, pointerId: 1, clientX: fromX, clientY: 10 });
    pointer('pointermove', { pointerId: 1, clientX: toX, clientY: 10 });
    pointer('pointerup', { pointerId: 1, clientX: toX, clientY: 10 });
  }

  it('gives the wheel to the page when there is nothing left to zoom out to', () => {
    render(<Harness attempts={MANY} />);

    expect(wheel(100)).toBe(false);
    expect(domain().style.width).toBe('100%');
  });

  it('zooms in around the pointer, and back out to the whole run', () => {
    render(<Harness attempts={MANY} />);

    expect(wheel(-100)).toBe(true);
    expect(Number.parseFloat(domain().style.width)).toBeGreaterThan(100);

    expect(wheel(100)).toBe(true);
    expect(domain().style.width).toBe('100%');
  });

  it('clears the interval on Escape, and from the control that counts it', () => {
    const { container } = render(<Harness attempts={MANY} />);
    withTrackWidth();

    drag(0, 100);
    expect(container.querySelector('[data-timeline-focus="outside"]')).not.toBeNull();

    fireEvent.keyDown(track(), { key: 'Escape' });
    expect(container.querySelector('[data-timeline-focus="outside"]')).toBeNull();

    drag(0, 100);
    fireEvent.click(screen.getByRole('button', { name: /of 8 · Clear/ }));
    expect(container.querySelector('[data-timeline-focus="outside"]')).toBeNull();
  });

  it('projects recorded time when the reader asks for it', () => {
    render(<Harness attempts={TIMED_REPLY} />);

    const steps = screen.getByRole('button', { name: 'Steps' });
    const time = screen.getByRole('button', { name: 'Time' });
    expect(steps).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(time);

    expect(time).toHaveAttribute('aria-pressed', 'true');
    expect(steps).toHaveAttribute('aria-pressed', 'false');
    // The width is a `max()` expression jsdom's CSS parser drops, hence the data attribute.
    const bash = screen.getByRole('button', { name: 'Bash (tool, step 1)' });
    expect(bash).toHaveAttribute('data-recorded-width', 'true');
    expect(bash).not.toHaveAttribute('data-equal-duration');
  });

  it('says so when the run recorded no timing to project', () => {
    render(<Harness attempts={messages(8, () => ({}))} />);

    expect(screen.getByRole('button', { name: 'Time' })).toBeDisabled();
  });

  it('keeps the step a mark names selected while the window moves', () => {
    render(<Harness attempts={MANY} />);
    const mark = screen.getByRole('button', { name: 'Assistant message (assistant, step 1)' });

    fireEvent.click(mark);
    wheel(-100);

    expect(mark).toHaveAttribute('aria-pressed', 'true');
  });

  it('does not carry an interval from one projection into the other', () => {
    const { container } = render(<Harness attempts={MANY} />);
    withTrackWidth();

    drag(0, 100);
    expect(container.querySelectorAll('[data-timeline-focus="outside"]').length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('button', { name: 'Time' }));

    // The interval that meant five steps must not be read as five milliseconds.
    expect(container.querySelectorAll('[data-timeline-focus="outside"]')).toHaveLength(0);
    expect(screen.queryByRole('button', { name: /of 8 · Clear/ })).toBeNull();
  });

  it('brings a selected mark inside the right edge of the track', () => {
    render(<Harness attempts={MANY} />);
    withTrackWidth();
    wheel(-100);
    wheel(-100);
    const rows = document.querySelectorAll<HTMLElement>('[data-step-key]');

    fireEvent.click(rows[rows.length - 1]);

    const mark = document.querySelector<HTMLElement>('[data-span-key][aria-pressed="true"]');
    expect(mark).not.toBeNull();
    const left = Number.parseFloat(domain().style.left);
    const width = Number.parseFloat(domain().style.width);
    const markLeft = Number.parseFloat((mark as HTMLElement).style.left);
    // On the edge the mark has no visible width.
    expect(left + markLeft * (width / 100)).toBeLessThan(100);
  });

  it('keeps the last zero-duration mark inside the track', () => {
    render(<Harness attempts={TIMED_REPLY} />);

    fireEvent.click(screen.getByRole('button', { name: 'Time' }));

    // The second call has no result, so it is an instant at exactly the end
    // of the domain, where a mark drawn rightward from that point is clipped
    // away entirely.
    const waiting = screen.getByRole('button', { name: 'Bash (tool, step 3)' });
    expect(waiting).toHaveAttribute('data-edge-anchored', 'true');
    expect(waiting.style.transform).toBe('translateX(-100%)');
  });

  it('pans from the window at pointer-down, and does not pull an unchanged selection back when a step arrives', () => {
    const { rerender } = render(<Harness attempts={MANY} />);
    withTrackWidth();
    wheel(-100);
    fireEvent.click(document.querySelectorAll<HTMLElement>('[data-step-key]')[0]);
    pointer('pointerdown', { button: 2, pointerId: 1, clientX: 200, clientY: 10 });
    pointer('pointermove', { pointerId: 1, clientX: 180, clientY: 10 });
    const panned = domain().style.left;
    // The same coordinate again is no further movement; short, so the clamp does not hide a repeat.
    pointer('pointermove', { pointerId: 1, clientX: 180, clientY: 10 });
    expect(panned).not.toBe('0%');
    expect(domain().style.left).toBe(panned);
    pointer('pointermove', { pointerId: 1, clientX: 60, clientY: 10 });
    pointer('pointerup', { pointerId: 1, clientX: 60, clientY: 10 });
    const parked = domain().style.left;

    rerender(<Harness attempts={GROWN} />);

    expect(domain().style.left).toBe(parked);
  });

  it('does not scroll back to an unchanged interval when a step arrives', () => {
    const { rerender } = render(<Harness attempts={MANY} />);
    withTrackWidth();
    const first = document.querySelectorAll<HTMLElement>('[data-step-key]')[0];
    const scroll = vi.fn();
    first.scrollIntoView = scroll;

    drag(0, 100);
    expect(scroll).toHaveBeenCalledTimes(1);
    scroll.mockClear();

    rerender(<Harness attempts={GROWN} />);

    expect(scroll).not.toHaveBeenCalled();
  });

  it('brings the interval into view once the search stops hiding its first row', () => {
    render(<Harness attempts={MANY} />);
    withTrackWidth();
    const original = HTMLElement.prototype.scrollIntoView;
    const scroll = vi.fn();
    HTMLElement.prototype.scrollIntoView = scroll;
    try {
      // The search hides every step of the interval.
      fireEvent.change(screen.getByLabelText('Search steps'), { target: { value: 'step 8' } });
      drag(0, 100);
      expect(screen.getByRole('button', { name: /of 8 · Clear/ })).toBeInTheDocument();

      scroll.mockClear();
      fireEvent.change(screen.getByLabelText('Search steps'), { target: { value: '' } });

      expect(scroll).toHaveBeenCalled();
    } finally {
      HTMLElement.prototype.scrollIntoView = original;
    }
  });

  it('cancels the gesture in flight on Escape, edge pan included', () => {
    vi.useFakeTimers();
    const { container } = render(<Harness attempts={MANY} />);
    withTrackWidth();
    wheel(-100);
    drag(0, 100);
    expect(container.querySelector('[data-timeline-focus="outside"]')).not.toBeNull();

    pointer('pointerdown', { button: 0, pointerId: 1, clientX: 200, clientY: 10 });
    pointer('pointermove', { pointerId: 1, clientX: 410, clientY: 10 });
    act(() => {
      vi.advanceTimersByTime(100);
    });
    fireEvent.keyDown(track(), { key: 'Escape' });

    const parked = domain().style.left;
    expect(container.querySelector('[data-timeline-selection][data-dragging="true"]')).toBeNull();
    act(() => {
      vi.advanceTimersByTime(300);
    });
    expect(domain().style.left).toBe(parked);

    // The release must not commit the selection the reader just cancelled.
    pointer('pointerup', { pointerId: 1, clientX: 410, clientY: 10 });
    expect(container.querySelector('[data-timeline-focus="outside"]')).toBeNull();
  });

  it.each([
    ['a drag', 0],
    ['a pan', 2],
  ])('claims the Escape that cancels %s, so it cannot also stop the run', (_gesture, button) => {
    render(<Harness attempts={MANY} />);
    withTrackWidth();

    pointer('pointerdown', { button, pointerId: 1, clientX: 100, clientY: 10 });
    pointer('pointermove', { pointerId: 1, clientX: 250, clientY: 10 });

    expect(fireEvent.keyDown(track(), { key: 'Escape' })).toBe(false);
  });

  it('walks into steps appended while the pointer is held at an edge', () => {
    vi.useFakeTimers();
    const { rerender } = render(<Harness attempts={MANY} />);
    withTrackWidth();
    wheel(-100);

    pointer('pointerdown', { button: 0, pointerId: 1, clientX: 200, clientY: 10 });
    pointer('pointermove', { pointerId: 1, clientX: 410, clientY: 10 });
    act(() => {
      vi.advanceTimersByTime(100);
    });

    rerender(<Harness attempts={messages(16)} />);
    act(() => {
      vi.advanceTimersByTime(4000);
    });
    pointer('pointerup', { pointerId: 1, clientX: 410, clientY: 10 });

    // A gesture that had reached the old end carries on into the steps that arrived meanwhile.
    expect(document.querySelectorAll('[data-timeline-focus="inside"]').length).toBeGreaterThan(8);
  });
});
