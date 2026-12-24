// @vitest-environment jsdom
import { useRef } from 'react';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

let reduced = false;
let media = new EventTarget();

function reduceMotion() {
  reduced = true;
  act(() => void media.dispatchEvent(new Event('change')));
}

async function page() {
  // The place is kept from page to page, so each test reads the module afresh.
  vi.resetModules();
  const { useGlowFollowsPointer } = await import('./pageGlow');
  function Page() {
    const ref = useRef<HTMLDivElement>(null);
    useGlowFollowsPointer(ref);
    return <div ref={ref} data-testid="page" />;
  }
  const view = render(<Page />);
  const element = view.getByTestId('page');
  return { Page, view, x: () => element.style.getPropertyValue('--ui-glow-x') };
}

function point(clientX: number, clientY: number, pointerType = 'mouse') {
  const event = new MouseEvent('pointermove', { clientX, clientY });
  Object.defineProperty(event, 'pointerType', { value: pointerType });
  act(() => void window.dispatchEvent(event));
}

beforeEach(() => {
  vi.useFakeTimers();
  reduced = false;
  media = new EventTarget();
  vi.stubGlobal('matchMedia', () => Object.assign(media, { matches: reduced }));
  vi.stubGlobal('CSS', { registerProperty: () => undefined });
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
    new DOMRect(200, 0, 800, 700),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('the glow and the mouse', () => {
  it('trails the mouse, arrives, and then draws nothing more', async () => {
    const { x } = await page();
    expect(x()).toBe('');
    point(1000, 100);
    vi.advanceTimersByTime(100);
    expect(Number.parseFloat(x())).toBeGreaterThan(16);
    expect(Number.parseFloat(x())).toBeLessThan(92);
    vi.advanceTimersByTime(5_000);
    expect(x()).toBe('92.00%');
    expect(vi.getTimerCount()).toBe(0);
  });

  it('goes back to rest when the mouse leaves the window', async () => {
    const { x } = await page();
    point(1000, 100);
    vi.advanceTimersByTime(5_000);
    document.documentElement.dispatchEvent(new Event('pointerleave'));
    vi.advanceTimersByTime(5_000);
    expect(x()).toBe('16.00%');
  });

  it('rests for a finger and with reduced motion', async () => {
    const { x } = await page();
    point(1000, 100, 'touch');
    vi.advanceTimersByTime(1_000);
    expect(x()).toBe('');
    reduceMotion();
    point(1000, 100);
    vi.advanceTimersByTime(1_000);
    expect(x()).toBe('');
    expect(vi.getTimerCount()).toBe(0);
  });

  it('rests in a browser without @property', async () => {
    vi.stubGlobal('CSS', {});
    const { x } = await page();
    point(1000, 100);
    vi.advanceTimersByTime(1_000);
    expect(x()).toBe('');
  });

  it('waits while the window has no height, and follows once it has', async () => {
    vi.stubGlobal('innerHeight', 0);
    const { x } = await page();
    point(1000, 0);
    vi.advanceTimersByTime(1_000);
    expect(vi.getTimerCount()).toBe(0);
    vi.stubGlobal('innerHeight', 700);
    point(1000, 0);
    vi.advanceTimersByTime(5_000);
    expect(x()).toBe('92.00%');
  });

  it.each([
    ['on its way', 100],
    ['after it has arrived', 5_000],
  ])('rests at once when reduced motion is switched on %s', async (_when, ms) => {
    const { x } = await page();
    point(1000, 100);
    vi.advanceTimersByTime(ms);
    expect(x()).not.toBe('16.00%');
    reduceMotion();
    expect(x()).toBe('16.00%');
    expect(vi.getTimerCount()).toBe(0);
  });

  it('rests on the next page when reduced motion was switched on between the two', async () => {
    const { Page, view } = await page();
    point(1000, 100);
    vi.advanceTimersByTime(5_000);
    view.unmount();
    reduceMotion();
    const next = render(<Page />).getByTestId('page');
    expect(next.style.getPropertyValue('--ui-glow-x')).toBe('16.00%');
    expect(vi.getTimerCount()).toBe(0);
  });

  it('is where it was on the page that takes this one’s place, and goes on from there', async () => {
    const { Page, view, x } = await page();
    point(1000, 100);
    vi.advanceTimersByTime(200);
    const reached = x();
    view.unmount();
    expect(vi.getTimerCount()).toBe(0);
    const next = render(<Page />).getByTestId('page');
    expect(Number.parseFloat(reached)).toBeGreaterThan(30);
    expect(next.style.getPropertyValue('--ui-glow-x')).toBe(reached);
    vi.advanceTimersByTime(5_000);
    expect(next.style.getPropertyValue('--ui-glow-x')).toBe('92.00%');
  });
});
