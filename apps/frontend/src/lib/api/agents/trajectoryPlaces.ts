// Where the next read of a conversation's trajectory begins, and where a turn's stream goes on.

import type { AttemptLog, Trajectory } from './spans';

/**
 * The attempt after which the next read of the conversation begins. All up to it are over and are
 * here whole. The newest with records is read again even so: a stream can have broken off within
 * them, and what a sandbox measured can come after the attempt's end. One whose log is not whole
 * is read again until it is.
 */
export function readThrough(trajectory: Trajectory): number {
  const attempts = [...trajectory.values()].flat().sort((a, b) => a.attempt_id - b.attempt_id);
  let whole = 0;
  let before = 0;
  for (const attempt of attempts) {
    if (attempt.seq > 0) whole = before;
    if (attempt.status === 'running' || !attempt.whole) break;
    before = attempt.attempt_id;
  }
  return whole;
}

/**
 * The place in a turn's log after which its stream goes on, as the stream is asked for it: that of
 * the newest record here. An attempt without any can stand after one that is not here whole.
 */
export function streamPlace(attempts: readonly AttemptLog[]): string {
  const newest = attempts.findLast(({ seq }) => seq > 0);
  return newest ? `${newest.attempt_id}.${newest.seq}` : '0.0';
}
