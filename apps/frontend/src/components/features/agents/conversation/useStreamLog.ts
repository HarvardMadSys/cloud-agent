// The event log a conversation keeps in step with its stream.
//
// Streamed frames are buffered for a short window and committed together, so a
// burst of deltas costs one render rather than one per frame. Rows are only
// appended: a commit never rewrites the rows already stored.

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

export interface EventLog {
  /** The turn on screen, unlabelled. */
  live: AgentJobEventApi[];
  /** Every turn, labelled with the job and turn it belongs to. */
  thread: AgentThreadEventApi[];
}

/** What a reader does to the log; every function keeps its identity across renders. */
export interface StreamLogOps {
  /** Replace the log, as a history read does. */
  publish: (next: EventLog) => void;
  /** Merge one history page into the published log by ascending id. */
  merge: (page: EventLog) => void;
  /** Publish a complete read, with the frames buffered since it began on top. */
  settle: (read: EventLog) => void;
  /**
   * Buffer one streamed frame; it is committed with the rest of its window. A
   * frame that can move the turn's row commits the window at once instead.
   */
  queue: (event: AgentJobEventApi, threadEvent: AgentThreadEventApi) => void;
  /** Commit buffered frames now, before a read replaces them. */
  flush: (urgent?: boolean) => void;
  /** Drop the log and any buffered frames, as a read-scope change does. */
  reset: () => void;
  /**
   * Show the turn asked for with its own rows of the conversation, when a read
   * puts its row on screen without publishing a log of its own.
   */
  focus: () => void;
}

export interface StreamLog {
  log: EventLog;
  ops: StreamLogOps;
}

/** Buffered rows that belong to `jobId`; the two arrays are parallel by id. */
function scopedBuffered(
  buffered: { live: AgentJobEventApi[]; thread: AgentThreadEventApi[] },
  jobId: string,
): { live: AgentJobEventApi[]; thread: AgentThreadEventApi[] } {
  if (buffered.thread.every((row) => row.job_id === jobId)) return buffered;
  const thread = buffered.thread.filter((row) => row.job_id === jobId);
  const ids = new Set(thread.map((row) => row.id));
  return { live: buffered.live.filter((row) => ids.has(row.id)), thread };
}

export function useStreamLog(jobId: string): StreamLog {
  const [log, setLog] = useState<EventLog>({ live: [], thread: [] });
  const logRef = useRef<EventLog>({ live: [], thread: [] });
  const pending = useRef<{ live: AgentJobEventApi[]; thread: AgentThreadEventApi[] }>({
    live: [],
    thread: [],
  });
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const scope = useRef(jobId);

  const stopTimer = useCallback(() => {
    if (timer.current === undefined) return;
    clearTimeout(timer.current);
    timer.current = undefined;
  }, []);

  // The turn `log.live` holds. It changes when a read publishes the turn on
  // screen, not when the reader asks for another turn: the turn being left
  // stays on screen, with its rows, until the next one's row is read.
  const liveScope = useRef(jobId);

  const publish = useCallback((next: EventLog) => {
    logRef.current = next;
    liveScope.current = scope.current;
    setLog(next);
  }, []);

  // A turn switch commits what the old stream buffered, with the turn it
  // belongs to and still on screen. The stream has already marked those frames
  // read, so dropping them would lose them if the reader came back before
  // another read.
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
    const { thread } = logRef.current;
    publish({ live: thread.filter((row) => row.job_id === scope.current), thread });
  }, [publish]);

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
      // The transcript is not urgent: input and the status pill stay responsive
      // while the frames of one window are committed together.
      if (urgent) commit();
      else startTransition(commit);
    },
    [stopTimer],
  );

  const queue = useCallback(
    (event: AgentJobEventApi, threadEvent: AgentThreadEventApi) => {
      pending.current.live.push(event);
      pending.current.thread.push(threadEvent);
      // The caller applies a lifecycle frame to the turn's row right after
      // this; committing its rows now lands both in one render, so the row
      // never shows an attempt its transcript has not reached.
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
    () => ({ publish, merge, settle, queue, flush, reset, focus }),
    [publish, merge, settle, queue, flush, reset, focus],
  );
  return { log, ops };
}
