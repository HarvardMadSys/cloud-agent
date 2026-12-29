// The trajectory a task page keeps in step with its running turn. Records are held for a short
// window and committed together, so a burst of them costs one render.

import { startTransition, useEffect, useMemo, useRef, useState } from 'react';

import type { AttemptHead, AttemptLog, TrajectoryRecord } from '@/lib/trajectory/spans';
import {
  NO_TRAJECTORY,
  withHead,
  withRead,
  withRecords,
  type Trajectory,
} from '@/lib/trajectory/trajectory';

/** How long streamed records wait before they are committed. */
export const STREAM_BATCH_MS = 100;

export interface TrajectoryLog {
  /** Commits the records that wait, and gives all that is held. */
  now: () => Trajectory;
  /** Starts again from `held`. */
  start: (held: Trajectory) => void;
  /** Adds what was read. */
  read: (attempts: readonly AttemptLog[]) => void;
  /** Adds an attempt of the turn, or how one of them stands now. */
  head: (turn: { job_id: string; turn_no: number }, head: AttemptHead) => void;
  /** Adds one record of the turn, within the window. */
  record: (jobId: string, record: TrajectoryRecord) => void;
}

export function useTrajectoryLog(start: Trajectory = NO_TRAJECTORY): [Trajectory, TrajectoryLog] {
  const [trajectory, setTrajectory] = useState(start);
  const held = useRef(start);
  const waiting = useRef(new Map<string, TrajectoryRecord[]>());
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const log = useMemo((): TrajectoryLog => {
    const commit = (next: Trajectory) => {
      held.current = next;
      setTrajectory(next);
    };
    const now = () => {
      clearTimeout(timer.current);
      timer.current = undefined;
      if (waiting.current.size > 0) {
        let next = held.current;
        for (const [jobId, records] of waiting.current) next = withRecords(next, jobId, records);
        waiting.current.clear();
        commit(next);
      }
      return held.current;
    };
    return {
      now,
      start: (next) => {
        waiting.current.clear();
        commit(next);
      },
      read: (attempts) => commit(withRead(now(), attempts)),
      head: (turn, head) => commit(withHead(now(), turn, head)),
      record: (jobId, record) => {
        const records = waiting.current.get(jobId);
        if (records) records.push(record);
        else waiting.current.set(jobId, [record]);
        // The transcript is not urgent: input and the status pill stay responsive.
        timer.current ??= setTimeout(() => startTransition(() => void now()), STREAM_BATCH_MS);
      },
    };
  }, []);

  useEffect(() => () => clearTimeout(timer.current), []);
  return [trajectory, log];
}
