// Opening a terminal in one round trip: `openAgentTerminal` reads the answer to
// `POST .../terminals/open` up to its `session` event, and `streamAgentTerminal`
// takes the rest as the terminal's first connection. Every connection after
// that one resumes with `GET .../stream?after=`, never with another open.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { openAgentTerminal, streamAgentTerminal, TerminalAttachError } from '../agents';
import * as client from '../client';
import { APIError } from '@/lib/utils/errors';
import { STREAM_IDLE_TIMEOUT_MS, StreamIdleError } from '../streamWatchdog';
import { contractErrors } from './contract';

const TERMINAL = {
  id: 'term_1',
  shell: '/bin/bash',
  state: 'running',
  cwd: '/workspace',
  rows: 30,
  cols: 100,
  last_seq: 0,
};
const SESSION = `event: session\ndata: ${JSON.stringify(TERMINAL)}\n\n`;
const ATTACHED = 'event: attached\ndata: {"seq":0}\n\n';
const KEEPALIVE = ': keepalive\n\n';
const REFUSAL = {
  detail: {
    error: {
      type: 'workspace_not_ready',
      message: 'The workspace is temporarily locked while the agent prepares or saves it.',
    },
  },
};
const UNAVAILABLE = {
  detail: {
    error: {
      type: 'workspace_unavailable',
      message: 'The live workspace is temporarily unavailable.',
    },
  },
};
const MADE_HEADER = 'X-Agent-Terminal-Id';
const MADE = { [MADE_HEADER]: 'term_7' };

function output(seq: number): string {
  return `event: output\ndata: {"seq":${seq},"data":"YQ=="}\n\n`;
}

function exit(seq: number): string {
  return `event: exit\ndata: {"seq":${seq},"exit_code":0}\n\n`;
}

/** One request the client made: an SSE answer the test writes, ended only by the test. */
interface Sent {
  method: string;
  path: string;
  init: RequestInit;
  signal: AbortSignal;
  send(text: string): void;
  end(): void;
}

let sent: Sent[];
/** What each answer starts with, in request order. */
let scripts: string[];

function requests(): string[] {
  return sent.map(({ method, path }) => `${method} ${path}`);
}

function handlers() {
  return { onAttached: vi.fn(), onOutput: vi.fn(), onReset: vi.fn(), onExit: vi.fn() };
}

beforeEach(() => {
  sent = [];
  scripts = [];
  const encoder = new TextEncoder();
  vi.spyOn(client, 'fetchWithAuth').mockImplementation(async (_base, path, init = {}) => {
    const signal = init.signal;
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
    const request: Sent = {
      method: init.method ?? 'GET',
      path,
      init,
      signal,
      send: (text) => body.enqueue(encoder.encode(text)),
      end: () => body.close(),
    };
    const script = scripts[sent.length];
    sent.push(request);
    if (script) request.send(script);
    return response;
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('openAgentTerminal', () => {
  it('opens a terminal and its stream in one request', async () => {
    scripts = [SESSION + ATTACHED + output(1)];

    const opened = await openAgentTerminal('job/1', { rows: 30, cols: 100 }, { signIn: true });

    expect(opened.terminal).toEqual(TERMINAL);
    expect(requests()).toEqual(['POST /v1/agent/jobs/job%2F1/terminals/open']);
    const { init, path } = sent[0];
    expect(init.headers).toEqual({
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
    });
    expect(JSON.parse(String(init.body))).toEqual({ rows: 30, cols: 100, sign_in: true });
    expect(contractErrors('POST', path, init.body)).toEqual([]);
    // What followed the session in its chunk is the stream's, handed over once.
    const connection = opened.stream.take();
    expect(connection?.buffered).toBe(ATTACHED + output(1));
    expect(opened.stream.take()).toBeNull();
    // Released after it was taken: the taker's to close, not this.
    opened.stream.release();
    expect(sent[0].signal.aborted).toBe(false);
    connection?.abort();
  });

  it('sends a plain terminal no sign-in field', async () => {
    scripts = [SESSION];

    await openAgentTerminal('job-1', { rows: 24, cols: 80 });

    expect(JSON.parse(String(sent[0].init.body))).toEqual({ rows: 24, cols: 80 });
  });

  it.each([
    ['a refusal before its create', 409, REFUSAL, {}, undefined],
    ['an attach that failed after its create', 503, UNAVAILABLE, MADE, 'term_7'],
    [
      'a failure naming no terminal id',
      503,
      UNAVAILABLE,
      { [MADE_HEADER]: '../term_7' },
      undefined,
    ],
  ])(
    'throws %s as a create throws it, and reads nothing',
    async (_case, status, body, headers, made) => {
      const answer = () =>
        new Response(JSON.stringify(body), {
          status,
          headers: { 'Content-Type': 'application/json', ...headers },
        });
      vi.mocked(client.fetchWithAuth).mockResolvedValueOnce(answer());
      const created = await client.jsonOrThrow(answer()).catch((cause: unknown) => cause);

      const opened = await openAgentTerminal('job-1').catch((cause: unknown) => cause);

      expect(opened).toBeInstanceOf(APIError);
      expect(created).toBeInstanceOf(APIError);
      const fields = (error: APIError) => [
        error.code,
        error.message,
        error.statusCode,
        error.details,
      ];
      expect(fields(opened as APIError)).toEqual(fields(created as APIError));
      expect((opened as APIError).code).toBe(body.detail.error.type);
      // Only an attach that failed after its create names the terminal it made.
      expect(opened instanceof TerminalAttachError).toBe(made !== undefined);
      expect((opened as Partial<TerminalAttachError>).terminalId).toBe(made);
      expect(client.fetchWithAuth).toHaveBeenCalledOnce();
    },
  );

  it.each([
    ['ends before naming its terminal', [KEEPALIVE], /ended before naming its terminal/],
    ['begins with another event', [ATTACHED + SESSION], /began with "attached"/],
    ['names its terminal unreadably', ['event: session\ndata: {"id":\n\n'], /could not be read/],
    ['names no terminal', ['event: session\ndata: null\n\n'], /named no terminal\./],
  ])('lets go of a stream that %s', async (_case, chunks, error) => {
    const opening = openAgentTerminal('job-1');
    await vi.waitFor(() => expect(sent).toHaveLength(1));
    for (const chunk of chunks) sent[0].send(chunk);
    if (chunks[0] === KEEPALIVE) sent[0].end();

    await expect(opening).rejects.toThrow(error);
    // Worded by the client, so a panel says its own words for a failed open.
    await expect(opening).rejects.toMatchObject({ code: 'SERVER_ERROR' });
    expect(sent[0].signal.aborted).toBe(true);
  });

  it('gives up an open whose stream names no terminal in time', async () => {
    vi.useFakeTimers();
    const opening = openAgentTerminal('job-1').catch((cause: unknown) => cause);
    await vi.advanceTimersByTimeAsync(0);
    // A comment is not the session: the deadline runs on.
    sent[0].send(KEEPALIVE);
    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS - 1);
    expect(sent[0].signal.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);

    const failed = await opening;
    expect(failed).toBeInstanceOf(APIError);
    expect(failed).toMatchObject({ code: 'SERVER_ERROR', message: /named no terminal in time/ });
    expect(sent[0].signal.aborted).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });

  it.each([
    ['names its terminal', SESSION],
    ['begins with another event', ATTACHED],
  ])('drops the session deadline once the stream %s', async (_case, script) => {
    vi.useFakeTimers();
    scripts = [script];

    await openAgentTerminal('job-1').catch(() => undefined);

    expect(vi.getTimerCount()).toBe(0);
  });

  it('closes a stream released before anyone took it', async () => {
    scripts = [SESSION];
    const opened = await openAgentTerminal('job-1');

    opened.stream.release();
    opened.stream.release();

    expect(sent[0].signal.aborted).toBe(true);
    expect(opened.stream.take()).toBeNull();
  });
});

describe('a terminal opened with its stream', () => {
  it('reads that stream first and reconnects with GET after its cursor, never opening again', async () => {
    scripts = [SESSION + ATTACHED + output(1) + output(2)];
    const opened = await openAgentTerminal('job-1');
    const events = handlers();

    const streaming = streamAgentTerminal('job-1', opened.terminal.id, {
      after: 0,
      opened: opened.stream,
      ...events,
    });
    await vi.waitFor(() => expect(events.onOutput).toHaveBeenCalledTimes(2));
    sent[0].send(output(3));
    await vi.waitFor(() => expect(events.onOutput).toHaveBeenCalledTimes(3));
    // The connection drops; the next one resumes the same terminal.
    sent[0].end();
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    sent[1].send(output(3) + output(4) + exit(5));
    await expect(streaming).resolves.toBeUndefined();

    expect(requests()).toEqual([
      'POST /v1/agent/jobs/job-1/terminals/open',
      'GET /v1/agent/jobs/job-1/terminals/term_1/stream?after=3',
    ]);
    expect(events.onAttached).toHaveBeenCalledWith({ seq: 0 });
    expect(events.onOutput.mock.calls.map(([event]) => event.seq)).toEqual([1, 2, 3, 4]);
    expect(events.onExit).toHaveBeenCalledWith({ seq: 5, exit_code: 0 });
  });

  it('attaches with GET from the start when its stream was released', async () => {
    scripts = [SESSION + ATTACHED + output(1)];
    const opened = await openAgentTerminal('job-1');
    opened.stream.release();
    const events = handlers();

    const streaming = streamAgentTerminal('job-1', 'term_1', {
      after: 0,
      opened: opened.stream,
      ...events,
    });
    await vi.waitFor(() => expect(sent).toHaveLength(2));
    sent[1].send(ATTACHED + output(1) + exit(2));
    await expect(streaming).resolves.toBeUndefined();

    expect(requests()).toEqual([
      'POST /v1/agent/jobs/job-1/terminals/open',
      'GET /v1/agent/jobs/job-1/terminals/term_1/stream?after=0',
    ]);
    expect(events.onOutput).toHaveBeenCalledOnce();
  });

  it("ends the opened request on the caller's abort", async () => {
    scripts = [SESSION + ATTACHED];
    const opened = await openAgentTerminal('job-1');
    const controller = new AbortController();
    const events = handlers();

    const streaming = streamAgentTerminal('job-1', 'term_1', {
      after: 0,
      opened: opened.stream,
      signal: controller.signal,
      ...events,
    });
    await vi.waitFor(() => expect(events.onAttached).toHaveBeenCalled());
    controller.abort();

    await expect(streaming).resolves.toBeUndefined();
    expect(sent[0].signal.aborted).toBe(true);
    expect(requests()).toEqual(['POST /v1/agent/jobs/job-1/terminals/open']);
  });

  it('gives up a quiet opened stream and resumes with GET after the last output', async () => {
    vi.useFakeTimers();
    scripts = [SESSION + ATTACHED + output(1)];
    const opened = await openAgentTerminal('job-1');
    const controller = new AbortController();
    const events = handlers();

    const streaming = streamAgentTerminal('job-1', 'term_1', {
      after: 0,
      opened: opened.stream,
      signal: controller.signal,
      ...events,
    });
    await vi.advanceTimersByTimeAsync(0);
    expect(events.onOutput).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(STREAM_IDLE_TIMEOUT_MS);
    expect(sent[0].signal.reason).toBeInstanceOf(StreamIdleError);
    await vi.advanceTimersByTimeAsync(100);

    expect(requests()).toEqual([
      'POST /v1/agent/jobs/job-1/terminals/open',
      'GET /v1/agent/jobs/job-1/terminals/term_1/stream?after=1',
    ]);
    controller.abort();
    await expect(streaming).resolves.toBeUndefined();
    expect(vi.getTimerCount()).toBe(0);
  });
});
