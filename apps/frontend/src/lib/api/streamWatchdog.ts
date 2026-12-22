// A connection can die without a FIN or an RST: a laptop sleeps, a NAT forgets it. The server
// writes a keepalive comment into every quiet stream, so one that delivers nothing for several
// keepalives is dead; aborting it makes the client reconnect.

/**
 * Three times the server's 15 s keepalive (`_KEEPALIVE_S` in `cloud_agent/api/changes.py` and
 * `threads.py`, `TERMINAL_STREAM_WAIT_S` in the host's `terminals.py`). A job stream's frames can
 * be up to 30 s apart. Raise this if those grow.
 */
export const STREAM_IDLE_TIMEOUT_MS = 45_000;

export class StreamIdleError extends Error {
  constructor() {
    super(`The stream delivered nothing for ${STREAM_IDLE_TIMEOUT_MS / 1_000} seconds.`);
    this.name = 'StreamIdleError';
  }
}

export interface WatchedConnection {
  /** Aborts with the caller's reason, or with a `StreamIdleError` when the watchdog gives up. */
  readonly signal: AbortSignal;
  /**
   * `reader.read()`, watched; one that the watchdog ended rejects with its `StreamIdleError`,
   * whatever error the browser gives.
   */
  read(
    reader: ReadableStreamDefaultReader<Uint8Array>,
  ): Promise<ReadableStreamReadResult<Uint8Array>>;
  close(): void;
}

/** Call `close()` on every way out of the connection. */
export function watchConnection(caller?: AbortSignal): WatchedConnection {
  const controller = new AbortController();
  const follow = () => controller.abort(caller?.reason);
  if (caller?.aborted) follow();
  else caller?.addEventListener('abort', follow, { once: true });

  let state: 'ready' | 'watching' | 'closed' = 'ready';
  let heardAt = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let gaveUp: StreamIdleError | undefined;

  const stop = () => {
    clearTimeout(timer);
    timer = undefined;
  };
  // A throttled background tab can run a timer long after it was due, so each check compares the
  // time since the last chunk, on the monotonic clock.
  const check = () => {
    const quietMs = performance.now() - heardAt;
    if (quietMs < STREAM_IDLE_TIMEOUT_MS) {
      timer = setTimeout(check, STREAM_IDLE_TIMEOUT_MS - quietMs);
      return;
    }
    timer = undefined;
    gaveUp = new StreamIdleError();
    controller.abort(gaveUp);
  };

  return {
    signal: controller.signal,
    async read(reader) {
      if (state === 'ready') {
        state = 'watching';
        heardAt = performance.now();
        timer = setTimeout(check, STREAM_IDLE_TIMEOUT_MS);
      }
      let result: ReadableStreamReadResult<Uint8Array>;
      try {
        result = await reader.read();
      } catch (cause) {
        stop();
        throw gaveUp ?? cause;
      }
      if (result.done) stop();
      else heardAt = performance.now();
      return result;
    },
    close() {
      state = 'closed';
      stop();
      caller?.removeEventListener('abort', follow);
    },
  };
}
