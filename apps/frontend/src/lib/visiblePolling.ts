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
 * reading until `now()` asks. Hiding the page cancels the read that is out and
 * holds the clock; showing it again reads at once if a read fell due meanwhile
 * (or was cut short), and otherwise waits for the one scheduled.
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
    let delay: number | null = 5000;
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
