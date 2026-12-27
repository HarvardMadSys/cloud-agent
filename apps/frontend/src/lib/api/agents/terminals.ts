import { fetchWithAuth, jsonOrThrow } from '../client';
import type { ApiSchemas } from '../generated';
import { jsonRequest, requestJson, requestOk } from '../request';
import { pause, reconnectDelay, retryAfterMs } from '../reconnect';
import type { Sent } from '../sent';
import { splitFrames, type SseFrame } from '../sse';
import { STREAM_IDLE_TIMEOUT_MS, watchConnection, type WatchedConnection } from '../streamWatchdog';
import { APIError } from '@/lib/utils/errors';

export type AgentTerminalApi = Sent<ApiSchemas['AgentTerminalSessionResponse']>;

/** The profiling block comes only with a measured request, and the client does not read it. */
export type AgentTerminalListApi = Sent<
  Omit<ApiSchemas['AgentTerminalSessionListResponse'], 'profiling'>
>;

export async function listAgentTerminals(jobId: string): Promise<AgentTerminalListApi> {
  return requestJson(`/v1/agent/jobs/${encodeURIComponent(jobId)}/terminals`);
}

/** Read past its `session` frame. */
export interface OpenedTerminalConnection {
  reader: ReadableStreamDefaultReader<Uint8Array>;
  decoder: TextDecoder;
  /** What arrived with the `session` frame, not yet dispatched. */
  early: SseFrame[];
  buffered: string;
  abort(reason?: unknown): void;
}

/** Held until the pane that shows the terminal takes it as its first connection. */
export interface OpenedTerminalStream {
  /** Null once it was taken or released. */
  take(): OpenedTerminalConnection | null;
  /** Closes the connection unless it was taken; safe to call again. */
  release(): void;
}

export interface OpenedAgentTerminal {
  terminal: AgentTerminalApi;
  stream: OpenedTerminalStream;
}

function follow(signal: AbortSignal, abort: (reason?: unknown) => void): void {
  if (signal.aborted) abort(signal.reason);
  else signal.addEventListener('abort', () => abort(signal.reason), { once: true });
}

function heldStream(connection: OpenedTerminalConnection): OpenedTerminalStream {
  let held: OpenedTerminalConnection | null = connection;
  return {
    take() {
      const taken = held;
      held = null;
      return taken;
    },
    release() {
      if (!held) return;
      const { reader, abort } = held;
      held = null;
      abort();
      void reader.cancel().catch(() => {
        // An aborted body may already have errored.
      });
    },
  };
}

/** Coded `SERVER_ERROR` so that a panel shows its own words, not this diagnosis. */
function malformedOpen(diagnosis: string): APIError {
  return new APIError('SERVER_ERROR', diagnosis);
}

const TERMINAL_ID = /^term_[A-Za-z0-9_-]{1,80}$/;

/** The create made its terminal but its attach failed, so the terminal stays listed. */
export class TerminalAttachError extends APIError {
  constructor(
    cause: APIError,
    readonly terminalId: string,
  ) {
    super(cause.code, cause.message, cause.statusCode, cause.details);
    this.wording = cause.wording;
  }
}

async function throwFailedOpen(resp: Response): Promise<never> {
  const made = resp.headers.get('X-Agent-Terminal-Id');
  try {
    return await jsonOrThrow<never>(resp);
  } catch (cause) {
    if (made && TERMINAL_ID.test(made) && cause instanceof APIError) {
      throw new TerminalAttachError(cause, made);
    }
    throw cause;
  }
}

function parseSession(data: string): AgentTerminalApi {
  let session: unknown;
  try {
    session = JSON.parse(data);
  } catch {
    throw malformedOpen("The terminal stream's session could not be read.");
  }
  const id = (session as { id?: unknown } | null)?.id;
  if (typeof id !== 'string' || !id) throw malformedOpen('The terminal stream named no terminal.');
  return session as AgentTerminalApi;
}

/**
 * `reading`, or the malformed-open error once `ms` pass. The caller then aborts its request, which
 * fails the abandoned read.
 */
async function within<T>(reading: Promise<T>, ms: number): Promise<T> {
  let deadline: ReturnType<typeof setTimeout> | undefined;
  const stalled = new Promise<never>((_resolve, reject) => {
    deadline = setTimeout(
      () => reject(malformedOpen('The terminal stream named no terminal in time.')),
      ms,
    );
  });
  reading.catch(() => {
    // Abandoned once the deadline passes; the caller's abort fails it.
  });
  try {
    return await Promise.race([reading, stalled]);
  } finally {
    clearTimeout(deadline);
  }
}

async function readSession(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  decoder: TextDecoder,
): Promise<{ terminal: AgentTerminalApi; early: SseFrame[]; buffered: string }> {
  let buffer = '';
  for (;;) {
    const { frames, rest } = splitFrames(buffer);
    const [first, ...early] = frames;
    if (first?.event === 'session') {
      return { terminal: parseSession(first.data), early, buffered: rest };
    }
    if (first) throw malformedOpen(`The terminal's stream began with "${first.event}".`);
    buffer = rest;
    const { done, value } = await reader.read();
    if (done) throw malformedOpen('The terminal stream ended before naming its terminal.');
    buffer += decoder.decode(value, { stream: true });
  }
}

/**
 * Start a shell in the job's workspace and stream its output, in one request; with `signIn` it runs
 * the chat's agent CLI's own login. The stream goes to `streamAgentTerminal` as `opened`: whoever
 * holds it and does not pass it on must `release()` it.
 */
export async function openAgentTerminal(
  jobId: string,
  size: { rows: number; cols: number } = { rows: 24, cols: 80 },
  { signIn = false }: { signIn?: boolean } = {},
): Promise<OpenedAgentTerminal> {
  const request = new AbortController();
  const resp = await fetchWithAuth(`/v1/agent/jobs/${encodeURIComponent(jobId)}/terminals/open`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(signIn ? { ...size, sign_in: true } : size),
    signal: request.signal,
  });
  if (!resp.ok) await throwFailedOpen(resp);
  if (!resp.body) throw malformedOpen('Terminal open response has no body');
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  try {
    // An intermediary that holds back the first frame must not keep the click waiting.
    const { terminal, early, buffered } = await within(
      readSession(reader, decoder),
      STREAM_IDLE_TIMEOUT_MS,
    );
    const abort = (reason?: unknown) => request.abort(reason);
    return { terminal, stream: heldStream({ reader, decoder, early, buffered, abort }) };
  } catch (cause) {
    request.abort();
    void reader.cancel().catch(() => {
      // An aborted body may already have errored.
    });
    throw cause;
  }
}

function terminalPath(jobId: string, terminalId: string): string {
  return `/v1/agent/jobs/${encodeURIComponent(jobId)}/terminals/${encodeURIComponent(terminalId)}`;
}

const MAX_TERMINAL_INPUT_BYTES = 64 * 1024;

function bytesToBase64(bytes: Uint8Array): string {
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

function byteChunks(encoded: Uint8Array, maximum: number): Uint8Array[] {
  if (encoded.byteLength === 0) return [];
  const chunks: Uint8Array[] = [];
  let offset = 0;
  while (offset < encoded.byteLength) {
    let end = Math.min(offset + maximum, encoded.byteLength);
    if (end < encoded.byteLength) {
      // Prefer not to split a UTF-8 character, which has at most three continuation bytes; anything
      // longer is not text and is cut as is.
      let boundary = end;
      while (boundary > end - 4 && boundary > offset && (encoded[boundary] & 0xc0) === 0x80) {
        boundary -= 1;
      }
      if (boundary > offset && (encoded[boundary] & 0xc0) !== 0x80) end = boundary;
    }
    chunks.push(encoded.subarray(offset, end));
    offset = end;
  }
  return chunks;
}

/**
 * Text is sent as UTF-8, bytes as they are: xterm reports some mouse events as binary that is not
 * valid UTF-8.
 */
export async function writeAgentTerminalInput(
  jobId: string,
  terminalId: string,
  data: string | Uint8Array,
  maxInputBytes = MAX_TERMINAL_INPUT_BYTES,
): Promise<void> {
  // A limit under four bytes cannot hold every UTF-8 character; the control plane's own bound
  // applies.
  const maximum =
    Number.isInteger(maxInputBytes) && maxInputBytes >= 4
      ? Math.min(maxInputBytes, MAX_TERMINAL_INPUT_BYTES)
      : MAX_TERMINAL_INPUT_BYTES;
  const encoded = typeof data === 'string' ? new TextEncoder().encode(data) : data;
  for (const chunk of byteChunks(encoded, maximum)) {
    await requestOk(
      `${terminalPath(jobId, terminalId)}/input`,
      jsonRequest('POST', { data: bytesToBase64(chunk) }),
    );
  }
}

export async function resizeAgentTerminal(
  jobId: string,
  terminalId: string,
  rows: number,
  cols: number,
): Promise<void> {
  await requestOk(`${terminalPath(jobId, terminalId)}/resize`, jsonRequest('POST', { rows, cols }));
}

/** Kills its process tree too. Sent even by a page that is closing. */
export async function deleteAgentTerminal(jobId: string, terminalId: string): Promise<void> {
  await requestOk(terminalPath(jobId, terminalId), { method: 'DELETE', keepalive: true });
}

/**
 * Keep the sign-in just made for the owner's other chats now, not at the end of the next turn.
 * Resolves to whether it was kept.
 */
export async function keepAgentSignIn(jobId: string): Promise<boolean> {
  return (
    await requestJson<{ kept: boolean }>(
      `/v1/agent/jobs/${encodeURIComponent(jobId)}/kept-sign-in`,
      { method: 'POST' },
    )
  ).kept;
}

export interface AgentTerminalOutputEvent {
  seq: number;
  data: string;
}

export interface AgentTerminalExitEvent {
  seq: number;
  exit_code: number;
}

export interface AgentTerminalResetEvent {
  seq: number;
}

/** Events up to `seq` predate this viewer. */
export interface AgentTerminalAttachedEvent {
  seq: number;
}

export interface StreamAgentTerminalOptions {
  after?: number;
  signal?: AbortSignal;
  /**
   * Read as the first connection if it was not taken yet; later connections never open another
   * terminal.
   */
  opened?: OpenedTerminalStream;
  onOutput: (event: AgentTerminalOutputEvent) => void;
  onReset: (event: AgentTerminalResetEvent) => void;
  onExit: (event: AgentTerminalExitEvent) => void;
  onAttached: (event: AgentTerminalAttachedEvent) => void;
}

/** `early` frames go first: they can arrive in the same chunk as the `session` frame. */
async function readFrames(
  connection: WatchedConnection,
  { reader, decoder, early, buffered }: Omit<OpenedTerminalConnection, 'abort'>,
  dispatch: (frame: SseFrame) => void,
  ended: () => boolean,
): Promise<void> {
  let frames = early;
  let buffer = buffered;
  for (;;) {
    frames.forEach(dispatch);
    if (ended()) return;
    const { done, value } = await connection.read(reader);
    buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
    // The end of the stream ends its last frame too.
    ({ frames, rest: buffer } = splitFrames(done ? `${buffer}\n\n` : buffer));
    if (done) return frames.forEach(dispatch);
  }
}

/**
 * `after` is the last applied sequence, so that a reconnect does not write bytes into xterm twice.
 */
export async function streamAgentTerminal(
  jobId: string,
  terminalId: string,
  options: StreamAgentTerminalOptions,
): Promise<void> {
  let cursor = Math.max(0, options.after ?? 0);
  let exited = false;
  let reconnectAttempts = 0;
  // What the last refused connection asked to wait at least.
  let retryFloorMs = 0;

  const dispatch = ({ event, data }: SseFrame): void => {
    try {
      const payload = JSON.parse(data) as Record<string, unknown>;
      const seq = payload.seq;
      if (event === 'attached') {
        // It names where history ends and must not move the resume cursor.
        if (typeof seq === 'number' && Number.isSafeInteger(seq) && seq >= 0) {
          options.onAttached({ seq });
        }
        return;
      }
      if (typeof seq !== 'number' || !Number.isSafeInteger(seq) || seq <= cursor) return;
      if (event === 'output' && typeof payload.data === 'string') {
        cursor = seq;
        reconnectAttempts = 0;
        options.onOutput(payload as unknown as AgentTerminalOutputEvent);
      } else if (event === 'reset' && payload.reason === 'output_truncated') {
        cursor = seq;
        reconnectAttempts = 0;
        options.onReset(payload as unknown as AgentTerminalResetEvent);
      } else if (event === 'exit' && typeof payload.exit_code === 'number') {
        cursor = seq;
        exited = true;
        reconnectAttempts = 0;
        options.onExit(payload as unknown as AgentTerminalExitEvent);
      }
    } catch {
      // One malformed frame must not discard the rest of a live shell stream.
    }
  };

  const waitToReconnect = async (): Promise<boolean> => {
    if (options.signal?.aborted) return false;
    const delayMs = reconnectDelay(Math.min(100 * 2 ** reconnectAttempts, 5_000), retryFloorMs);
    retryFloorMs = 0;
    reconnectAttempts = Math.min(reconnectAttempts + 1, 6);
    await pause(delayMs, options.signal);
    return !options.signal?.aborted;
  };

  let opened = options.opened;
  while (!exited && !options.signal?.aborted) {
    let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    let reconnectable = true;
    const connection = watchConnection(options.signal);
    const handed = opened?.take();
    opened = undefined;
    try {
      let opening: Omit<OpenedTerminalConnection, 'abort'>;
      if (handed) {
        // The opened request ends with this connection, as one made with its signal would.
        follow(connection.signal, handed.abort);
        opening = handed;
        reader = handed.reader;
      } else {
        const resp = await fetchWithAuth(
          `${terminalPath(jobId, terminalId)}/stream?after=${cursor}`,
          { headers: { Accept: 'text/event-stream' }, signal: connection.signal },
        );
        if (!resp.ok) {
          // A temporarily unavailable host or a rate limit must not disable a retained terminal.
          reconnectable = resp.status === 429 || (resp.status >= 500 && resp.status < 600);
          retryFloorMs = retryAfterMs(resp);
          await jsonOrThrow(resp);
          return;
        }
        if (!resp.body) {
          reconnectable = false;
          throw new Error('Terminal stream response has no body');
        }
        reader = resp.body.getReader();
        opening = { reader, decoder: new TextDecoder(), early: [], buffered: '' };
      }
      await readFrames(connection, opening, dispatch, () => exited);
    } catch (cause) {
      if (options.signal?.aborted) return;
      if (!reconnectable) throw cause;
      if (cause instanceof Error && cause.name !== 'AbortError') {
        if (!(await waitToReconnect())) return;
        continue;
      }
      return;
    } finally {
      connection.close();
      if (reader) {
        try {
          await reader.cancel();
        } catch {
          // Abort and network failures may already have errored the body.
        }
        reader.releaseLock();
      }
    }

    if (!exited && !options.signal?.aborted && !(await waitToReconnect())) return;
  }
}
