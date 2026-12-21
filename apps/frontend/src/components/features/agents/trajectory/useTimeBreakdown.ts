'use client';

// The time breakdown's numbers, for the overview's full card and its strip.
//
// They are the attempts `attemptTimings` reads, written by `attemptTotal`, so
// they say what the line under the composer says. While an attempt runs,
// Recorded execution counts its time up from the attempt's recorded start, read
// again every second, rather than leaving the attempt out until it ends
// (`liveAttempts`). On a conversation page the line under the composer has
// counted the same attempts, so they are taken from there and the two show the
// same second.

import type { AgentJobApi } from '@/lib/api/agents';
import { useConversationAttempts } from '../job-detail/conversationMetrics';
import { attemptTotal, useAttemptTimings, type AttemptTiming } from './attemptTimings';
import { useLiveAttempts } from './liveAttempts';

const NO_JOBS: AgentJobApi[] = [];

export interface TimeBreakdown {
  /** Each attempt, a running one with its time so far. */
  attempts: AttemptTiming[];
  /** The steps hold turns whose rows are not loaded, so every sum is a floor. */
  partial: boolean;
  /** Some attempt's tool time came from message timing. */
  approximate: boolean;
  /** Some attempt has no remainder: it is running, or its timing is missing. */
  incomplete: boolean;
  execution: string;
  tools: string;
  other: string;
  /** Recorded execution is counting up because an attempt is still running. */
  live: boolean;
}

export function useTimeBreakdown(jobs: AgentJobApi[]): TimeBreakdown {
  // On a conversation page the line under the composer has read these turns'
  // timing already; reading it here too would send every request twice.
  const conversation = useConversationAttempts();
  const shared = conversation?.jobs === jobs ? conversation : null;
  const own = useAttemptTimings(shared ? NO_JOBS : jobs);
  const ownLive = useLiveAttempts(shared ? NO_JOBS : jobs, own);
  const { attempts, live } = shared ?? ownLive;
  const partial = shared?.partial ?? false;
  return {
    attempts,
    partial,
    approximate: attempts.some((attempt) => attempt.approximate),
    incomplete: attempts.some((attempt) => attempt.otherMs === null),
    execution: attemptTotal(attempts, 'durationMs', partial),
    tools: attemptTotal(attempts, 'toolsMs', partial),
    other: attemptTotal(attempts, 'otherMs', partial),
    live,
  };
}
