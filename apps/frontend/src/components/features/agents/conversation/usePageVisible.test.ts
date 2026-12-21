// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { usePageVisible } from './usePageVisible';

function setVisibility(state: DocumentVisibilityState) {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(state);
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('usePageVisible', () => {
  it('is visible while the page is shown', () => {
    setVisibility('visible');
    const { result } = renderHook(() => usePageVisible());
    expect(result.current).toBe(true);
  });

  it('reads a page hidden before it mounted', () => {
    setVisibility('hidden');
    const { result } = renderHook(() => usePageVisible());
    expect(result.current).toBe(false);
  });

  it('follows the page as it is hidden and shown again', () => {
    setVisibility('visible');
    const { result } = renderHook(() => usePageVisible());
    act(() => {
      setVisibility('hidden');
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(result.current).toBe(false);
    act(() => {
      setVisibility('visible');
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(result.current).toBe(true);
  });

  it('stops listening once unmounted', () => {
    const removed = vi.spyOn(document, 'removeEventListener');
    const { unmount } = renderHook(() => usePageVisible());
    unmount();
    expect(removed).toHaveBeenCalledWith('visibilitychange', expect.any(Function));
  });
});
