import type { AgentAttemptTrajectoryApi, AgentJobApi } from '@/lib/api/agents';
import type { AttemptHead, AttemptLog, Span, ToldSpan } from '@/lib/api/agents/spans';

import { attemptHead } from './agentJobs';

/** A span that ended, timed as the agent's output was read, with nothing else known about it. */
export function span(no: number, kind: Span['kind'], fields: Partial<Span> = {}): Span {
  return {
    no,
    kind,
    name: null,
    parent: 0,
    agent: null,
    state: 'done',
    started_at: null,
    duration_ms: null,
    clock: 'read',
    facts: {},
    ...fields,
  };
}

/** The attempt's own span, after an observer saw all its processes unless `facts` say otherwise. */
export function observed(facts: Span['facts'] = {}): Span {
  return span(0, 'attempt', {
    state: 'open',
    facts: {
      process_observer: 'kata-guest-ebpf-v1',
      process_observation_complete: true,
      ...facts,
    },
  });
}

/** An attempt's trajectory, by default from before anything happened in it. */
export function attemptTrajectory(
  attemptId = 1,
  fields: Partial<AgentAttemptTrajectoryApi> = {},
): AgentAttemptTrajectoryApi {
  return {
    ...attemptHead(attemptId),
    spans: [],
    spans_cut: false,
    ...fields,
  };
}

type Said = Omit<Partial<ToldSpan>, 'no'>;

/** A span as a test writes it. Its number is its place in its log. */
export type Told = Said & Pick<ToldSpan, 'kind'>;

/** A span of an attempt's log that ended, with its contents. */
export function told(kind: ToldSpan['kind'], fields: Said = {}): Told {
  return { kind, ...fields };
}

export const text = (output: string, fields: Said = {}) => told('text', { output, ...fields });
export const thinking = (output: string, fields: Said = {}) =>
  told('thinking', { output, ...fields });
export const ownerMessage = (input: string, fields: Said = {}) =>
  told('message', { input, ...fields });
export const happened = (name: string, data: ToldSpan['data'] = {}, fields: Said = {}) =>
  told('event', { name, data, ...fields });
export const call = (name: string, input: unknown, output: unknown, fields: Said = {}) =>
  told('tool', { name, input, output, ...fields });

/** An answer of the model that is span `no` of its log, followed by what it wrote and called. */
export const answer = (no: number, parts: Told[], facts: ToldSpan['facts'] = {}) => [
  told('answer', { facts: { response_id: `msg_${no}`, ...facts } }),
  ...parts.map((part) => ({ parent: no, ...part })),
];

/** An attempt that is over, with `spans` numbered from 1, or from 0 where the first is its own. */
export function attemptLog(
  spans: readonly Told[] = [],
  fields: Partial<AttemptLog> = {},
): AttemptLog {
  const from = spans[0]?.kind === 'attempt' ? 0 : 1;
  return {
    ...attemptHead(fields.attempt_id ?? 1),
    job_id: 'ajob_1',
    turn_no: 1,
    seq: spans.length,
    spans: spans.map(({ kind, ...said }, index) => ({
      ...span(index + from, kind),
      input: null,
      output: null,
      data: {},
      ...said,
    })),
    ...fields,
  };
}

/** The log of the turn's current attempt, which did `spans`. */
export function turnLog(
  job: Pick<AgentJobApi, 'id' | 'turn_no' | 'state' | 'current_attempt_id'>,
  spans: readonly Told[] = [],
  fields: Partial<AttemptLog> = {},
): AttemptLog {
  return attemptLog(spans, {
    attempt_id: job.current_attempt_id ?? 1,
    job_id: job.id,
    turn_no: job.turn_no,
    status: job.state === 'running' ? 'running' : 'finished',
    ...fields,
  });
}

/** How an attempt stands, as a turn's stream tells it: without its log, and without its turn. */
export function headOf(log: AttemptLog): AttemptHead {
  const { job_id: _job, turn_no: _turn, seq: _seq, spans: _spans, ...head } = log;
  return head;
}
