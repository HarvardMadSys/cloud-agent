'use client';

// The whole conversation's account, in one line under the composer.
//
// Its sibling `TurnFooter` answers "how did *this turn* go"; this answers
// "what has this thread cost so far", which is the question someone asks
// before sending another message. Both obey the same two rules from the
// observability design's §11:
//
//   1. A measure we do not have is a dash, never a zero. A runtime that
//      reports no token counts is not a runtime that used no tokens, and the
//      bar's title says which it is.
//   2. Derived timings say they are derived. Tool time here is the interval
//      between a tool being requested and its result arriving, which includes
//      the model's own thinking; the split is honest about that rather than
//      presenting itself as execution time.
//
// Every number comes from events the platform already stored, so a thread
// that ran months ago fills this bar in as completely as one running now. For
// the same reason the numbers change only when an event is stored, which is
// what keeps them current while a turn runs: see `useThreadStats`.

import { useEffect, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatDuration } from './TurnFooter';
import { isActiveConversationState, isActiveJobState } from '../conversationJob';
import type { AgentJob } from '../types';
import { getAgentThreadStats, type AgentThreadStatsApi } from '@/lib/api/agents';
import {
  isJobStreamOpen,
  onJobStreamActivity,
  type JobStreamActivity,
} from '@/lib/api/agents/streamActivity';

/**
 * The longest the totals wait to show events that arrived while a turn runs.
 *
 * The bar is the conversation's running total, read before sending another
 * message. The turn's own progress is the transcript above it, and the final
 * totals are read the moment the turn ends, so a running total up to this old
 * misleads no one. Each read reduces the running attempt's events again on the
 * server (220–270 ms for 50k events), so this window is what a running turn
 * costs: four reads a minute where a two-second clock made thirty. The turn's
 * usage line reads its tokens on the same 15 s clock when pushes do not flow.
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

/** Compact count: 5_800_000 → "5.8M", 89_700 → "89.7k". */
export function formatCount(value: number | null | undefined): string | null {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return null;
  if (value < 1000) return String(Math.round(value));
  const units: Array<[number, string]> = [
    [1e9, 'B'],
    [1e6, 'M'],
    [1e3, 'k'],
  ];
  for (const [scale, suffix] of units) {
    if (value >= scale) {
      const scaled = value / scale;
      // One decimal below 100 is where it still distinguishes 5.8M from 5.2M;
      // above that the tenth is noise in a one-line summary.
      return `${scaled >= 100 ? Math.round(scaled) : Number(scaled.toFixed(1))}${suffix}`;
    }
  }
  return String(Math.round(value));
}

/** A count in the phrase for one of it or for several: "1 turn", "3 turns". */
function counted(t: Translator, count: number, one: TranslationKey, other: TranslationKey) {
  return t(count === 1 ? one : other, { count });
}

interface Segment {
  key: string;
  text: string;
  title: string;
}

// The server's split of input by cache, formatted; null when it has none.
function splitInput(stats: AgentThreadStatsApi): Record<string, string> | null {
  const uncached = stats.uncached_input_tokens;
  const read = stats.cache_read_tokens;
  const written = stats.cache_write_tokens ?? 0;
  if (uncached === null || read === null) return null;
  const count = formatCount(uncached + read + written);
  const cached = formatCount(read);
  const writes = formatCount(written);
  if (!count || !cached || !writes || !formatCount(uncached)) return null;
  // Codex reports a missing cache write as 0, so a 0 may mean unknown.
  return written > 0 ? { count, cached, written: writes } : { count, cached };
}

// The raw input counter means different things per runtime, so it is shown
// only when the server could not split it.
function tokenSegment(stats: AgentThreadStatsApi, t: Translator): Segment | null {
  const split = splitInput(stats);
  const raw = formatCount(stats.input_tokens);
  const output = formatCount(stats.output_tokens);
  const input = split
    ? t(split.written ? 'threadStats.inputCacheWrite' : 'threadStats.inputCache', split)
    : raw && t('threadStats.input', { count: raw });
  const text = [input, output && t('threadStats.output', { count: output })]
    .filter(Boolean)
    .join(' · ');
  if (!text) return null;
  const title = t(split ? 'threadStats.tokensSplitTitle' : 'threadStats.tokensTitle');
  return { key: 'tokens', text, title };
}

/**
 * Build the bar's segments, dropping any whose numbers are unavailable.
 *
 * Exported for the tests, which assert on the segments rather than on
 * rendered text: what matters is which facts a given thread can state, and
 * that an unavailable one is absent rather than zero.
 */
export function statSegments(stats: AgentThreadStatsApi, t: Translator): Segment[] {
  const turns = counted(t, stats.turns, 'threadStats.turns.one', 'threadStats.turns.other');
  const calls = counted(
    t,
    stats.tool_calls,
    'threadStats.toolCalls.one',
    'threadStats.toolCalls.other',
  );
  const failed = counted(
    t,
    stats.failed_tool_calls,
    'threadStats.failed.one',
    'threadStats.failed.other',
  );
  const segments: Segment[] = [
    {
      key: 'shape',
      text: `${turns} · ${calls}`,
      title: stats.failed_tool_calls > 0 ? failed : t('threadStats.shapeTitle'),
    },
  ];

  const modelTime = formatDuration(stats.model_seconds * 1000);
  const toolTime = formatDuration(stats.tool_seconds * 1000);
  if (modelTime && toolTime) {
    segments.push({
      key: 'time',
      text: t('threadStats.time', { model: modelTime, tools: toolTime }),
      title: t('threadStats.timeTitle'),
    });
  }

  const rate = stats.output_tokens_per_second;
  if (typeof rate === 'number') {
    segments.push({
      key: 'speed',
      text: t('threadStats.speed', { rate: Math.round(rate) }),
      title: t('threadStats.speedTitle'),
    });
  }

  if (typeof stats.cache_hit_ratio === 'number') {
    segments.push({
      key: 'cache',
      text: t('threadStats.cache', { percent: Math.round(stats.cache_hit_ratio * 100) }),
      title: t('threadStats.cacheTitle'),
    });
  }

  const tokens = tokenSegment(stats, t);
  if (tokens) {
    segments.push(tokens);
  } else if (stats.tokens_source === 'unavailable' && stats.turns > 0) {
    segments.push({
      key: 'tokens',
      text: t('threadStats.tokensUnavailable'),
      title: t('threadStats.tokensUnavailableTitle'),
    });
  }

  return segments;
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
 * slow clock reads instead. A hidden tab reads nothing until it is shown,
 * except a conversation's first totals.
 */
function useThreadStats(job: AgentJob): AgentThreadStatsApi | null {
  const [snapshot, setSnapshot] = useState<{
    jobId: string;
    stats: AgentThreadStatsApi | null;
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

    const schedule = () => {
      if (timer !== undefined || reading || !live || document.hidden) return;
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
        if (!controller.signal.aborted) setSnapshot({ jobId, stats });
      } catch {
        // Keep the last snapshot through a transient failure and read again
        // later. An unavailable summary does not need a composer banner.
        owed = true;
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
  return snapshot?.jobId === job.id ? snapshot.stats : null;
}

export function ThreadStatsBar({ job }: { job: AgentJob }) {
  const t = useT();
  const stats = useThreadStats(job);
  if (!stats) return null;
  const segments = statSegments(stats, t);
  if (segments.length === 0) return null;

  return (
    <div
      className="mt-1.5 flex flex-wrap items-center justify-center gap-x-2 gap-y-1 px-2 text-[11px] text-muted"
      aria-label={t('threadStats.region')}
    >
      {segments.map((segment, index) => (
        <span key={segment.key} className="flex items-center gap-2">
          {index > 0 ? (
            <span aria-hidden="true" className="text-gray-300 dark:text-gray-600">
              |
            </span>
          ) : null}
          <span title={segment.title}>{segment.text}</span>
        </span>
      ))}
    </div>
  );
}
