'use client';

// The conversation's totals as the server derives them from its stored events (`GET
// …/thread/stats`), kept current while anything in it runs.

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
 * The longest the totals wait to show new events. Each read reduces the running attempt's events
 * again on the server (220–270 ms for 50k events), so this window is what a running turn costs.
 */
export const STATS_REFRESH_WINDOW_MS = 15_000;
/** A read follows the event that asked for it by at least this, to see the rest of its burst. */
export const STATS_SETTLE_MS = 2_000;
/** How often the totals are read while live work has no open stream to say when. */
export const STATS_FALLBACK_POLL_MS = 30_000;

interface RefreshClock {
  now: number;
  lastRead: number;
  /** Something the shown totals may not include yet: events, or a failed read. */
  owed: boolean;
  /** Since when no stream reports the live turn's events here; null while one does. */
  downSince: number | null;
}

/**
 * Milliseconds until the next read, or null to wait. A throttle, not a debounce: a steady flow of
 * events is shown once a window instead of being put off by each one.
 */
export function nextReadDelay({ now, lastRead, owed, downSince }: RefreshClock): number | null {
  const due: number[] = [];
  if (owed) due.push(Math.max(lastRead + STATS_REFRESH_WINDOW_MS, now + STATS_SETTLE_MS));
  if (downSince !== null) due.push(Math.max(lastRead, downSince) + STATS_FALLBACK_POLL_MS);
  return due.length > 0 ? Math.max(0, Math.min(...due) - now) : null;
}

export type ThreadStatsStatus = 'loading' | 'failed' | 'ready';

interface ThreadStats {
  /** Null unless ready, and null for a thread that has none. */
  stats: AgentThreadStatsApi | null;
  /** `failed` while the last read failed and no totals are held. */
  status: ThreadStatsStatus;
}

/**
 * Read on mount, at every change of state, and when the tab is shown again while work runs. In
 * between, the running turn's event stream says when; without one, a slow clock does. A hidden tab
 * reads nothing but a conversation's first totals.
 */
export function useThreadStats(
  job: Pick<AgentJob, 'id' | 'state' | 'conversationState'>,
): ThreadStats {
  const [snapshot, setSnapshot] = useState<{
    jobId: string;
    stats: AgentThreadStatsApi | null;
    failed: boolean;
  } | null>(null);
  // The job whose totals were last read: a hidden tab still loads a conversation it has not read
  // yet.
  const readJob = useRef<string | null>(null);
  // Only the turn on screen streams its events here; a follow-up behind an older selected turn
  // does not.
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
    // Every event after the last read came through the stream only if that read began with the
    // stream open and it has stayed open since.
    let covered = false;
    let downSince = live && !streamed() ? Date.now() : null;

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
        // Keep the last totals through a transient failure; with none to keep, say the read
        // failed, so the reader is not told that nothing was recorded.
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
        // What was stored while no stream was open here is in no event this stream will deliver.
        if (!covered) owed = true;
        downSince = null;
      } else {
        covered = false;
        downSince = Date.now();
      }
      reschedule();
    };
    const unsubscribe = turnLive ? onJobStreamActivity(jobId, onActivity) : undefined;

    if (!document.hidden || readJob.current !== jobId) void read();
    else owed = true;
    return () => {
      controller.abort();
      clearTimeout(timer);
      unsubscribe?.();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [job.id, job.state, job.conversationState, live, turnLive]);

  // A late response must never leave another conversation's totals on screen.
  if (snapshot?.jobId !== job.id) return { stats: null, status: 'loading' };
  return { stats: snapshot.stats, status: snapshot.failed ? 'failed' : 'ready' };
}
