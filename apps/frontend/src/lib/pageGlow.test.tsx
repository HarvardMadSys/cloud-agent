// @vitest-environment jsdom
import { useRef } from 'react';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

let reduced = false;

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
  vi.stubGlobal('matchMedia', () => ({ matches: reduced }));
  HTMLElement.prototype.animate = vi.fn();
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
    new DOMRect(200, 0, 800, 700),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(HTMLElement.prototype, 'animate');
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
    reduced = true;
    point(1000, 100);
    vi.advanceTimersByTime(1_000);
    expect(x()).toBe('');
  });

  it('stops and rests when reduced motion is switched on midway', async () => {
    const { x } = await page();
    point(1000, 100);
    vi.advanceTimersByTime(100);
    reduced = true;
    vi.advanceTimersByTime(50);
    expect(x()).toBe('16.00%');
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
