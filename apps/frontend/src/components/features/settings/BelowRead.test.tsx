// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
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
