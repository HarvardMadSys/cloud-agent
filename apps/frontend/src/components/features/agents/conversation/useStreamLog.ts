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

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { mergeEventRows, STREAM_BATCH_MS } from './eventLog';

interface StreamLogOps {
  /**
   * Show `held`, the rows of the conversation as last read, and what has been streamed since to
   * `turns`, its jobs. Another conversation's rows go.
   */
  open: (held: AgentThreadEventApi[], turns: ReadonlySet<string>) => void;
  merge: (page: AgentThreadEventApi[]) => void;
  /** Publish a complete read, with the frames buffered since it began on top. */
  settle: (read: AgentThreadEventApi[]) => void;
  /** Buffer one streamed frame. One that can move the turn's row commits the window at once. */
  queue: (event: AgentThreadEventApi) => void;
  /** Commit buffered frames now, before a read replaces them. */
  flush: (urgent?: boolean) => void;
  reset: () => void;
}

interface StreamLog {
  /** Every turn's rows, labelled with the job and turn they belong to. */
  log: AgentThreadEventApi[];
  ops: StreamLogOps;
}

/** `start` is what the page has of the conversation as it mounts. */
export function useStreamLog(jobId: string, start: AgentThreadEventApi[] = []): StreamLog {
  const [log, setLog] = useState(start);
  const logRef = useRef(log);
  const pending = useRef<AgentThreadEventApi[]>([]);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const scope = useRef(jobId);

  const publish = useCallback((next: AgentThreadEventApi[]) => {
    logRef.current = next;
    setLog(next);
  }, []);

  /** Empties the buffer: its frames, without those of a turn left meanwhile. */
  const take = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = undefined;
    const buffered = pending.current;
    pending.current = [];
    return buffered.filter((row) => row.job_id === scope.current);
  }, []);

  // The stream has already marked the old turn's buffered frames read, so dropping them on a
  // switch would lose them.
  useLayoutEffect(() => {
    if (scope.current === jobId) return;
    publish(mergeEventRows(logRef.current, take()));
    scope.current = jobId;
  }, [jobId, publish, take]);

  const open = useCallback(
    (held: AgentThreadEventApi[], turns: ReadonlySet<string>) => {
      const kept = logRef.current.filter((row) => turns.has(row.job_id));
      publish(mergeEventRows(held, kept));
    },
    [publish],
  );

  const flush = useCallback(
    (urgent = false) => {
      const buffered = take();
      if (!buffered.length) return;
      const commit = () => publish(mergeEventRows(logRef.current, buffered));
      // The transcript is not urgent: input and the status pill stay responsive.
      if (urgent) commit();
      else startTransition(commit);
    },
    [publish, take],
  );

  const queue = useCallback(
    (event: AgentThreadEventApi) => {
      pending.current.push(event);
      // The caller applies a lifecycle frame to the turn's row right after this; committing now
      // lands both in one render.
      if (event.event_type === 'lifecycle' || event.event_type === 'attempt_superseded')
        flush(true);
      else if (timer.current === undefined) timer.current = setTimeout(flush, STREAM_BATCH_MS);
    },
    [flush],
  );

  const merge = useCallback(
    (page: AgentThreadEventApi[]) => publish(mergeEventRows(logRef.current, page)),
    [publish],
  );

  const settle = useCallback(
    (read: AgentThreadEventApi[]) => publish(mergeEventRows(read, take())),
    [publish, take],
  );

  const reset = useCallback(() => {
    take();
    publish([]);
  }, [publish, take]);

  useEffect(() => () => clearTimeout(timer.current), []);

  const ops = useMemo(
    () => ({ open, merge, settle, queue, flush, reset }),
    [open, merge, settle, queue, flush, reset],
  );
  return { log, ops };
}
