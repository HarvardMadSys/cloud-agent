// What a page holds of a conversation's trajectory. Nothing here is changed in place: a turn, an
// attempt or a span that gained nothing stays the object it was, so that what was made of it can be
// kept with it.

import type {
  AttemptHead,
  AttemptLog,
  ToldSpan,
  Trajectory,
  TrajectoryRecord,
} from '@/lib/api/agents/spans';
import { sameValue } from '@/lib/record';

import { apply } from './apply';

export const NO_TRAJECTORY: Trajectory = new Map();
const NO_ATTEMPTS: readonly AttemptLog[] = [];
const NOTHING_TOLD: Pick<AttemptLog, 'seq' | 'spans'> = { seq: 0, spans: [] };

export function attemptsOf(trajectory: Trajectory, jobId: string): readonly AttemptLog[] {
  return trajectory.get(jobId) ?? NO_ATTEMPTS;
}

export function isOver({ status }: Pick<AttemptHead, 'status'>): boolean {
  return status !== 'running';
}

/** Whether what was done in the attempts can be read. Some of an earlier release's cannot yet. */
export function areWhole(attempts: readonly Pick<AttemptHead, 'whole'>[]): boolean {
  return attempts.every(({ whole }) => whole);
}

/** Whether the conversation did more than the page has: its last read failed, or left some out. */
export function isIncomplete(held: Trajectory, failed: boolean): boolean {
  return failed || ![...held.values()].every(areWhole);
}

/**
 * `held` with the attempts that were read, each as whichever of the two knows more of it: a stream
 * can be ahead of a read, and a read ahead of a stream. A read that has fewer spans has only the
 * first part of an attempt so far.
 */
export function withRead(held: Trajectory, read: Iterable<AttemptLog>): Trajectory {
  let next = held;
  for (const attempt of read) next = withAttempt(next, attempt, (known) => joined(known, attempt));
  return next;
}

/**
 * `held` with how an attempt of the turn stands, which is all there is of a new one. A log that is
 * not whole is made anew, with other places, so only a read brings it back.
 */
export function withHead(
  held: Trajectory,
  turn: { job_id: string; turn_no: number },
  head: AttemptHead,
): Trajectory {
  return withAttempt(held, { ...head, ...turn }, (known) => {
    const { seq, spans, whole } = known ?? { ...NOTHING_TOLD, whole: true };
    const isWhole = whole && head.whole;
    const log = isWhole ? { seq, spans } : NOTHING_TOLD;
    const next = { ...head, ...turn, ...log, whole: isWhole };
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
    const { attempt_id: id, seq, whole } = attempt;
    const news = records.filter((one) => whole && one.attempt_id === id && one.seq > seq);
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

/** Of two of which one is not whole, the later. A new log is made once the attempt is over. */
function laterLog(held: AttemptLog, read: AttemptLog): AttemptLog {
  const whole = held.whole ? held : read;
  if (isOver(whole)) return whole;
  return held.whole ? read : held;
}

function joined(held: AttemptLog | undefined, read: AttemptLog): AttemptLog {
  if (!held) return read;
  if (held.whole !== read.whole) return laterLog(held, read);
  const more = read.spans.length - held.spans.length;
  const ahead = read.seq > held.seq ? more >= 0 : read.seq === held.seq && more > 0;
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
