// The watchdog on each connection of the owner's long-lived streams
// (`streamWatchdog.ts`). A connection that delivers nothing, not even a
// keepalive comment, for `STREAM_IDLE_TIMEOUT_MS` is aborted, and its client
// handles that as it handles any dropped connection. The caller's own abort
// still ends a stream quietly, and no timer outlives the connection it watched.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { CHANGES_RECONNECT_MIN_MS, streamAgentChanges } from './agentChanges';
import { streamAgentJob } from './agents/events';
import { streamAgentTerminal } from './agents/terminals';
import * as client from './client';
import { drawReconnectsAt } from './reconnectTestSupport';
import { STREAM_IDLE_TIMEOUT_MS, StreamIdleError, watchConnection } from './streamWatchdog';

const HELLO = 'event: hello\ndata: {"live":true}\n\n';
const KEEPALIVE = ': keepalive\n\n';

/** One request a client made, whose body the test writes and never ends by itself. */
interface Connection {
  path: string;
  signal: AbortSignal;
  send(text: string): void;
  end(): void;
}

let connections: Connection[];
let heldMs: number;

beforeEach(() => {
  vi.useFakeTimers();
  connections = [];
  heldMs = 0;
  const encoder = new TextEncoder();
  vi.spyOn(client, 'fetchWithAuth').mockImplementation(async (_base, path, init) => {
    const signal = init?.signal;
    if (!signal) throw new Error('A stream request carries a signal');
    signal.throwIfAborted();
    let body!: ReadableStreamDefaultController<Uint8Array>;
    const response = new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          body = controller;
        },
      }),
      { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
    );
    // As in a browser, aborting the request fails its body with the reason.
    signal.addEventListener('abort', () => body.error(signal.reason), { once: true });
    connections.push({
      path,
      signal,
      send: (text) => body.enqueue(encoder.encode(text)),
      end: () => body.close(),
    });
    return response;
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

/**
 * Move the clock on by `ms` without running any timer, as in a throttled
 * background tab: a timer that falls due meanwhile runs late, at the next
 * advance.
 */
function holdTimers(ms: number): void {
  if (heldMs === 0) {
    const fakeNow = performance.now.bind(performance);
    vi.spyOn(performance, 'now').mockImplementation(() => fakeNow() + heldMs);
  }
  heldMs += ms;
}

describe('watchConnection', () => {
  it("follows the caller's signal until it is closed", () => {
    const caller = new AbortController();
    const open = watchConnection(caller.signal);
    const closed = watchConnection(caller.signal);
    closed.close();

    caller.abort('left the page');

    expect(open.signal.reason).toBe('left the page');
    expect(closed.signal.aborted).toBe(false);
    open.close();
  });

  it('starts aborted when its caller already has', () => {
    const caller = new AbortController();
    caller.abort();

    const connection = watchConnection(caller.signal);

    expect(connection.signal.reason).toBe(caller.signal.reason);
    connection.close();
  });
});

function watchChanges() {
  const controller = new AbortController();
  const opts = {
    signal: controller.signal,
    onSync: vi.fn(),
    onJob: vi.fn(),
    onThread: vi.fn(),
    onHint: vi.fn(),
    onDisconnect: vi.fn(),
  };
  return { controller, opts, done: streamAgentChanges(opts) };
}

describe('the change stream', () => {
  it('gives up a quiet connection, reports the drop once and reconnects', async () => {
    // The first wait after a drop: half of its ceiling.
    drawReconnectsAt(0);
    const { controller, opts, done } = watchChanges();
    await vi.advanceTimersByTimeAsync(0);
    connections[0].send(HELLO);

    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS - 1);
    expect(connections[0].signal.aborted).toBe(false);
    expect(opts.onDisconnect).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(connections[0].signal.reason).toBeInstanceOf(StreamIdleError);
    expect(opts.onDisconnect).toHaveBeenCalledOnce();
    // The wait before reconnecting: the watchdog went with its connection.
    expect(vi.getTimerCount()).toBe(1);

    await vi.advanceTimersByTimeAsync(CHANGES_RECONNECT_MIN_MS / 2);
    expect(connections).toHaveLength(2);
    connections[1].send(HELLO);
    await vi.advanceTimersByTimeAsync(0);
    // The new connection's hello has the tab read its lists again.
    expect(opts.onSync).toHaveBeenCalledTimes(2);
    expect(opts.onDisconnect).toHaveBeenCalledOnce();

    controller.abort();
    await expect(done).resolves.toBe('aborted');
    expect(vi.getTimerCount()).toBe(0);
  });

  it('counts every chunk, keepalive comments and parts of frames included', async () => {
    const { controller, opts, done } = watchChanges();
    await vi.advanceTimersByTimeAsync(0);
    connections[0].send(HELLO);

    // Each arrives a moment before the watchdog would give up.
    for (const chunk of [KEEPALIVE, 'event: thread\ndata: {"id":', '"athr_1","revision":2}\n\n']) {
      await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS - 1);
      connections[0].send(chunk);
    }
    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS - 1);
    expect(opts.onThread).toHaveBeenCalledWith({ id: 'athr_1', revision: 2 });
    expect(opts.onDisconnect).not.toHaveBeenCalled();
    expect(connections).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(opts.onDisconnect).toHaveBeenCalledOnce();

    controller.abort();
    await expect(done).resolves.toBe('aborted');
  });

  it('keeps a connection with steady keepalives until the server ends it', async () => {
    const { controller, opts, done } = watchChanges();
    await vi.advanceTimersByTimeAsync(0);
    connections[0].send(HELLO);

    // The server's 15-minute cap, with a keepalive every 15 s.
    for (let sent = 0; sent < 60; sent += 1) {
      await vi.advanceTimersByTimeAsync(15_000);
      connections[0].send(KEEPALIVE);
    }
    expect(opts.onDisconnect).not.toHaveBeenCalled();
    expect(connections).toHaveLength(1);

    // The cap ends the stream cleanly. The tab reconnects, and the wait for
    // that is the only timer left.
    connections[0].end();
    await vi.advanceTimersByTimeAsync(0);
    expect(opts.onDisconnect).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(1);

    controller.abort();
    await expect(done).resolves.toBe('aborted');
    expect(vi.getTimerCount()).toBe(0);
  });

  it('is not tripped by a late timer when chunks arrived meanwhile', async () => {
    const { controller, opts, done } = watchChanges();
    await vi.advanceTimersByTimeAsync(0);
    connections[0].send(HELLO);
    await vi.advanceTimersByTimeAsync(30_000);

    // 20 s pass with no timer running, so the watchdog's timer, due 45 s after
    // the hello, runs 20 s late. A keepalive arrived 50 s after the hello.
    holdTimers(20_000);
    connections[0].send(KEEPALIVE);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(opts.onDisconnect).not.toHaveBeenCalled();

    // The watchdog gives up 45 s after that keepalive instead.
    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS - 15_000 - 1);
    expect(opts.onDisconnect).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(opts.onDisconnect).toHaveBeenCalledOnce();

    controller.abort();
    await expect(done).resolves.toBe('aborted');
  });

  it('ends quietly when its caller aborts, leaving no timer', async () => {
    const { controller, opts, done } = watchChanges();
    await vi.advanceTimersByTimeAsync(0);
    connections[0].send(HELLO);
    await vi.advanceTimersByTimeAsync(20_000);

    controller.abort();

    await expect(done).resolves.toBe('aborted');
    // The request ended with the caller's reason, not the watchdog's.
    expect(connections[0].signal.reason).toBe(controller.signal.reason);
    expect(opts.onDisconnect).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS);
    expect(connections).toHaveLength(1);
  });
});

function eventFrame(id: number): string {
  const data = JSON.stringify({
    id,
    attempt_id: 1,
    seq: id,
    event_type: 'message',
    payload: {},
    created_at: null,
  });
  return `id: ${id}\nevent: message\ndata: ${data}\n\n`;
}

describe("a turn's event stream", () => {
  it('gives up a quiet connection, reports it and resumes after the last event', async () => {
    // The first wait after a drop: half of its 100 ms ceiling.
    drawReconnectsAt(0);
    const controller = new AbortController();
    const onEvent = vi.fn();
    const onError = vi.fn();
    const done = streamAgentJob('ajob_1', {
      signal: controller.signal,
      lastEventId: 4,
      onEvent,
      onError,
    });
    await vi.advanceTimersByTimeAsync(0);
    connections[0].send(eventFrame(5));

    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS - 1);
    expect(onError).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(onError).toHaveBeenCalledOnce();
    expect(onError.mock.calls[0][0]).toBeInstanceOf(StreamIdleError);
    expect(vi.getTimerCount()).toBe(1);

    await vi.advanceTimersByTimeAsync(50);
    expect(connections.map((connection) => connection.path)).toEqual([
      '/v1/agent/jobs/ajob_1/stream?after=4',
      '/v1/agent/jobs/ajob_1/stream?after=5',
    ]);
    expect(onEvent.mock.calls.map(([event]) => event.id)).toEqual([5]);

    controller.abort();
    await expect(done).resolves.toBeUndefined();
    expect(onError).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('keeps a connection whose keepalives come as far apart as a job stream writes them', async () => {
    const controller = new AbortController();
    const onError = vi.fn();
    const done = streamAgentJob('ajob_1', { signal: controller.signal, onEvent: vi.fn(), onError });
    await vi.advanceTimersByTimeAsync(0);

    // Due 15 s after the last frame, but written at a read, and reads are up
    // to 15 s apart: 30 s at most between two keepalives.
    for (let sent = 0; sent < 30; sent += 1) {
      await vi.advanceTimersByTimeAsync(30_000);
      connections[0].send(KEEPALIVE);
    }
    expect(connections).toHaveLength(1);

    controller.abort();
    await expect(done).resolves.toBeUndefined();
    expect(onError).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("a terminal's stream", () => {
  it('gives up a quiet connection and resumes after the last output', async () => {
    const controller = new AbortController();
    const onOutput = vi.fn();
    const done = streamAgentTerminal('ajob_1', 'term_1', {
      after: 7,
      signal: controller.signal,
      onAttached: vi.fn(),
      onOutput,
      onReset: vi.fn(),
      onExit: vi.fn(),
    });
    await vi.advanceTimersByTimeAsync(0);
    connections[0].send('event: output\ndata: {"seq":8,"data":"YQ=="}\n\n');
    await vi.advanceTimersByTimeAsync(15_000);
    connections[0].send(KEEPALIVE);

    // 45 s after the keepalive, not after the output.
    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS - 1);
    expect(connections).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(connections[0].signal.reason).toBeInstanceOf(StreamIdleError);
    // The wait before reconnecting, at its shortest after output.
    expect(vi.getTimerCount()).toBe(1);
    await vi.advanceTimersByTimeAsync(100);
    expect(connections.map((connection) => connection.path)).toEqual([
      '/v1/agent/jobs/ajob_1/terminals/term_1/stream?after=7',
      '/v1/agent/jobs/ajob_1/terminals/term_1/stream?after=8',
    ]);

    controller.abort();
    await expect(done).resolves.toBeUndefined();
    expect(onOutput).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(0);
  });
});
