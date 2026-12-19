import { fetchWithAuth, jsonOrThrow } from '../client';
import { STREAM_IDLE_TIMEOUT_MS, watchConnection, type WatchedConnection } from '../streamWatchdog';
import { config } from '@/config/env';
import { APIError } from '@/lib/utils/errors';

const API_BASE = config.apiBase;

export interface AgentTerminalApi {
  id: string;
  shell: string;
  state: string;
  cwd: string;
  rows: number;
  cols: number;
  last_seq: number;
}

export interface AgentTerminalListApi {
  terminals: AgentTerminalApi[];
  /** Per-workspace creation limit advertised by the owning sandbox manager. */
  max_sessions: number;
  /** Maximum input bytes in one request, advertised by the owning sandbox manager. */
  max_input_bytes: number;
}

/** The PTY sessions that still belong to this workspace, and its sandbox manager's limits. */
export async function listAgentTerminals(jobId: string): Promise<AgentTerminalListApi> {
  const resp = await fetchWithAuth(
    API_BASE,
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/terminals`,
  );
  return jsonOrThrow<AgentTerminalListApi>(resp);
}

/** The end of one SSE frame. */
const FRAME_END = /\r?\n\r?\n/;

interface SseFrame {
  event: string;
  data: string;
}

/** One frame's event name and data; `null` for a comment, such as a keepalive. */
function parseFrame(frame: string): SseFrame | null {
  let event = '';
  const dataLines: string[] = [];
  for (const line of frame.split('\n')) {
    if (line.startsWith('event:')) event = line.slice(6).trim();
    if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart());
  }
  return event && dataLines.length > 0 ? { event, data: dataLines.join('\n') } : null;
}

/** Hand each whole frame in `buffer` to `dispatch`, and return what is left. */
function dispatchFrames(buffer: string, dispatch: (frame: string) => void): string {
  let rest = buffer;
  let boundary = FRAME_END.exec(rest);
  while (boundary) {
    dispatch(rest.slice(0, boundary.index));
    rest = rest.slice(boundary.index + boundary[0].length);
    boundary = FRAME_END.exec(rest);
  }
  return rest;
}

/** An opened terminal's stream, read past its `session` frame. */
export interface OpenedTerminalConnection {
  reader: ReadableStreamDefaultReader<Uint8Array>;
  decoder: TextDecoder;
  /** What arrived after the `session` frame, not yet dispatched. */
  buffered: string;
  /** Abort the request the stream answers. */
  abort(reason?: unknown): void;
}

/**
 * The stream a new terminal was opened with, until the pane that shows the
 * terminal takes it as its first connection.
 */
export interface OpenedTerminalStream {
  /** The connection, once: `null` once it was taken or released. */
  take(): OpenedTerminalConnection | null;
  /** Close the connection unless it was taken. Safe to call again. */
  release(): void;
}

export interface OpenedAgentTerminal {
  terminal: AgentTerminalApi;
  stream: OpenedTerminalStream;
}

/** Call `abort` with `signal`'s reason once it aborts. */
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

/**
 * An open answered with something other than the stream it promises. The
 * client words it itself (`SERVER_ERROR`), so a panel shows its own words for
 * a failed open rather than this diagnosis.
 */
function malformedOpen(diagnosis: string): APIError {
  return new APIError('SERVER_ERROR', diagnosis);
}

/** The shape the service gives a terminal's id. */
const TERMINAL_ID = /^term_[A-Za-z0-9_-]{1,80}$/;

/**
 * An open whose create made its terminal but whose attach failed, so the
 * terminal stays listed. It words as the create's error does; `terminalId`
 * names the terminal.
 */
export class TerminalAttachError extends APIError {
  constructor(
    cause: APIError,
    readonly terminalId: string,
  ) {
    super(cause.code, cause.message, cause.statusCode, cause.details);
    this.wording = cause.wording;
  }
}

/**
 * Throw the refusal or failure an open answered, as a create's is thrown. One
 * whose attach failed after its create also names the terminal it made.
 */
async function throwFailedOpen(resp: Response): Promise<never> {
  const made = resp.headers.get('X-Agent-Terminal-Id');
  try {
    // A refusal or a failure: this throws the error a create's would.
    return await jsonOrThrow<never>(resp);
  } catch (cause) {
    if (made && TERMINAL_ID.test(made) && cause instanceof APIError) {
      throw new TerminalAttachError(cause, made);
    }
    throw cause;
  }
}

/** The terminal a `session` frame names, or the malformed-open error. */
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
 * `reading`, or the malformed-open error once `ms` pass first. The read is
 * then abandoned: the caller aborts its request, which fails it.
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

/** Read an opened terminal's stream up to its `session` frame. */
async function readSession(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  decoder: TextDecoder,
): Promise<{ terminal: AgentTerminalApi; buffered: string }> {
  let buffer = '';
  for (;;) {
    const boundary = FRAME_END.exec(buffer);
    if (boundary) {
      const frame = parseFrame(buffer.slice(0, boundary.index));
      buffer = buffer.slice(boundary.index + boundary[0].length);
      if (frame?.event === 'session') {
        return { terminal: parseSession(frame.data), buffered: buffer };
      }
      if (frame) throw malformedOpen(`The terminal's stream began with "${frame.event}".`);
      continue;
    }
    const { done, value } = await reader.read();
    if (done) throw malformedOpen('The terminal stream ended before naming its terminal.');
    buffer += decoder.decode(value, { stream: true });
  }
}

/**
 * Start an isolated shell that shares the job's retained workspace, and its
 * output stream, in one request. With `signIn`, the terminal instead runs the
 * chat's agent CLI's own login as the chat's agent, for a chat on its owner's
 * own subscription.
 *
 * A refusal or a failure is thrown as the error a create answers; one whose
 * attach failed after its create is a `TerminalAttachError` naming the
 * terminal. A stream that names no terminal within the stream watchdog's
 * timeout is a failure too. The stream is handed to `streamAgentTerminal` as
 * `opened`; whoever holds it and does not pass it on must `release()` it.
 */
export async function openAgentTerminal(
  jobId: string,
  size: { rows: number; cols: number } = { rows: 24, cols: 80 },
  { signIn = false }: { signIn?: boolean } = {},
): Promise<OpenedAgentTerminal> {
  const request = new AbortController();
  const resp = await fetchWithAuth(
    API_BASE,
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/terminals/open`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify(signIn ? { ...size, sign_in: true } : size),
      signal: request.signal,
    },
  );
  // Nothing was sent before a refusal or a failure: it is an ordinary answer.
  if (!resp.ok) await throwFailedOpen(resp);
  if (!resp.body) throw malformedOpen('Terminal open response has no body');
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  try {
    // The service sends its `session` frame first and at once: an
    // intermediary that holds it back must not keep the click waiting.
    const { terminal, buffered } = await within(
      readSession(reader, decoder),
      STREAM_IDLE_TIMEOUT_MS,
    );
    const abort = (reason?: unknown) => request.abort(reason);
    return { terminal, stream: heldStream({ reader, decoder, buffered, abort }) };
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
      // Prefer not to split a UTF-8 character. A character has at most three
      // continuation bytes, so anything longer is not text and is cut as is.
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
 * Send keystrokes, including control sequences, to a running PTY.
 *
 * Text is sent as UTF-8. Bytes are sent as they are: xterm reports some mouse
 * events as binary that is not valid UTF-8.
 */
export async function writeAgentTerminalInput(
  jobId: string,
  terminalId: string,
  data: string | Uint8Array,
  maxInputBytes = MAX_TERMINAL_INPUT_BYTES,
): Promise<void> {
  // Four bytes can hold any UTF-8 character, so a smaller or malformed limit
  // cannot delimit a chunk safely; the control plane's own bound applies.
  const maximum =
    Number.isInteger(maxInputBytes) && maxInputBytes >= 4
      ? Math.min(maxInputBytes, MAX_TERMINAL_INPUT_BYTES)
      : MAX_TERMINAL_INPUT_BYTES;
  const encoded = typeof data === 'string' ? new TextEncoder().encode(data) : data;
  for (const chunk of byteChunks(encoded, maximum)) {
    const resp = await fetchWithAuth(API_BASE, `${terminalPath(jobId, terminalId)}/input`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ data: bytesToBase64(chunk) }),
    });
    if (!resp.ok) await jsonOrThrow(resp);
  }
}

/** Tell the remote PTY its rendered character dimensions. */
export async function resizeAgentTerminal(
  jobId: string,
  terminalId: string,
  rows: number,
  cols: number,
): Promise<void> {
  const resp = await fetchWithAuth(API_BASE, `${terminalPath(jobId, terminalId)}/resize`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rows, cols }),
  });
  if (!resp.ok) await jsonOrThrow(resp);
}

/** Kill a PTY and its process tree. */
export async function deleteAgentTerminal(jobId: string, terminalId: string): Promise<void> {
  const resp = await fetchWithAuth(API_BASE, terminalPath(jobId, terminalId), {
    method: 'DELETE',
  });
  if (!resp.ok) await jsonOrThrow(resp);
}

/**
 * Keep the sign-in just made in this chat's Terminal for the owner's other
 * chats, now rather than at the end of the chat's next turn. Whether it is
 * kept; the next turn's end still keeps a new sign-in this could not.
 */
export async function keepAgentSignIn(jobId: string): Promise<boolean> {
  const resp = await fetchWithAuth(
    API_BASE,
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/kept-sign-in`,
    { method: 'POST' },
  );
  return (await jsonOrThrow<{ kept: boolean }>(resp)).kept;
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
  reason: 'output_truncated';
}

/** Sent first on every connection: events up to `seq` predate this viewer. */
export interface AgentTerminalAttachedEvent {
  seq: number;
}

export interface StreamAgentTerminalOptions {
  after?: number;
  signal?: AbortSignal;
  /**
   * The stream `openAgentTerminal` opened the terminal with, read as the first
   * connection if it was not taken yet. Every later connection attaches with
   * `GET .../stream?after=`: reconnecting never opens another terminal.
   */
  opened?: OpenedTerminalStream;
  onOutput: (event: AgentTerminalOutputEvent) => void;
  onReset: (event: AgentTerminalResetEvent) => void;
  onExit: (event: AgentTerminalExitEvent) => void;
  /** Where the terminal's history ends: the first frame of every connection. */
  onAttached: (event: AgentTerminalAttachedEvent) => void;
}

/**
 * Read one connection until it ends or `ended()` holds, dispatching each
 * whole frame. Frames already buffered go first: an opened stream's can arrive
 * in the same chunk as its `session` frame.
 */
async function readFrames(
  connection: WatchedConnection,
  reader: ReadableStreamDefaultReader<Uint8Array>,
  decoder: TextDecoder,
  buffered: string,
  dispatch: (frame: string) => void,
  ended: () => boolean,
): Promise<void> {
  let buffer = buffered;
  for (;;) {
    buffer = dispatchFrames(buffer, dispatch);
    if (ended()) break;
    const { done, value } = await connection.read(reader);
    if (done) {
      buffer += decoder.decode();
      break;
    }
    buffer += decoder.decode(value, { stream: true });
  }
  if (buffer.trim()) dispatch(buffer);
}

/**
 * Stream PTY output over authenticated SSE.
 *
 * `after` is the last applied sequence, so callers can resume a dropped
 * connection without replaying terminal bytes into xterm twice. A connection
 * that goes quiet, not even a keepalive arriving, is given up and resumed the
 * same way (`streamWatchdog.ts`).
 */
export async function streamAgentTerminal(
  jobId: string,
  terminalId: string,
  options: StreamAgentTerminalOptions,
): Promise<void> {
  let cursor = Math.max(0, options.after ?? 0);
  let exited = false;
  let reconnectAttempts = 0;

  const dispatch = (raw: string): boolean => {
    const frame = parseFrame(raw);
    if (!frame) return false;
    const eventName = frame.event;
    try {
      const payload = JSON.parse(frame.data) as Record<string, unknown>;
      const seq = payload.seq;
      if (eventName === 'attached') {
        // Not a terminal event: it names where history ends and must not move
        // the resume cursor.
        if (typeof seq === 'number' && Number.isSafeInteger(seq) && seq >= 0) {
          options.onAttached({ seq });
        }
        return false;
      }
      if (typeof seq !== 'number' || !Number.isSafeInteger(seq) || seq <= cursor) return false;
      if (eventName === 'output' && typeof payload.data === 'string') {
        cursor = seq;
        reconnectAttempts = 0;
        options.onOutput(payload as unknown as AgentTerminalOutputEvent);
        return true;
      } else if (eventName === 'reset' && payload.reason === 'output_truncated') {
        cursor = seq;
        reconnectAttempts = 0;
        options.onReset(payload as unknown as AgentTerminalResetEvent);
        return true;
      } else if (eventName === 'exit' && typeof payload.exit_code === 'number') {
        cursor = seq;
        exited = true;
        reconnectAttempts = 0;
        options.onExit(payload as unknown as AgentTerminalExitEvent);
        return true;
      }
    } catch {
      // One malformed frame must not discard the rest of a live shell stream.
    }
    return false;
  };

  const reconnectDelay = (delayMs: number) =>
    new Promise<void>((resolve) => {
      if (options.signal?.aborted) {
        resolve();
        return;
      }
      const finish = () => {
        clearTimeout(timer);
        options.signal?.removeEventListener('abort', finish);
        resolve();
      };
      const timer = setTimeout(finish, delayMs);
      options.signal?.addEventListener('abort', finish, { once: true });
    });

  const waitToReconnect = async (): Promise<boolean> => {
    if (options.signal?.aborted) return false;
    const delayMs = Math.min(100 * 2 ** reconnectAttempts, 5_000);
    reconnectAttempts = Math.min(reconnectAttempts + 1, 6);
    await reconnectDelay(delayMs);
    return !options.signal?.aborted;
  };

  // Only the first connection can be the one the terminal was opened with.
  let opened = options.opened;
  while (!exited && !options.signal?.aborted) {
    let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    let reconnectable = true;
    const connection = watchConnection(options.signal);
    const handed = opened?.take();
    opened = undefined;
    try {
      let decoder: TextDecoder;
      let buffered = '';
      if (handed) {
        // The opened request ends with this connection, as a request made
        // with its signal would: on the caller's abort or the watchdog's.
        follow(connection.signal, handed.abort);
        reader = handed.reader;
        decoder = handed.decoder;
        buffered = handed.buffered;
      } else {
        const resp = await fetchWithAuth(
          API_BASE,
          `${terminalPath(jobId, terminalId)}/stream?after=${cursor}`,
          { headers: { Accept: 'text/event-stream' }, signal: connection.signal },
        );
        if (!resp.ok) {
          // A temporarily unavailable host or rate limit must not disable a
          // retained terminal. Resume from the same cursor after the backoff.
          reconnectable = resp.status === 429 || (resp.status >= 500 && resp.status < 600);
          await jsonOrThrow(resp);
          return;
        }
        if (!resp.body) {
          reconnectable = false;
          throw new Error('Terminal stream response has no body');
        }
        reader = resp.body.getReader();
        decoder = new TextDecoder();
      }
      await readFrames(connection, reader, decoder, buffered, dispatch, () => exited);
    } catch (cause) {
      if (options.signal?.aborted) return;
      if (!reconnectable) throw cause;
      // A dropped connection, or a quiet one its watchdog gave up (a
      // `StreamIdleError`), resumes from the cursor.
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
