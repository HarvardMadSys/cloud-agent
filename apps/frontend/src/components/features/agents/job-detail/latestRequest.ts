// The latest request of the conversation's own agent, read from the trajectory the page already
// holds. The server reads it by the same rule for the Context tab
// (`storage/_sql/context_steps.py`). A window is only ever one an agent reported.

import type { AgentJobApi } from '@/lib/api/agents';
import { asRecord } from '@/lib/record';
import type { AttemptLog, ToldSpan, Trajectory } from '@/lib/api/agents/spans';
import { endOf } from '@/lib/trajectory/spans';
import { areWhole } from '@/lib/trajectory/trajectory';

interface MeasuredTools {
  count: number;
  /** Estimated from characters. */
  tokens: number;
}

export interface LatestRequest {
  /** The request's whole input, cache reads and writes included; null when not reported. */
  tokens: number | null;
  window: number | null;
  /** The window was reported by an earlier run on the same agent and model. */
  windowFromEarlierRun: boolean;
  /** The agent compacted the conversation after this request. */
  compactedAfter: boolean;
  /** The tool schemas this request's attempt sent; null when nothing measured them. */
  tools: MeasuredTools | null;
}

function count(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null;
}

/** Whether `span` answers a request whose size is known. */
const isSized = ({ kind, agent, facts }: ToldSpan) =>
  kind === 'answer' && agent === null && facts.prompt_tokens !== undefined;

/** Whether `span` is an answer that is over. One that was cut before its size was told is none. */
const isWhole = ({ kind, agent, state }: ToldSpan) =>
  kind === 'answer' && agent === null && state === 'done';

/** The newest answer that `counts`, and where its attempt is among `attempts`. */
function newestAnswer(attempts: readonly AttemptLog[], counts: (span: ToldSpan) => boolean) {
  const at = attempts.findLastIndex(({ spans }) => spans.some(counts));
  const answer = attempts[at]?.spans.findLast(counts);
  return answer && { at, answer };
}

const COMPACTIONS = new Set(['compaction_start', 'compact_boundary']);

/** Whether the conversation was compacted after `answer`, whose own request can be part of it. */
function compactedSince({ spans }: AttemptLog, answer: ToldSpan | undefined): boolean {
  const from = Date.parse(answer?.started_at ?? '');
  return spans.some(
    (span) =>
      COMPACTIONS.has(span.name ?? '') &&
      span.agent === null &&
      span.state === 'done' &&
      (!answer || span.no > answer.no || Date.parse(endOf(span) ?? '') > from),
  );
}

/** The tokens of a text from its counts, as the server estimates them (`chars_cjk_v1`). */
function estimate({ chars, ascii, cjk }: Record<string, unknown>): number | null {
  const [all, plain, wide] = [count(chars), count(ascii), count(cjk)];
  if (all === null || plain === null || wide === null) return null;
  return Math.ceil(plain / 4) + wide + Math.ceil(Math.max(0, all - plain - wide) / 2);
}

function measuredTools(prefix: unknown): MeasuredTools | null {
  const tools = asRecord(asRecord(prefix).tools);
  const tokens = estimate(tools);
  const offered = count(tools.count);
  return offered && tokens !== null ? { count: offered, tokens } : null;
}

/** The window that the attempt last reported: with an answer, or once for all of the attempt. */
function windowOf({ spans }: AttemptLog): number | null {
  const told = spans.findLast(({ agent, facts }) => agent === null && facts.context_window);
  return told?.facts.context_window ?? null;
}

/**
 * The tools that the attempt's own agent was offered: those of the first prefix with any. Later
 * ones are a delegated agent's (`main_prefix` on the server).
 */
function toolsOf({ spans }: AttemptLog): MeasuredTools | null {
  for (const { name, data } of spans) {
    const tools = name === 'request_prefix' ? measuredTools(data.prefix) : null;
    if (tools) return tools;
  }
  return null;
}

export type RunRow = Pick<AgentJobApi, 'id' | 'runtime' | 'model'>;

/** The agent and model an attempt ran, or null when either is unknown. */
function ranOn(attempt: AttemptLog, jobs: readonly RunRow[]): string | null {
  const row = jobs.find((job) => job.id === attempt.job_id);
  const reported = attempt.spans.find(({ kind }) => kind === 'attempt')?.facts.model;
  const model = reported || row?.model;
  return row?.runtime && model ? JSON.stringify([row.runtime, model]) : null;
}

/** The window that the newest of the `earlier` attempts on the same agent and model reported. */
function earlierWindow(
  attempt: AttemptLog,
  earlier: readonly AttemptLog[],
  jobs: readonly RunRow[],
): number | null {
  const wanted = ranOn(attempt, jobs);
  if (wanted === null) return null;
  const same = earlier.findLast((run) => windowOf(run) && ranOn(run, jobs) === wanted);
  return same ? windowOf(same) : null;
}

/**
 * The conversation's newest request of a known size, or its newest one if none has any, or null. An
 * attempt that has reported no window yet takes the one its agent last reported here for the same
 * model.
 */
export function readLatestRequest(
  trajectory: Trajectory,
  jobs: readonly RunRow[] = [],
): LatestRequest | null {
  const attempts = [...trajectory.values()].flat().sort((a, b) => a.attempt_id - b.attempt_id);
  const latest = newestAnswer(attempts, isSized) ?? newestAnswer(attempts, isWhole);
  // What an attempt whose records are missing asked for since is not known.
  if (!latest || !areWhole(attempts.slice(latest.at + 1))) return null;
  const { at, answer } = latest;
  const own = answer.facts.context_window || windowOf(attempts[at]);
  const window = own ?? earlierWindow(attempts[at], attempts.slice(0, at), jobs);
  return {
    tokens: answer.facts.prompt_tokens ?? null,
    window,
    windowFromEarlierRun: own === null && window !== null,
    compactedAfter:
      compactedSince(attempts[at], answer) ||
      attempts.slice(at + 1).some((attempt) => compactedSince(attempt, undefined)),
    tools: toolsOf(attempts[at]),
  };
}
