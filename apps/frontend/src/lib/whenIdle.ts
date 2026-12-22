/** Safari has no idle callback: by then a page has drawn what it opened with. */
const WITHOUT_IDLE_MS = 1_000;

/** Runs `task` once the browser has nothing more urgent to do. The function returned cancels it. */
export function whenIdle(task: () => void): () => void {
  if (typeof window.requestIdleCallback !== 'function') {
    const timer = setTimeout(task, WITHOUT_IDLE_MS);
    return () => clearTimeout(timer);
  }
  const id = window.requestIdleCallback(() => task());
  return () => window.cancelIdleCallback(id);
}
