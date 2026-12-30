'use client';

import { createContext, useContext } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import { unshared, useSharedValue, type Shared } from '@/lib/sharedValue';
import type { AttemptTiming } from './attemptTimings';

/** The attempts that the conversation's elapsed time sums, shared with the time breakdowns. */
export interface Attempts {
  /** The turn rows the attempts are of. */
  jobs: AgentJobApi[];
  /** Each attempt, a running one with its time so far. */
  attempts: AttemptTiming[];
  /** The trajectory holds turns whose rows are not loaded, so every sum is a floor. */
  partial: boolean;
  live: boolean;
}

export const ConversationAttempts = createContext<Shared<Attempts | null>>(unshared(null));

/** Null outside a conversation page. */
export function useConversationAttempts(): Attempts | null {
  return useSharedValue(useContext(ConversationAttempts));
}
