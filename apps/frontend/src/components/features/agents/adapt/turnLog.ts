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
  rows: AgentEvent[];
  liveStatus?: AgentLiveStatus;
  /** How far the live attempt has got, while the turn runs. */
  liveStage?: LiveStage;
  attemptIds: number[];
  supersededIds: ReadonlySet<number>;
}

type TurnLogProjector = (job: AgentJobApi, events: AgentJobEventApi[]) => TurnLog;

interface HeldLog {
  key: string;
  events: readonly AgentJobEventApi[];
  log: TurnLog;
  /** Read the appended events; false when the log must be read whole. */
  append(events: readonly AgentJobEventApi[]): boolean;
}

/**
 * Keeps one turn's log between projections: while the turn, state and attempt stay the same, only
 * appended events are read, and an unchanged projection is returned as it was.
 */
export function createTurnLogProjector(): TurnLogProjector {
  let held: HeldLog | null = null;
  return (job, events) => {
    // `cancel_requested` is read when a call is folded, so a Stop pressed mid-run must rebuild the
    // fold.
    const key = `${job.id}\n${job.state}\n${job.current_attempt_id}\n${job.cancel_requested}`;
    if (held?.key === key && extendsRecords(events, held.events) && held.append(events)) {
      return held.log;
    }
    held = readLog(key, job, events);
    return held.log;
  };
}

function readLog(key: string, job: AgentJobApi, events: AgentJobEventApi[]): HeldLog {
  const fold = new TranscriptFold(job);
  const status = liveStatusReader(job);
  let superseded = new Set<number>();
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
        };
        version = fold.version;
      }
      return true;
    },
  };
  held.append(events);
  return held;
}
