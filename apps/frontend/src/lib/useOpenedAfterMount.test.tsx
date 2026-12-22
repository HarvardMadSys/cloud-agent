// @vitest-environment jsdom
import { renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { useOpenedAfterMount } from './useOpenedAfterMount';

describe('useOpenedAfterMount', () => {
  it('is false for what was open with the page, and true for what opens later', () => {
    const { result, rerender } = renderHook(({ open }) => useOpenedAfterMount(open), {
      initialProps: { open: 'a' as string | null },
    });
    expect(result.current).toBe(false);
    rerender({ open: 'a' });
    expect(result.current).toBe(false);
    rerender({ open: 'b' });
    expect(result.current).toBe(true);
    rerender({ open: null });
    rerender({ open: 'a' });
    expect(result.current).toBe(true);
  });

  it('is true the first time a closed panel opens', () => {
    const { result, rerender } = renderHook(({ open }) => useOpenedAfterMount(open), {
      initialProps: { open: false },
    });
    expect(result.current).toBe(false);
    rerender({ open: true });
    expect(result.current).toBe(true);
  });
});
