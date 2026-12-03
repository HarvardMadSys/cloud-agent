/** A poll that `pollWhileVisible` returns: call it to stop. */
export interface VisiblePoll {
  (): void;
  /**
   * Read now: at once, or straight after the read already out. A hidden tab
   * reads when it is shown again.
   */
  now(): void;
}

/**
 * A single-flight poll that reads only while the page is visible.
 *
 * `read` returns the delay before the next read, or `null` when nothing needs
 * reading until `now()` asks. A read that throws keeps the last delay `read`
 * returned (5 s before any), so a `null` stays `null`.
 *
 * Hiding the page aborts `signal` and holds the clock. `read` should pass
 * `signal` to every request it makes, so that hiding really cancels it: the
 * read cut short is owed, and showing the page again reads at once. Otherwise
 * showing it reads at once if a read fell due meanwhile, and else waits for
 * the one scheduled.
 *
 * A read whose request cannot take `signal` runs on to its end, and the poll
 * waits for it. It should still drop an answer that arrives once `signal` is
 * aborted, since `stop()` aborts it too. Not knowing whether the answer was
 * used, the poll owes that read all the same: a quick hide and show then costs
 * a second round trip, and the user waits for it.
 */
export function pollWhileVisible(
  read: (signal: AbortSignal) => Promise<number | null>,
  initialDelay = 0,
): VisiblePoll {
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let controller: AbortController | null = null;
  let resume = false;
  // When the next read is due, or null when none is until `now()`.
  let due: number | null = Date.now() + initialDelay;
  // The last delay `read` returned, which a read that throws keeps.
  let delay: number | null = 5000;

  const wake = () => {
    clearTimeout(timer);
    if (stopped || document.hidden || controller || due === null) return;
    const wait = due - Date.now();
    if (wait > 0) timer = setTimeout(() => void refresh(), wait);
    else void refresh();
  };
  const refresh = async () => {
    if (stopped || document.hidden || controller) return;
    const current = new AbortController();
    controller = current;
    try {
      delay = await read(current.signal);
    } catch {
      // The caller displays read errors; a cancellation is intentionally silent.
    } finally {
      controller = null;
      // A read cut short by hiding still owes its answer when the page returns.
      if (resume || current.signal.aborted) due = Date.now();
      else due = delay === null ? null : Date.now() + delay;
      resume = false;
      wake();
    }
  };
  const visibility = () => {
    if (!document.hidden) return wake();
    clearTimeout(timer);
    controller?.abort();
  };
  const now = () => {
    due = Date.now();
    if (controller) resume = true;
    else wake();
  };
  document.addEventListener('visibilitychange', visibility);
  wake();
  const stop = () => {
    stopped = true;
    clearTimeout(timer);
    controller?.abort();
    document.removeEventListener('visibilitychange', visibility);
  };
  return Object.assign(stop, { now });
}
