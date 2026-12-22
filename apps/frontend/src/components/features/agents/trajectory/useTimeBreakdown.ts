'use client';

// The time breakdown's numbers, for the overview's full card and its strip.
//
// They are the attempts `attemptTimings` reads, written by `attemptTotal`, so
// they say what the status line on the composer says. Elapsed is the one length of
// the runs; Using tools and Other work are its two parts, which the card draws
// as shares of one bar and the strip names in its tooltip. While an attempt
// runs, Elapsed counts its time up from the attempt's recorded start, read
// again every second, rather than leaving the attempt out until it ends
// (`liveAttempts`). On a conversation page the status line on the composer has
// counted the same attempts, so they are taken from there and the two show the
// same second.

import type { AgentJobApi } from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useConversationAttempts } from '../job-detail/conversationMetrics';
import {
  attemptSum,
  attemptTotal,
  leavesOutRuns,
  useAttemptTimings,
  type AttemptTiming,
} from './attemptTimings';
import { useLiveAttempts } from './liveAttempts';

const NO_JOBS: AgentJobApi[] = [];

export interface TimeBreakdown {
  /** Each attempt, a running one with its time so far. */
  attempts: AttemptTiming[];
  /** Some attempt's tool time came from message timing. */
  approximate: boolean;
  /** Which sums leave out a turn that is not loaded, or an attempt with no time. */
  leftOut: { execution: boolean; tools: boolean; other: boolean };
  execution: string;
  tools: string;
  other: string;
  /**
   * Each part's share of Elapsed, from 0 to 1, when every attempt measured both
   * parts; null otherwise, and then no bar is drawn.
   */
  shares: { tools: number; other: number } | null;
  /** Elapsed is counting up because an attempt is still running. */
  live: boolean;
}

function sharesOf(attempts: AttemptTiming[]): TimeBreakdown['shares'] {
  const tools = attemptSum(attempts, 'toolsMs');
  const other = attemptSum(attempts, 'otherMs');
  if (tools === null || other === null || tools + other <= 0) return null;
  return { tools: tools / (tools + other), other: other / (tools + other) };
}

/** What the tooltip of Elapsed says when it is missing or short of the whole; null otherwise. */
export function elapsedNote(elapsed: string, leftOut: boolean): TranslationKey | null {
  if (elapsed === '—') return 'trajectory.time.noTime';
  return leftOut ? 'trajectory.time.partial' : null;
}

export function useTimeBreakdown(jobs: AgentJobApi[]): TimeBreakdown {
  // On a conversation page the status line on the composer has read these turns'
  // timing already; reading it here too would send every request twice.
  const conversation = useConversationAttempts();
  const shared = conversation?.jobs === jobs ? conversation : null;
  const own = useAttemptTimings(shared ? NO_JOBS : jobs);
  const ownLive = useLiveAttempts(shared ? NO_JOBS : jobs, own);
  const { attempts, live } = shared ?? ownLive;
  const partial = shared?.partial ?? false;
  return {
    attempts,
    approximate: attempts.some((attempt) => attempt.approximate),
    leftOut: {
      execution: leavesOutRuns(attempts, 'durationMs', partial),
      tools: leavesOutRuns(attempts, 'toolsMs', partial),
      other: leavesOutRuns(attempts, 'otherMs', partial),
    },
    execution: attemptTotal(attempts, 'durationMs'),
    tools: attemptTotal(attempts, 'toolsMs'),
    other: attemptTotal(attempts, 'otherMs'),
    shares: sharesOf(attempts),
    live,
  };
}
