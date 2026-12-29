// The server that a task page reads, for the tests of `useAgentJob`: its conversations are what a
// test puts here, every request is written down, and the test speaks through the open streams. The
// client itself is real. Import this module before the hook, and use fake timers.

import { act } from '@testing-library/react';
import { vi } from 'vitest';

import type { AgentJobApi, AgentThreadApi, AgentThreadMessageApi } from '@/lib/api/agents';
import { jsonResponse, recordFrame, turnFrame } from '@/lib/api/responseTestSupport';
import type { AttemptLog } from '@/lib/trajectory/spans';
import type { Trajectory } from '@/lib/trajectory/trajectory';
import { jobRow, threadFields } from './agentJobs';
import { deferred } from './deferred';
import { attemptLog, text } from './trajectories';

vi.mock('@/lib/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/client')>()),
  fetchWithAuth: (path: string, init?: RequestInit) => answer(path, init?.signal),
}));
vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentJobGit: vi.fn(),
  getAgentJobGitMetadata: vi.fn(async () => ({ available: false })),
}));

/** What a page asks for: a turn's row, its conversation, a page of what was done in it, a stream. */
type Part = 'row' | 'thread' | 'steps' | 'stream';

interface Asked {
  jobId: string;
  query: URLSearchParams;
  signal?: AbortSignal | null;
}

/** An answer's body, or the answer. */
type Answer = (asked: Asked) => unknown;

export interface TurnStream {
  jobId: string;
  /** The place it goes on after. */
  after: string;
  /** Sends frames. The page has them once `settle` is done. */
  send: (...frames: string[]) => void;
  /** Breaks the connection. */
  drop: () => void;
  isOpen: () => boolean;
}

/** What the server holds. A test may change it at any time. */
export const server = {
  jobs: [] as AgentJobApi[],
  messages: [] as AgentThreadMessageApi[],
  /** The logs of all attempts, oldest first. */
  attempts: [] as AttemptLog[],
  /** How many attempts a page of steps has. */
  pageSize: Infinity,
  /** The requests so far, such as `steps job-2 after=1`. */
  requests: [] as string[],
  streams: [] as TurnStream[],
};

let instead: Partial<Record<Part, Answer>> = {};
let once: { part: Part; answer?: Answer }[] = [];

/** Starts a test from a server with nothing on it. */
export function resetServer(): void {
  Object.assign(server, { jobs: [], messages: [], attempts: [], pageSize: Infinity });
  Object.assign(server, { requests: [], streams: [] });
  instead = {};
  once = [];
}

/** Answers every read of the turns and of what was done in them. */
export function serve(jobs: AgentJobApi[], attempts: AttemptLog[] = []): void {
  Object.assign(server, { jobs, attempts });
}

/** The requests for a part since the last `forgetAsked`, without its name. */
export function asked(part: Part): string[] {
  return server.requests.flatMap((request) =>
    request.startsWith(`${part} `) ? [request.slice(part.length + 1)] : [],
  );
}

export function forgetAsked(): void {
  server.requests = [];
}

/** From now on the part is answered so, or as usual again. */
export function answerWith(part: Part, answer?: Answer): void {
  instead[part] = answer;
}

/** The part's next request is answered so, or as usual, and the ones after it as before. */
export function answerOnce(part: Part, answer?: Answer): void {
  once.push({ part, answer });
}

/** The server's refusal. Without JSON it is the page of a gateway whose server is down. */
export const refusal =
  (status: number, { retryAfter, json = true }: { retryAfter?: number; json?: boolean } = {}) =>
  (): Response =>
    new Response(json ? JSON.stringify({ detail: `Refused with ${status}` }) : '<html>', {
      status,
      headers: {
        ...(json ? { 'Content-Type': 'application/json' } : {}),
        ...(retryAfter === undefined ? {} : { 'Retry-After': String(retryAfter) }),
      },
    });

export const unanswered: Answer = () => new Promise(() => undefined);

/** Holds the part's next request until `release`, which answers it as things stand then. */
export function hold(part: Part) {
  const released = deferred<Answer | undefined>();
  const held = { signal: undefined as AbortSignal | null | undefined };
  answerOnce(part, async (request) => {
    held.signal = request.signal;
    const answer = await released.promise;
    return (answer ?? usual[part])(request);
  });
  return {
    /** Whether the page has given it up. */
    isLeft: () => held.signal?.aborted === true,
    release: async (answer?: Answer) => {
      released.resolve(answer);
      await settle();
    },
  };
}

/** Lets what was answered or sent reach the page, and `ms` go by. */
export async function settle(ms = 0): Promise<void> {
  await act(() => vi.advanceTimersByTimeAsync(ms));
}

/** The stream that was opened last. */
export function lastStream(): TurnStream {
  return server.streams[server.streams.length - 1];
}

/** Sends frames over the stream opened last, and lets the page draw them. */
export async function tell(...frames: string[]): Promise<void> {
  lastStream().send(...frames);
  await settle();
}

/** The frame that says how an attempt stands. */
export function attemptFrame({ job_id: _job, turn_no: _turn, seq: _seq, ...log }: AttemptLog) {
  const { spans: _spans, ...head } = log;
  return `event: attempt\ndata: ${JSON.stringify(head)}\n\n`;
}

/** The record that a text was written whole. */
export function textFrame(attemptId: number, no: number, output: string, seq = no): string {
  const fields = { attempt_id: attemptId, no, output, text: undefined };
  return recordFrame(seq, { record: 'open', kind: 'text', state: 'done', ...fields });
}

/** The frame that says how a turn stands, by its row. */
export function rowFrame(row: AgentJobApi): string {
  const { state, current_attempt_id: current = null } = row;
  return turnFrame(state, { current_attempt_id: current });
}

const byAttempt = (a: AttemptLog, b: AttemptLog) => a.attempt_id - b.attempt_id;

/** Every text of the conversation that a page holds, in order. */
export function textsOf(trajectory: Trajectory): string[] {
  const logs = [...trajectory.values()].flat().sort(byAttempt);
  return logs.flatMap(({ spans }) => spans.flatMap(({ output }) => output ?? []));
}

/** The running first turn of a conversation. */
export function liveTurn(fields: Partial<AgentJobApi> = {}): AgentJobApi {
  return jobRow({
    id: 'live-job',
    thread_id: 'live-thread',
    turn_no: 1,
    revision: 1,
    state: 'running',
    conversation_state: 'running',
    current_attempt_id: 10,
    task_prompt: 'Fix it',
    title: 'Fix it',
    title_source: 'manual',
    runtime: 'codex',
    model: 'test',
    ...fields,
  });
}

export const ENDED = { state: 'succeeded', conversation_state: 'idle' } as const;

/** A turn of the conversation `thread` that is over, whose only attempt has the turn's number. */
export function endedTurn(turnNo: number, fields: Partial<AgentJobApi> = {}): AgentJobApi {
  return liveTurn({
    id: `job-${turnNo}`,
    thread_id: 'thread',
    turn_no: turnNo,
    current_attempt_id: turnNo,
    task_prompt: `Question ${turnNo}`,
    ...ENDED,
    ...fields,
  });
}

/** A turn of the conversation `thread` that is running. */
export function runningTurn(turnNo: number, fields: Partial<AgentJobApi> = {}): AgentJobApi {
  return endedTurn(turnNo, { state: 'running', conversation_state: 'running', ...fields });
}

/** A turn of the conversation `thread` that no attempt has claimed yet. */
export function waitingTurn(turnNo: number): AgentJobApi {
  return endedTurn(turnNo, {
    state: 'queued',
    conversation_state: 'queued',
    current_attempt_id: null,
  });
}

/** The log of the turn's current attempt, in which the agent wrote `texts`. */
export function logOf(
  job: AgentJobApi,
  texts: readonly string[],
  fields: Partial<AttemptLog> = {},
): AttemptLog {
  return attemptLog(
    texts.map((said) => text(said)),
    {
      attempt_id: job.current_attempt_id ?? undefined,
      job_id: job.id,
      turn_no: job.turn_no,
      status: job.state === 'running' ? 'running' : 'finished',
      ...fields,
    },
  );
}

const threadOf = (jobId: string) => server.jobs.find(({ id }) => id === jobId)?.thread_id;
const turnsOf = (threadId: string | undefined) =>
  server.jobs
    .filter((job) => threadId !== undefined && job.thread_id === threadId)
    .sort((a, b) => a.turn_no - b.turn_no);
const logsOf = (jobId: string) => server.attempts.filter((log) => log.job_id === jobId);

/** How the server answers a part. */
const usual: Record<Part, Answer> = {
  row: ({ jobId }) => server.jobs.find(({ id }) => id === jobId) ?? refusal(404)(),
  // Read on from where it was, a conversation has the last two turns of then and those since.
  thread: ({ jobId, query }) => {
    const threadId = threadOf(jobId);
    if (threadId === undefined) return refusal(404)();
    const turns = turnsOf(threadId);
    const { id: newest, turn_no: turnNo } = turns[turns.length - 1];
    const jobs = turns.filter((job) => job.turn_no >= Number(query.get('after') ?? 0));
    return {
      ...threadFields(threadId),
      jobs,
      messages: server.messages.filter(({ job_id: id }) => jobs.some((job) => job.id === id)),
      current_job_id: newest,
      next_cursor: null,
      sync_cursor: String(Math.max(1, turnNo - 1)),
    } satisfies AgentThreadApi;
  },
  steps: ({ jobId, query }) => {
    const threadId = threadOf(jobId);
    if (threadId === undefined) return refusal(404)();
    const after = Number(query.get('after') ?? 0);
    const before = Number.parseInt(query.get('before') ?? '', 10) || Infinity;
    const newestFirst = turnsOf(threadId)
      .flatMap(({ id }) => logsOf(id))
      .filter(({ attempt_id: id }) => id > after && id < before)
      .sort(byAttempt)
      .reverse();
    const attempts = newestFirst.slice(0, server.pageSize);
    const isLast = attempts.length === newestFirst.length;
    return { attempts, next: isLast ? null : `${attempts.at(-1)!.attempt_id}.0.0` };
  },
  stream: openStream,
};

/** As the server does, it says first how the turn's attempts stand, and then how the turn does. */
function openStream({ jobId, query, signal }: Asked): Response {
  const encoder = new TextEncoder();
  let isOpen = true;
  let body!: ReadableStreamDefaultController<Uint8Array>;
  const send = (...frames: string[]) => {
    if (isOpen) body.enqueue(encoder.encode(frames.join('')));
  };
  const fail = (cause: unknown) => {
    if (isOpen) body.error(cause);
    isOpen = false;
  };
  const stream = new ReadableStream<Uint8Array>({
    start: (controller) => {
      body = controller;
    },
    cancel: () => {
      isOpen = false;
    },
  });
  signal?.addEventListener('abort', () => fail(signal.reason), { once: true });
  server.streams.push({
    jobId,
    after: query.get('after') ?? '',
    send,
    drop: () => fail(new Error('The connection broke')),
    isOpen: () => isOpen,
  });
  const row = server.jobs.find(({ id }) => id === jobId);
  send(...logsOf(jobId).map(attemptFrame), ...(row ? [rowFrame(row)] : []));
  return new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } });
}

const PATH = /^\/v1\/agent\/jobs\/([^/?]+)(\/thread|\/thread\/trajectory|\/trajectory\/stream)?$/;
const PARTS: Record<string, Part> = {
  '/thread': 'thread',
  '/thread/trajectory': 'steps',
  '/trajectory/stream': 'stream',
};

async function answer(path: string, signal?: AbortSignal | null): Promise<Response> {
  const [address, search = ''] = path.split('?');
  const found = PATH.exec(address);
  if (!found) throw new Error(`This server has no ${path}`);
  const [, jobId, rest] = found;
  const part = rest === undefined ? 'row' : PARTS[rest];
  server.requests.push([part, jobId, search].filter(Boolean).join(' '));
  const index = once.findIndex((next) => next.part === part);
  const own = index < 0 ? instead[part] : once.splice(index, 1)[0].answer;
  const respond = own ?? usual[part];
  const left = new Promise<never>((_, reject) => {
    signal?.addEventListener('abort', () => reject(signal.reason), { once: true });
  });
  signal?.throwIfAborted();
  const said = await Promise.race([
    respond({ jobId, query: new URLSearchParams(search), signal }),
    left,
  ]);
  return said instanceof Response ? said : jsonResponse(said);
}
