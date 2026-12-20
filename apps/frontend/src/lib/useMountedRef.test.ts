// @vitest-environment jsdom

import { cleanup, renderHook } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, describe, expect, it } from 'vitest';

import { useMountedRef } from './useMountedRef';

afterEach(cleanup);

describe('useMountedRef', () => {
  it('is true from the first render', () => {
    const seen: boolean[] = [];
    const hook = renderHook(() => {
      const mounted = useMountedRef();
      seen.push(mounted.current);
      return mounted;
    });

    expect(seen[0]).toBe(true);
    expect(hook.result.current.current).toBe(true);
  });

  it('keeps one ref across renders', () => {
    const hook = renderHook(() => useMountedRef());
    const first = hook.result.current;

    hook.rerender();

    expect(hook.result.current).toBe(first);
    expect(first.current).toBe(true);
  });

  it('is false once the component unmounts', () => {
    const hook = renderHook(() => useMountedRef());
    const mounted = hook.result.current;

    hook.unmount();

    expect(mounted.current).toBe(false);
  });

  it('is true again after Strict Mode mounts the component a second time', () => {
    const hook = renderHook(() => useMountedRef(), { wrapper: StrictMode });

    expect(hook.result.current.current).toBe(true);
  });
});
