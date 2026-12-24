import { act } from '@testing-library/react';
import { vi } from 'vitest';

/**
 * A page where nothing is near the view until the returned function brings an element there;
 * `vi.unstubAllGlobals` takes it away.
 */
export function stubNearView(): (target: Element) => void {
  const observed = new Map<Element, IntersectionObserverCallback>();
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(private readonly callback: IntersectionObserverCallback) {}
      observe(target: Element) {
        observed.set(target, this.callback);
      }
      disconnect() {}
    },
  );
  return (target) =>
    act(() =>
      observed.get(target)!(
        [{ isIntersecting: true, target } as unknown as IntersectionObserverEntry],
        {} as IntersectionObserver,
      ),
    );
}
