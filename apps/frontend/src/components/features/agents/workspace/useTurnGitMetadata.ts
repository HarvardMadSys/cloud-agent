'use client';

import { useEffect, useState } from 'react';
import { getAgentJobGitMetadata, type AgentGitWorkspaceMetadataApi } from '@/lib/api/agents';

interface TurnGitRead {
  jobId: string;
  threadId: string | undefined;
  /** `null` when the read failed. */
  value: AgentGitWorkspaceMetadataApi | null;
}

/**
 * Whether `read`, of a queued turn, leaves the status an earlier turn read on screen. The turns
 * share one workspace, and a turn no host has taken answers `available: false`; dropping the
 * earlier status would hide the conversation's changes while the next message waits.
 */
function keepsEarlier(earlier: TurnGitRead | undefined, read: TurnGitRead, state: string) {
  return (
    earlier !== undefined &&
    earlier.jobId !== read.jobId &&
    earlier.threadId === read.threadId &&
    state === 'queued' &&
    !read.value?.available
  );
}

/**
 * The live workspace's Git status as the turn `jobId` reads it: `undefined` until a turn of its
 * conversation has been read, `null` when the read failed.
 */
export function useTurnGitMetadata({
  active,
  jobId,
  threadId,
  state,
  tick,
  start,
}: {
  active: boolean;
  jobId: string;
  /** The conversation of the turn on screen, which may still be the previous turn. */
  threadId: string | undefined;
  /** Nothing is read before the turn's row is on screen. */
  state: string | undefined;
  tick: number;
  /** The status the page already has of the turn as it mounts. */
  start?: AgentGitWorkspaceMetadataApi;
}): AgentGitWorkspaceMetadataApi | null | undefined {
  const [read, setRead] = useState<TurnGitRead | undefined>(
    start && { jobId, threadId, value: start },
  );
  useEffect(() => {
    if (!active || !jobId || !state) return undefined;
    let cancelled = false;
    const settle = (value: AgentGitWorkspaceMetadataApi | null) => {
      if (cancelled) return;
      const next = { jobId, threadId, value };
      setRead((earlier) => (keepsEarlier(earlier, next, state) ? earlier : next));
    };
    getAgentJobGitMetadata(jobId).then(settle, () => settle(null));
    return () => {
      cancelled = true;
    };
  }, [active, jobId, state, threadId, tick]);
  return read?.threadId === threadId ? read?.value : undefined;
}
