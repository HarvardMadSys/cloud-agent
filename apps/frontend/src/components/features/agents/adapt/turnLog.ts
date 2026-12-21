// What a turn's own event log says: its transcript rows, its live status, its
// attempts and the sandbox it ran in. A running turn projects this again for
// every event it streams, so the projector keeps it between projections and
// reads only the events appended since.

import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';
import type { AgentEvent } from '../types';
import {
  liveStatusReader,
  type AgentLiveStatus,
  type LiveStage,
} from '../trajectory/agentLiveStatus';
import { extendsRecords } from './threadAdapter';
import { TranscriptFold } from './transcriptFold';

export interface TurnLog {
  /** Transcript rows, as `displayEvents` reads the log. */
  rows: AgentEvent[];
  liveStatus?: AgentLiveStatus;
  /** How far the live attempt has got, while the turn runs. */
  liveStage?: LiveStage;
  /** The attempts that wrote events, oldest first. */
  attemptIds: number[];
  supersededIds: ReadonlySet<number>;
  /** The current attempt's latest `started` milestone, which names its sandbox. */
  started?: AgentJobEventApi;
}

export type TurnLogProjector = (job: AgentJobApi, events: AgentJobEventApi[]) => TurnLog;

interface HeldLog {
  /** The turn, state and attempt the log was read for. */
  key: string;
  events: readonly AgentJobEventApi[];
  log: TurnLog;
  /** Read the events appended to the held ones; false when the log must be read whole. */
  append(events: readonly AgentJobEventApi[]): boolean;
}

/**
 * A projector that keeps one turn's log between projections.
 *
 * While the turn, its state and its attempt stay the same and the events
 * extend the ones read before, only the appended events are read, and an
 * unchanged projection is returned as it was. Anything else reads the log
 * whole: another turn, a new state or attempt, a reload that replaced events,
 * or an appended event that changes how an earlier one reads.
 */
export function createTurnLogProjector(): TurnLogProjector {
  let held: HeldLog | null = null;
  return (job, events) => {
    // `cancel_requested` is read when a call is folded, so a Stop pressed while the
    // job still runs must rebuild the fold.
    const key = `${job.id}\n${job.state}\n${job.current_attempt_id}\n${job.cancel_requested}`;
    if (held?.key === key && extendsRecords(events, held.events) && held.append(events)) {
      return held.log;
    }
    held = readLog(key, job, events);
    return held.log;
  };
}

/** One turn's log, read whole. */
export function readTurnLog(job: AgentJobApi, events: AgentJobEventApi[]): TurnLog {
  return readLog('', job, events).log;
}

function readLog(key: string, job: AgentJobApi, events: AgentJobEventApi[]): HeldLog {
  const fold = new TranscriptFold(job);
  const status = liveStatusReader(job);
  let superseded = new Set<number>();
  let started: AgentJobEventApi | undefined;
  let version = -1;
  const held: HeldLog = {
    key,
    events: [],
    log: { rows: [], attemptIds: [], supersededIds: superseded },
    append(next) {
      const added = next.slice(held.events.length);
      const projected = added.length > 0 ? fold.append(added) : [];
      if (!projected) return false;
      added.forEach((event, index) => {
        if (event.event_type === 'attempt_superseded' && !superseded.has(event.attempt_id)) {
          superseded = new Set(superseded).add(event.attempt_id);
        }
        if (
          event.event_type === 'lifecycle' &&
          event.payload?.phase === 'started' &&
          (job.current_attempt_id === null || event.attempt_id === job.current_attempt_id)
        ) {
          started = event;
        }
        if (status?.reads(event)) status.read(projected[index]);
      });
      held.events = next;
      if (added.length > 0) {
        held.log = {
          // The fold keeps writing its rows; the projection holds a copy.
          rows: fold.version === version ? held.log.rows : fold.rows.slice(),
          ...(status?.status() ? { liveStatus: status.status() } : {}),
          ...(status ? { liveStage: status.stage() } : {}),
          attemptIds: fold.attempts(),
          supersededIds: superseded,
          ...(started ? { started } : {}),
        };
        version = fold.version;
      }
      return true;
    },
  };
  // A new fold reads its first batch whole, so it never asks to start again.
  held.append(events);
  return held;
}
