/** How long a poll waits for the read before it. The API client has no timeout of its own. */
export const STALLED_READ_MS = 60_000;

const startedAt = new WeakMap<AbortController, number>();

/** The controller of a read that starts now. */
export function startRead(): AbortController {
  const controller = new AbortController();
  startedAt.set(controller, performance.now());
  return controller;
}

/**
 * Whether a poll's tick should wait for `read`, the one in flight. Replacing a slow read on every
 * tick would keep any answer from showing, but one that may never settle must not end the polling.
 */
export function awaitsRead(read: AbortController | null): boolean {
  const started = read === null ? undefined : startedAt.get(read);
  return started !== undefined && performance.now() - started < STALLED_READ_MS;
}
