'use client';

import { useMemo } from 'react';
import { isActiveJobState } from '../conversationJob';
import type { AgentJob } from '../types';

/**
 * Whether the chat's Terminal tab can open a terminal: whenever no turn runs,
 * and during one only once its attempt has reported its workspace ready. There
 * is no container to open a terminal in before then.
 */
export function useTerminalWorkspaceReady(job: AgentJob): boolean {
  const latestTerminalPhase = useMemo(() => {
    for (let index = job.events.length - 1; index >= 0; index -= 1) {
      const event = job.events[index];
      if (
        event.kind === 'lifecycle' &&
        event.attemptNo === job.currentAttemptNo &&
        (event.text === 'workspace_preparing' ||
          event.text === 'workspace_ready' ||
          event.text === 'workspace_finalizing')
      ) {
        return event.text;
      }
    }
    return undefined;
  }, [job.events, job.currentAttemptNo]);
  const isActive = isActiveJobState(job.state);
  return (
    !isActive ||
    (job.state === 'running' &&
      job.currentAttemptNo !== undefined &&
      latestTerminalPhase === 'workspace_ready')
  );
}
