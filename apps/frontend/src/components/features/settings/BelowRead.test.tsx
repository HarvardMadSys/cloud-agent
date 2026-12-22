// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ABOVE_WAIT_MS, BelowRead } from './BelowRead';

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const below = (ready: boolean) => (
  <BelowRead ready={ready}>
    <p>below</p>
  </BelowRead>
);

it('is mounted at once and drawn when what is above it is ready', () => {
  const { rerender } = render(below(false));
  const text = screen.getByText('below');
  expect(text).not.toBeVisible();

  rerender(below(true));
  // The same element, so whatever it started reading goes on.
  expect(screen.getByText('below')).toBe(text);
  expect(text).toBeVisible();
});

it('stays drawn when what is above it is read again', () => {
  const { rerender } = render(below(true));
  rerender(below(false));
  expect(screen.getByText('below')).toBeVisible();
});

it('does not wait for a slow answer longer than it says', () => {
  render(below(false));
  act(() => vi.advanceTimersByTime(ABOVE_WAIT_MS - 1));
  expect(screen.getByText('below')).not.toBeVisible();
  act(() => vi.advanceTimersByTime(1));
  expect(screen.getByText('below')).toBeVisible();
});

describe('where the address names something below', () => {
  const reached = vi.fn();
  const page = (ready: boolean) => (
    <main>
      <button>above</button>
      <BelowRead ready={ready}>
        <h2 id="named">below</h2>
      </BelowRead>
    </main>
  );
  const main = () => screen.getByRole('main');

  beforeEach(() => {
    reached.mockReset();
    // jsdom has no layout: the landing scrolls `main` to 300, which a browser tells it of after.
    Element.prototype.scrollIntoView = function scrollIntoView() {
      reached(this.id);
      main().scrollTop = 300;
    };
    window.history.replaceState(null, '', '#named');
  });
  afterEach(() => {
    delete (Element.prototype as Partial<Element>).scrollIntoView;
    window.history.replaceState(null, '', '/');
  });

  it('goes to it once it is drawn', () => {
    const { rerender } = render(page(false));
    expect(reached).not.toHaveBeenCalled();
    rerender(page(true));
    expect(reached.mock.calls).toEqual([['named']]);
  });

  it('goes to it when the wait ends, and again when what is above it has its length', () => {
    const { rerender } = render(page(false));
    act(() => vi.advanceTimersByTime(ABOVE_WAIT_MS));
    expect(reached).toHaveBeenCalledTimes(1);
    fireEvent.scroll(main());
    rerender(page(true));
    expect(reached).toHaveBeenCalledTimes(2);
  });

  it.each([
    [
      'scrolled',
      () => {
        main().scrollTop += 40;
        fireEvent.scroll(main());
      },
    ],
    ['moved the focus', () => screen.getByRole('button').focus()],
  ])('stays with a reader who has %s, before or after that', (_, move) => {
    const { rerender } = render(page(false));
    act(move);
    rerender(page(true));
    expect(reached).not.toHaveBeenCalled();
    cleanup();

    const next = render(page(false));
    act(() => vi.advanceTimersByTime(ABOVE_WAIT_MS));
    act(move);
    next.rerender(page(true));
    expect(reached).toHaveBeenCalledTimes(1);
  });

  it('goes nowhere for a name that is not below, or none', () => {
    for (const address of ['#elsewhere', '/']) {
      window.history.replaceState(null, '', address);
      render(page(false)).rerender(page(true));
      cleanup();
    }
    expect(reached).not.toHaveBeenCalled();
  });
});
