'use client';

import { useMemo } from 'react';
import { isReady } from '../conversation/transcriptStatus';
import { isActiveJobState } from '../conversationJob';
import type { AgentJob } from '../types';

/**
 * Whether the chat's Terminal tab can open a terminal: during a turn only once its attempt has
 * reported its workspace ready, since there is no container before then.
 */
export function useTerminalWorkspaceReady(job: AgentJob): boolean {
  const { events, currentAttemptNo } = job;
  const ready = useMemo(() => {
    const phase = events.findLast(
      (event) =>
        event.kind === 'lifecycle' &&
        event.attemptNo === currentAttemptNo &&
        (event.text === 'workspace_preparing' || event.text === 'workspace_ready'),
    );
    return phase?.kind === 'lifecycle' && isReady(phase);
  }, [events, currentAttemptNo]);
  return (
    !isActiveJobState(job.state) ||
    (job.state === 'running' && currentAttemptNo !== undefined && ready)
  );
}
