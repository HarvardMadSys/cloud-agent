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
 * Whether `read`, of a turn that has not started, leaves on screen the status
 * an earlier turn of its conversation read.
 *
 * The turns of a conversation share one workspace, and a turn no host has
 * taken has none to ask yet: the server answers `available: false`. Until the
 * turn leaves the queue, or a read of it finds the workspace, the earlier
 * turn's status is the newest there is, and dropping it would hide the
 * conversation's changes while the next message waits.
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
 * The live workspace's Git status as the turn `jobId` reads it, read again
 * whenever the turn's state changes: `undefined` until a turn of its
 * conversation has been read, `null` when the read failed.
 */
export function useTurnGitMetadata({
  active,
  jobId,
  threadId,
  state,
  tick,
}: {
  active: boolean;
  jobId: string;
  /** The conversation of the turn on screen, which may still be the previous turn. */
  threadId: string | undefined;
  /** The turn's state, once its row is on screen; nothing is read before. */
  state: string | undefined;
  /** A reload of the turn reads it again. */
  tick: number;
}): AgentGitWorkspaceMetadataApi | null | undefined {
  const [read, setRead] = useState<TurnGitRead>();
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
