interface VisiblePoll {
  (): void;
  /** A hidden tab reads when it is shown again. */
  now(): void;
}

export interface PollOptions {
  /** Read each time the page is shown again, also where no read is due yet. */
  everyReturn?: boolean;
}

/**
 * A single-flight poll that reads only while the page is visible.
 *
 * `read` returns the delay before the next read, or null to wait for `now()`; one that throws keeps
 * the last delay.
 *
 * Hiding the page aborts `signal`, which `read` should pass to every request; the read cut short is
 * owed, and showing the page reads at once. A read that cannot take `signal` should drop an answer
 * that arrives after it aborts.
 */
export function pollWhileVisible(
  read: (signal: AbortSignal) => Promise<number | null>,
  initialDelay = 0,
  { everyReturn = false }: PollOptions = {},
): VisiblePoll {
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let controller: AbortController | null = null;
  let resume = false;
  let due: number | null = Date.now() + initialDelay;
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
      // The caller displays read errors; a cancellation is silent.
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
    if (!document.hidden) {
      if (everyReturn && due !== null) due = Date.now();
      return wake();
    }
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
