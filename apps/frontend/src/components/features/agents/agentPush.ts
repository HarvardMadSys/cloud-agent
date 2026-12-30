'use client';

// Holds the owner's change stream and hands what it says to `pushedRecords.ts`, which every page
// has. The stream's code comes a moment after the page (`DeferredAgentChangeStream.tsx`).
import { useEffect } from 'react';

import type { AgentJobUsageApi } from '@/lib/api/agents';
import type {
  AgentChangeHint,
  AgentJobChangeApi,
  AgentThreadChangeApi,
} from '@/lib/api/agentChanges';
import { streamAgentChanges } from '@/lib/api/agentChanges';

import {
  type AccountLink,
  type AccountMessage,
  useAccountLink,
  useAccountRole,
} from './accountLeader';
import {
  isAgentPushLive,
  receiveHint,
  receiveJobChange,
  receiveSync,
  receiveThreadChange,
  resetAgentPush,
  setAgentPushLive,
} from './pushedRecords';

export * from './pushedRecords';

/**
 * How long a dropped stream still counts as live while it reconnects: the server ends every stream
 * within its cap, about every 14 minutes.
 */
export const PUSH_LIVE_GRACE_MS = 5_000;

/** What the tab leading an account tells its other tabs about the stream. */
type PushRelay =
  | { type: 'push-sync'; live: boolean; quietMs?: number }
  | { type: 'push-job'; change: AgentJobChangeApi }
  | { type: 'push-thread'; change: AgentThreadChangeApi }
  | { type: 'push-hint'; kind: AgentChangeHint; id: string; usage?: AgentJobUsageApi }
  | { type: 'push-live'; live: boolean };

function holdChangeStream(relay: AccountLink | null): () => void {
  resetAgentPush();
  const tell = (message: PushRelay) => relay?.post(message);
  let grace: ReturnType<typeof setTimeout> | undefined;
  const endGrace = () => {
    clearTimeout(grace);
    grace = undefined;
  };
  const stopLive = () => {
    endGrace();
    setAgentPushLive(false);
    tell({ type: 'push-live', live: false });
  };
  const controller = new AbortController();
  void streamAgentChanges({
    signal: controller.signal,
    onSync: (nowLive, quietMs) => {
      endGrace();
      setAgentPushLive(nowLive);
      receiveSync(quietMs);
      tell({ type: 'push-sync', live: nowLive, quietMs });
    },
    onJob: (change) => {
      receiveJobChange(change);
      tell({ type: 'push-job', change });
    },
    onThread: (change) => {
      receiveThreadChange(change);
      tell({ type: 'push-thread', change });
    },
    onHint: (kind, id, usage) => {
      receiveHint(kind, id, usage);
      tell({ type: 'push-hint', kind, id, usage });
    },
    // A routine end says hello again within the grace. Retries that fail within it do not extend
    // it.
    onDisconnect: () => {
      if (isAgentPushLive()) grace ??= setTimeout(stopLive, PUSH_LIVE_GRACE_MS);
    },
  }).then(() => {
    // Given up for good: nothing will say hello again.
    if (!controller.signal.aborted) stopLive();
  });
  const unlisten = relay?.listen((message) => {
    if (message.type === 'join') tell({ type: 'push-live', live: isAgentPushLive() });
  });
  return () => {
    controller.abort();
    endGrace();
    unlisten?.();
    resetAgentPush();
  };
}

function followChangeStream(link: AccountLink): () => void {
  resetAgentPush();
  const unlisten = link.listen((received: AccountMessage) => {
    const message = received as PushRelay | { type: 'leader' };
    if (message.type === 'push-sync') {
      setAgentPushLive(message.live);
      // Each tab opened at its own time, so each decides for itself.
      receiveSync(message.quietMs);
    } else if (message.type === 'push-job') receiveJobChange(message.change);
    else if (message.type === 'push-thread') receiveThreadChange(message.change);
    else if (message.type === 'push-hint') receiveHint(message.kind, message.id, message.usage);
    else if (message.type === 'push-live') setAgentPushLive(message.live);
    // A tab that took over pushes nothing until its own stream says hello.
    else if (message.type === 'leader') setAgentPushLive(false);
  });
  link.post({ type: 'join' });
  return () => {
    unlisten();
    resetAgentPush();
  };
}

/**
 * Hold the signed-in owner's change stream for every tab of the account: one tab holds it and
 * relays it (`accountLeader.ts`), or each its own where the browser cannot coordinate tabs.
 */
export function useAgentChangeStream(userId: string | undefined): void {
  const link = useAccountLink(userId);
  const role = useAccountRole(link);
  useEffect(() => {
    if (!userId || !link || !role) return undefined;
    if (role === 'follower') return followChangeStream(link);
    return holdChangeStream(role === 'leader' ? link : null);
  }, [userId, link, role]);
}
