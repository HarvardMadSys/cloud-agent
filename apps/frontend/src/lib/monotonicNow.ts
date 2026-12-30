/**
 * A monotonic instant, in milliseconds.
 *
 * `performance.now()` is the source; the `Date.now()` fallback exists only for
 * an environment without it and is never mixed with it inside one comparison.
 */
export function monotonicNow(): number {
  return typeof performance !== 'undefined' && typeof performance.now === 'function'
    ? performance.now()
    : Date.now();
}
