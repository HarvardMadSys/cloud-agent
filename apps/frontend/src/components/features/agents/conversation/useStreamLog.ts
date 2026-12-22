// The event log a conversation keeps in step with its stream. Frames are buffered for a short
// window and committed together, so a burst of deltas costs one render.

import {
  startTransition,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

import type { AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { mergeEventRows, STREAM_BATCH_MS } from './eventLog';

interface EventLog {
  /** The turn on screen, unlabelled. */
  live: AgentJobEventApi[];
  /** Every turn, labelled with the job and turn it belongs to. */
  thread: AgentThreadEventApi[];
}

/** The rows of a conversation, with those of its turn `jobId` as the one on screen. */
function logOf(thread: AgentThreadEventApi[], jobId: string): EventLog {
  return { live: thread.filter((row) => row.job_id === jobId), thread };
}

interface StreamLogOps {
  /**
   * Show the turn asked for over `held`, the rows of its conversation as last read, and what has
   * been streamed since to `turns`, the conversation's jobs. Another conversation's rows go.
   */
  open: (held: AgentThreadEventApi[], turns: ReadonlySet<string>) => void;
  merge: (page: EventLog) => void;
  /** Publish a complete read, with the frames buffered since it began on top. */
  settle: (read: EventLog) => void;
  /** Buffer one streamed frame. One that can move the turn's row commits the window at once. */
  queue: (event: AgentJobEventApi, threadEvent: AgentThreadEventApi) => void;
  /** Commit buffered frames now, before a read replaces them. */
  flush: (urgent?: boolean) => void;
  reset: () => void;
  /**
   * Show the turn asked for with its own rows of the conversation, when a read puts its row on
   * screen without publishing a log of its own.
   */
  focus: () => void;
}

interface StreamLog {
  log: EventLog;
  ops: StreamLogOps;
}

function scopedBuffered(
  buffered: { live: AgentJobEventApi[]; thread: AgentThreadEventApi[] },
  jobId: string,
): { live: AgentJobEventApi[]; thread: AgentThreadEventApi[] } {
  if (buffered.thread.every((row) => row.job_id === jobId)) return buffered;
  const thread = buffered.thread.filter((row) => row.job_id === jobId);
  const ids = new Set(thread.map((row) => row.id));
  return { live: buffered.live.filter((row) => ids.has(row.id)), thread };
}

/**
 * `start` is what the page has of the conversation as it mounts: whole, as `open` takes it, and at
 * the turn it was left at, which can be the one before `jobId`.
 */
export function useStreamLog(
  jobId: string,
  start: { jobId: string; events: AgentThreadEventApi[] } = { jobId, events: [] },
): StreamLog {
  const [log, setLog] = useState<EventLog>(() => logOf(start.events, start.jobId));
  const logRef = useRef<EventLog>(log);
  const pending = useRef<{ live: AgentJobEventApi[]; thread: AgentThreadEventApi[] }>({
    live: [],
    thread: [],
  });
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const scope = useRef(start.jobId);

  const stopTimer = useCallback(() => {
    if (timer.current === undefined) return;
    clearTimeout(timer.current);
    timer.current = undefined;
  }, []);

  // The turn `log.live` holds: the turn being left stays on screen until the next one's row is
  // read.
  const liveScope = useRef(start.jobId);

  const publish = useCallback((next: EventLog) => {
    logRef.current = next;
    liveScope.current = scope.current;
    setLog(next);
  }, []);

  // The stream has already marked the old turn's buffered frames read, so dropping them on a
  // switch would lose them.
  useLayoutEffect(() => {
    if (scope.current === jobId) return;
    stopTimer();
    const buffered = scopedBuffered(pending.current, scope.current);
    pending.current = { live: [], thread: [] };
    if (buffered.thread.length) {
      const next = {
        live: mergeEventRows(logRef.current.live, buffered.live),
        thread: mergeEventRows(logRef.current.thread, buffered.thread),
      };
      logRef.current = next;
      setLog(next);
    }
    scope.current = jobId;
  }, [jobId, stopTimer]);

  const focus = useCallback(() => {
    if (liveScope.current === scope.current) return;
    publish(logOf(logRef.current.thread, scope.current));
  }, [publish]);

  const open = useCallback(
    (held: AgentThreadEventApi[], turns: ReadonlySet<string>) => {
      const kept = logRef.current.thread.filter((row) => turns.has(row.job_id));
      publish(logOf(mergeEventRows(held, kept), scope.current));
    },
    [publish],
  );

  const flush = useCallback(
    (urgent = false) => {
      stopTimer();
      const buffered = pending.current;
      if (!buffered.live.length && !buffered.thread.length) return;
      pending.current = { live: [], thread: [] };
      const scoped = scopedBuffered(buffered, scope.current);
      if (!scoped.live.length && !scoped.thread.length) return;
      const commit = () => {
        const next = {
          live: mergeEventRows(logRef.current.live, scoped.live),
          thread: mergeEventRows(logRef.current.thread, scoped.thread),
        };
        logRef.current = next;
        setLog(next);
      };
      // The transcript is not urgent: input and the status pill stay responsive.
      if (urgent) commit();
      else startTransition(commit);
    },
    [stopTimer],
  );

  const queue = useCallback(
    (event: AgentJobEventApi, threadEvent: AgentThreadEventApi) => {
      pending.current.live.push(event);
      pending.current.thread.push(threadEvent);
      // The caller applies a lifecycle frame to the turn's row right after this; committing now
      // lands both in one render.
      if (event.event_type === 'lifecycle' || event.event_type === 'attempt_superseded')
        flush(true);
      else if (timer.current === undefined) timer.current = setTimeout(flush, STREAM_BATCH_MS);
    },
    [flush],
  );

  const merge = useCallback(
    (page: EventLog) => {
      const held = logRef.current;
      publish({
        live: mergeEventRows(held.live, page.live),
        thread: mergeEventRows(held.thread, page.thread),
      });
    },
    [publish],
  );

  const settle = useCallback(
    (read: EventLog) => {
      stopTimer();
      const buffered = scopedBuffered(pending.current, scope.current);
      pending.current = { live: [], thread: [] };
      publish({
        live: mergeEventRows(read.live, buffered.live),
        thread: mergeEventRows(read.thread, buffered.thread),
      });
    },
    [publish, stopTimer],
  );

  const reset = useCallback(() => {
    stopTimer();
    pending.current = { live: [], thread: [] };
    publish({ live: [], thread: [] });
  }, [publish, stopTimer]);

  useEffect(() => stopTimer, [stopTimer]);

  const ops = useMemo(
    () => ({ open, merge, settle, queue, flush, reset, focus }),
    [open, merge, settle, queue, flush, reset, focus],
  );
  return { log, ops };
}
