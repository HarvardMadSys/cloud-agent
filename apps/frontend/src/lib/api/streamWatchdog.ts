// The watchdog on each connection of the owner's long-lived streams: the change
// stream (`agentChanges.ts`), a turn's events (`agents/events.ts`) and a
// terminal's output (`agents/terminals.ts`).
//
// A connection can die without a FIN or an RST: a laptop sleeps, a NAT or a
// proxy forgets the connection, the network changes. A read then waits until
// the operating system notices, which can take many minutes, and the clean end
// the server gives a stream at its cap never arrives either. The server writes
// a keepalive comment into every quiet stream, so a connection that delivers
// nothing for several keepalives is dead. The watchdog aborts it, and the
// client's own handling of a dropped connection reconnects.

/**
 * How long a connection may deliver nothing, not even a keepalive comment,
 * before the watchdog gives it up: three times the server's 15 s keepalive.
 *
 * - The change stream writes `: keepalive` after 15 s without a frame
 *   (`_KEEPALIVE_S` in `cloud_agent/api/changes.py`).
 * - The terminal relay (`cloud_agent/api/workspace.py`) passes on the sandbox
 *   manager's keepalive, written after 15 s without output
 *   (`TERMINAL_STREAM_WAIT_S` in `cloud_agent_host/manager_api/terminals.py`).
 * - A job stream writes its keepalive (`_KEEPALIVE_S` in
 *   `cloud_agent/api/threads.py`) at its first read 15 s after its last frame,
 *   and reads at least every 15 s (`_IDLE_READ_S`), so two of its frames can
 *   be up to 30 s apart.
 *
 * Raise this if any of those intervals grows.
 */
export const STREAM_IDLE_TIMEOUT_MS = 45_000;

/** Why the watchdog ended a connection: nothing arrived for too long. */
export class StreamIdleError extends Error {
  constructor() {
    super(`The stream delivered nothing for ${STREAM_IDLE_TIMEOUT_MS / 1_000} seconds.`);
    this.name = 'StreamIdleError';
  }
}

/** One connection of a stream, watched for silence. */
export interface WatchedConnection {
  /**
   * The request's signal. It aborts with the caller's reason when the caller's
   * signal does, and with a `StreamIdleError` when the watchdog gives the
   * connection up.
   */
  readonly signal: AbortSignal;
  /**
   * `reader.read()`, watched. The first read starts the watchdog, and each
   * chunk restarts its clock. A read the watchdog ended rejects with its
   * `StreamIdleError`, whatever error the browser gives. The watchdog stops
   * when a read ends the stream or fails.
   */
  read(
    reader: ReadableStreamDefaultReader<Uint8Array>,
  ): Promise<ReadableStreamReadResult<Uint8Array>>;
  /** Stop the watchdog and let go of the caller's signal. */
  close(): void;
}

/**
 * The signal and watchdog for one connection. Its signal follows `caller`
 * until `close()`. Call `close()` on every way out of the connection.
 */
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
  // Each check compares the time since the last chunk with the limit; the timer
  // firing proves nothing by itself. In a throttled background tab a timer can
  // run long after it was due, after chunks did arrive. While chunks keep
  // coming, the next check is set for when the limit would next pass. The
  // clock is monotonic, so a change to the wall clock moves nothing.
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
