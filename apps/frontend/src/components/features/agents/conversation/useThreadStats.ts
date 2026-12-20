'use client';

// The conversation's totals as the server derives them from its stored events
// (`GET …/thread/stats`), kept current while anything in it runs. The Context
// tab's Token Stats reads them: the tokens the agents reported, their cache
// hit and output speed, summed over every turn. Each turn's usage line reads
// the same per-turn rollups, so a one-turn conversation shows the same numbers
// in both places.
//
// Every number comes from events the platform already stored, so a thread
// that ran months ago reads as completely as one running now. For the same
// reason the numbers change only when an event is stored, which is what keeps
// them current while a turn runs.

import { useEffect, useRef, useState } from 'react';

import { getAgentThreadStats, type AgentThreadStatsApi } from '@/lib/api/agents';
import {
  isJobStreamOpen,
  onJobStreamActivity,
  type JobStreamActivity,
} from '@/lib/api/agents/streamActivity';
import { isActiveConversationState, isActiveJobState } from '../conversationJob';
import type { AgentJob } from '../types';

/**
 * The longest the totals wait to show events that arrived while a turn runs.
 *
 * These are the conversation's running totals. The turn's own progress is the
 * transcript, and the final totals are read the moment the turn ends, so a
 * running total up to this old misleads no one. Each read reduces the running
 * attempt's events again on the server (220–270 ms for 50k events), so this
 * window is what a running turn costs: four reads a minute where a two-second
 * clock made thirty. The turn's usage line reads its tokens on the same 15 s
 * clock when pushes do not flow.
 */
export const STATS_REFRESH_WINDOW_MS = 15_000;
/** A read follows the event that asked for it by at least this, to see the rest of its burst. */
export const STATS_SETTLE_MS = 2_000;
/** How often the totals are read while live work has no open stream to say when. */
export const STATS_FALLBACK_POLL_MS = 30_000;

interface RefreshClock {
  now: number;
  /** When the last read began. */
  lastRead: number;
  /** Something the shown totals may not include yet: events, or a failed read. */
  owed: boolean;
  /** Since when no stream reports the live turn's events here; null while one does. */
  downSince: number | null;
}

/**
 * Milliseconds until the next read, or null to wait until something happens.
 *
 * A throttle, not a debounce: the window runs from the last read, so a steady
 * flow of events is shown once a window instead of being put off by each one.
 */
export function nextReadDelay({ now, lastRead, owed, downSince }: RefreshClock): number | null {
  const due: number[] = [];
  if (owed) due.push(Math.max(lastRead + STATS_REFRESH_WINDOW_MS, now + STATS_SETTLE_MS));
  if (downSince !== null) due.push(Math.max(lastRead, downSince) + STATS_FALLBACK_POLL_MS);
  return due.length > 0 ? Math.max(0, Math.min(...due) - now) : null;
}

/** Whether the totals have been read: still loading, failed with none held, or ready. */
export type ThreadStatsStatus = 'loading' | 'failed' | 'ready';

export interface ThreadStats {
  /** The conversation's totals; null unless ready, and null for a thread that has none. */
  stats: AgentThreadStatsApi | null;
  /**
   * `loading` until the first read for this conversation answers; `failed`
   * while the last read failed and no totals are held, until a read succeeds.
   */
  status: ThreadStatsStatus;
}

/**
 * The conversation's totals, kept current while anything in it runs.
 *
 * Read on mount, at every change of the turn's or the conversation's state
 * (the final totals at a turn's end among them), and when the tab is shown
 * again while work runs. In between, the running turn's own event stream says
 * when there is something new: one read a window while events arrive, none
 * while they do not. Where no stream says so, because it is down or
 * reconnecting or because the running turn is a follow-up to the one shown, a
 * slow clock reads instead. A failed read is read again a window later, in a
 * settled conversation too. A hidden tab reads nothing until it is shown,
 * except a conversation's first totals.
 */
export function useThreadStats(
  job: Pick<AgentJob, 'id' | 'state' | 'conversationState'>,
): ThreadStats {
  const [snapshot, setSnapshot] = useState<{
    jobId: string;
    stats: AgentThreadStatsApi | null;
    failed: boolean;
  } | null>(null);
  // The job whose totals were last read: a hidden tab still loads a
  // conversation it has not read yet, and defers only the reads after that.
  const readJob = useRef<string | null>(null);
  // Only the turn on screen streams its events here. A follow-up running while
  // an older turn is selected changes the totals with no stream to say so.
  const turnLive = isActiveJobState(job.state);
  const live = turnLive || isActiveConversationState(job.conversationState);

  useEffect(() => {
    const jobId = job.id;
    const controller = new AbortController();
    const streamed = () => turnLive && isJobStreamOpen(jobId);
    let timer: ReturnType<typeof setTimeout> | undefined;
    let reading = false;
    let owed = false;
    let lastRead = -Infinity;
    // Every event after the last read came through the stream only if that
    // read began with the stream open and it has stayed open since.
    let covered = false;
    let downSince = live && !streamed() ? Date.now() : null;

    // A settled conversation has nothing to wait for but a failed read:
    // `nextReadDelay` gives no delay while nothing is owed and no stream is down.
    const schedule = () => {
      if (timer !== undefined || reading || document.hidden) return;
      const delay = nextReadDelay({ now: Date.now(), lastRead, owed, downSince });
      if (delay !== null) timer = setTimeout(fire, delay);
    };
    const reschedule = () => {
      clearTimeout(timer);
      timer = undefined;
      schedule();
    };
    const read = async () => {
      // One read at a time: what arrives meanwhile is read after it.
      if (reading) {
        owed = true;
        return;
      }
      clearTimeout(timer);
      timer = undefined;
      reading = true;
      owed = false;
      lastRead = Date.now();
      covered = streamed();
      readJob.current = jobId;
      try {
        const stats = await getAgentThreadStats(jobId, controller.signal);
        if (!controller.signal.aborted) setSnapshot({ jobId, stats, failed: false });
      } catch {
        // Keep the last snapshot through a transient failure and read again
        // later. With no totals to keep, say the read failed, so the reader
        // is not told that nothing was recorded.
        owed = true;
        if (!controller.signal.aborted) {
          setSnapshot((held) =>
            held?.jobId === jobId && held.stats !== null
              ? held
              : { jobId, stats: null, failed: true },
          );
        }
      } finally {
        reading = false;
        if (!controller.signal.aborted) schedule();
      }
    };
    const fire = () => {
      timer = undefined;
      if (!document.hidden) void read();
    };
    // Coming back to the tab shows current totals at once while work runs,
    // and any read deferred while it was hidden.
    const onVisibility = () => {
      if (!document.hidden && (live || owed)) void read();
    };
    document.addEventListener('visibilitychange', onVisibility);

    const onActivity = (activity: JobStreamActivity) => {
      if (activity === 'event') {
        owed = true;
        schedule();
        return;
      }
      if (activity === 'open') {
        // What was stored while no stream was open here, or before a read
        // that began without one, is in no event this stream will deliver.
        if (!covered) owed = true;
        downSince = null;
      } else {
        covered = false;
        downSince = Date.now();
      }
      reschedule();
    };
    const unsubscribe = turnLive ? onJobStreamActivity(jobId, onActivity) : undefined;

    // A state change reads at once, the final totals at a turn's end among
    // them; a hidden tab defers that read, but not a conversation's first.
    if (!document.hidden || readJob.current !== jobId) void read();
    else owed = true;
    return () => {
      controller.abort();
      clearTimeout(timer);
      unsubscribe?.();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [job.id, job.state, job.conversationState, live, turnLive]);

  // A delayed response or failed load for another conversation must never
  // leave that conversation displaying the previous one's totals.
  if (snapshot?.jobId !== job.id) return { stats: null, status: 'loading' };
  return { stats: snapshot.stats, status: snapshot.failed ? 'failed' : 'ready' };
}
