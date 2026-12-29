// What a page holds of a conversation's trajectory. Nothing here is changed in place: a turn, an
// attempt or a span that gained nothing stays the object it was, so that what was made of it can be
// kept with it.

import { sameValue } from '@/lib/record';

import { apply } from './apply';
import type { AttemptHead, AttemptLog, ToldSpan, TrajectoryRecord } from './spans';

/** Each turn's attempts, by the turn's job id, the oldest first. */
export type Trajectory = ReadonlyMap<string, readonly AttemptLog[]>;

export const NO_TRAJECTORY: Trajectory = new Map();
const NO_ATTEMPTS: readonly AttemptLog[] = [];

export function attemptsOf(trajectory: Trajectory, jobId: string): readonly AttemptLog[] {
  return trajectory.get(jobId) ?? NO_ATTEMPTS;
}

export function isOver({ status }: Pick<AttemptHead, 'status'>): boolean {
  return status !== 'running';
}

/**
 * `held` with the attempts that were read, each as whichever of the two knows more of it: a stream
 * can be ahead of a read, and a read ahead of a stream.
 */
export function withRead(held: Trajectory, read: Iterable<AttemptLog>): Trajectory {
  let next = held;
  for (const attempt of read) next = withAttempt(next, attempt, (known) => joined(known, attempt));
  return next;
}

/** `held` with how an attempt of the turn stands, which is all there is of a new one. */
export function withHead(
  held: Trajectory,
  turn: { job_id: string; turn_no: number },
  head: AttemptHead,
): Trajectory {
  return withAttempt(held, { ...head, ...turn }, (known) => {
    const next = { ...(known ?? { seq: 0, spans: [] }), ...head, ...turn };
    return known && sameValue(known, next) ? known : next;
  });
}

/** `held` with what an attempt's log gained. Records that it holds already change nothing. */
export function withRecords(
  held: Trajectory,
  jobId: string,
  records: readonly TrajectoryRecord[],
): Trajectory {
  let changed = false;
  const attempts = attemptsOf(held, jobId).map((attempt) => {
    const { attempt_id: id, seq } = attempt;
    const news = records.filter((record) => record.attempt_id === id && record.seq > seq);
    changed ||= news.length > 0;
    return news.length > 0 ? extended(attempt, news) : attempt;
  });
  return changed ? new Map(held).set(jobId, attempts) : held;
}

/** `held` without the turns that are not among `jobIds`. */
export function ofTurns(held: Trajectory, jobIds: ReadonlySet<string>): Trajectory {
  const kept = [...held].filter(([jobId]) => jobIds.has(jobId));
  return kept.length === held.size ? held : new Map(kept);
}

/**
 * The attempt after which the next read of the conversation begins. All up to it are over and are
 * here whole. The newest with records is read again even so: a stream can have broken off within
 * them, and what a sandbox measured can come after the attempt's end.
 */
export function readThrough(trajectory: Trajectory): number {
  const attempts = [...trajectory.values()].flat().sort((a, b) => a.attempt_id - b.attempt_id);
  let whole = 0;
  let before = 0;
  for (const attempt of attempts) {
    if (attempt.seq > 0) whole = before;
    if (!isOver(attempt)) break;
    before = attempt.attempt_id;
  }
  return whole;
}

/** The place in a turn's log after which its stream goes on, as the stream is asked for it. */
export function streamPlace(attempts: readonly AttemptLog[]): string {
  const newest = attempts.at(-1);
  return newest ? `${newest.attempt_id}.${newest.seq}` : '0.0';
}

function withAttempt(
  held: Trajectory,
  { job_id: jobId, attempt_id: id }: Pick<AttemptLog, 'job_id' | 'attempt_id'>,
  change: (known: AttemptLog | undefined) => AttemptLog,
): Trajectory {
  const attempts = attemptsOf(held, jobId);
  const known = attempts.find((attempt) => attempt.attempt_id === id);
  const next = change(known);
  if (next === known) return held;
  const others = attempts.filter((attempt) => attempt !== known);
  return new Map(held).set(
    jobId,
    [...others, next].sort((a, b) => a.attempt_id - b.attempt_id),
  );
}

function joined(held: AttemptLog | undefined, read: AttemptLog): AttemptLog {
  if (!held) return read;
  const ahead =
    read.seq > held.seq || (read.seq === held.seq && read.spans.length > held.spans.length);
  const { spans: _read, seq: _through, ...head } = isOver(held) && !isOver(read) ? held : read;
  const next: AttemptLog = {
    ...head,
    seq: ahead ? read.seq : held.seq,
    spans: ahead ? unchangedKept(held.spans, read.spans) : held.spans,
  };
  return sameValue(held, next) ? held : next;
}

function unchangedKept(held: readonly ToldSpan[], read: readonly ToldSpan[]): readonly ToldSpan[] {
  const known = new Map(held.map((span) => [span.no, span]));
  return read.map((span) => {
    const before = known.get(span.no);
    return before && sameValue(before, span) ? before : span;
  });
}

function extended(attempt: AttemptLog, records: readonly TrajectoryRecord[]): AttemptLog {
  const spans = new Map(attempt.spans.map((span) => [span.no, span]));
  for (const record of records) {
    const span = apply(spans.get(record.no), record);
    if (span) spans.set(record.no, span);
  }
  return { ...attempt, seq: records[records.length - 1].seq, spans: [...spans.values()] };
}
