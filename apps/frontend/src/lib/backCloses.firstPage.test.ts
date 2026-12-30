// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { useBackCloses } from './backCloses';
import { stubMedia } from './mediaTestSupport';
import { PHONE_QUERY } from './phoneQuery';

// In a file of its own: the tab must have no page before this one.

it('spends one press on all that was closed in another way in a new tab', async () => {
  stubMedia((query) => query === PHONE_QUERY);
  expect(window.history.length).toBe(1);
  const close = vi.fn();
  const view = renderHook(
    ({ open }) => {
      useBackCloses(open > 0, close);
      useBackCloses(open > 1, close);
      useBackCloses(open > 2, close);
    },
    { initialProps: { open: 3 } },
  );
  expect(window.history.state.openOver.depth).toBe(3);
  view.rerender({ open: 0 });
  window.history.back();
  await act(() => new Promise<void>((resolve) => setTimeout(resolve, 60)));
  // The tab's first entry, from which Back leaves.
  expect(window.history.state.openOver.depth).toBe(0);
  expect(close).not.toHaveBeenCalled();
});
