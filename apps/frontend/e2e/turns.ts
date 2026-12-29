// A turn as a spec writes it: the spans of its attempts, and the records that a running one gains.
import type { AttemptLog, ToldSpan, TrajectoryRecord } from '../src/lib/trajectory/spans';
import { attemptLog, happened, told } from '../src/test/trajectories';
import { ago } from './fixture';

export { call, happened, ownerMessage, text, thinking } from '../src/test/trajectories';

/** A span without its number, which is its place in the attempt. */
export type Part = ReturnType<typeof told>;
type Fields = Parameters<typeof told>[1];

/** When a span started, and how long it took where that is known, in seconds. */
export const at = (secondsAgo: number, took?: number) => ({
  started_at: ago(secondsAgo),
  duration_ms: took === undefined ? null : took * 1000,
});

/** One response of the model. The texts and calls after it are its own, up to the next one. */
export const answer = (facts: ToldSpan['facts'] = {}, fields: Fields = {}) =>
  told('answer', { facts, ...fields });

/** What a host records before the agent begins. The workspace took 2 seconds. */
export const setUp = (secondsAgo = 60) => [
  happened('started', {}, at(secondsAgo)),
  happened('workspace_preparing', {}, at(secondsAgo, 2)),
  happened('turn_started', {}, at(secondsAgo - 3)),
];

const OF_AN_ANSWER: readonly ToldSpan['kind'][] = ['text', 'thinking', 'tool'];

/**
 * An attempt of the turn `source`, with its spans numbered from 1. It is over, unless it is the one
 * that a running turn names (`service.mjs`).
 */
export function attempt(parts: readonly Part[] = [], fields: Partial<AttemptLog> = {}): AttemptLog {
  let parent = 0;
  const spans = parts.map((part, index) => {
    if (part.kind === 'answer') parent = index + 1;
    return OF_AN_ANSWER.includes(part.kind) ? { parent, ...part } : part;
  });
  return attemptLog(spans, { job_id: 'source', ...fields });
}

type Unplaced<R> = R extends TrajectoryRecord ? Omit<R, 'attempt_id' | 'seq'> : never;
/** A record without its place, which the fixture gives it. */
export type Saying = Unplaced<TrajectoryRecord>;
type Ending = Partial<Extract<Saying, { record: 'end' }>>;

/** The span `no` begins, just now unless the part says when. */
export const opens = (no: number, { started_at: at = ago(0), ...part }: Part): Saying => ({
  record: 'open',
  no,
  at,
  ...part,
});

/** The span `no` is told of once it is over. */
export const tells = (no: number, part: Part): Saying => opens(no, { state: 'done', ...part });

export const grows = (no: number, text: string): Saying => ({ record: 'grow', no, text });

/** `text` is all of the span's text so far, as OpenCode tells it. */
export const regrows = (no: number, text: string): Saying => ({
  record: 'grow',
  no,
  text,
  reset: true,
});

/** Something more is known of the span `no`. */
export const notes = (no: number, facts: ToldSpan['facts']): Saying => ({
  record: 'note',
  no,
  facts,
});

export const ends = (no: number, fields: Ending = {}): Saying => ({
  record: 'end',
  no,
  at: ago(0),
  ...fields,
});
