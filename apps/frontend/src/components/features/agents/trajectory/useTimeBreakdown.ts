'use client';

// The time breakdown's numbers, for the overview's full card and its strip.

import type { TranslationKey } from '@/lib/i18n/translate';
import { wholeDuration } from '@/lib/metricFormat';
import { attemptSum, attemptTotal, leavesOutRuns, type AttemptTiming } from './attemptTimings';
import { useConversationAttempts } from './conversationAttempts';

const NO_ATTEMPTS: AttemptTiming[] = [];

interface TimeBreakdown {
  /** Each attempt, a running one with its time so far. */
  attempts: AttemptTiming[];
  /** Some attempt's tool time came from message timing. */
  approximate: boolean;
  /** Which sums leave out a turn that is not loaded, or an attempt with no time. */
  leftOut: { execution: boolean; tools: boolean; other: boolean };
  execution: string;
  tools: string;
  other: string;
  /** The same to the second. */
  whole: { execution: string; tools: string; other: string };
  /** Each part's share of Elapsed, from 0 to 1; null unless every attempt measured both parts. */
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

/** The breakdown of the conversation on the page. */
export function useTimeBreakdown(): TimeBreakdown {
  const conversation = useConversationAttempts();
  const { attempts, partial, live } = conversation ?? {
    attempts: NO_ATTEMPTS,
    partial: false,
    live: false,
  };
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
    whole: {
      execution: attemptTotal(attempts, 'durationMs', wholeDuration),
      tools: attemptTotal(attempts, 'toolsMs', wholeDuration),
      other: attemptTotal(attempts, 'otherMs', wholeDuration),
    },
    shares: sharesOf(attempts),
    live,
  };
}
