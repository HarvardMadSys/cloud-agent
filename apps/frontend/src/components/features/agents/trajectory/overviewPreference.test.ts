// @vitest-environment jsdom

import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { OVERVIEW_EXPANDED_STORAGE_KEY as KEY, useOverviewExpanded } from './overviewPreference';

beforeEach(() => localStorage.clear());
afterEach(cleanup);

describe('whether the execution overview is open', () => {
  it('does not change while it is shown because another tab opened its own', () => {
    const view = renderHook(() => useOverviewExpanded());
    expect(view.result.current[0]).toBe(false);

    localStorage.setItem(KEY, '1');
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: KEY, newValue: '1' }));
    });
    view.rerender();
    expect(view.result.current[0]).toBe(false);

    // The next one drawn starts from the newest choice.
    view.unmount();
    expect(renderHook(() => useOverviewExpanded()).result.current[0]).toBe(true);
  });

  it('follows the press, and stores it', () => {
    const { result } = renderHook(() => useOverviewExpanded());
    act(() => result.current[1](true));
    expect(result.current[0]).toBe(true);
    expect(localStorage.getItem(KEY)).toBe('1');
    act(() => result.current[1](false));
    expect(result.current[0]).toBe(false);
    expect(localStorage.getItem(KEY)).toBe('0');
  });
});
