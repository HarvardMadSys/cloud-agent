'use client';

import { useEffect, useState } from 'react';
import { getAgentJobGitMetadata, type AgentGitWorkspaceMetadataApi } from '@/lib/api/agents';
import { reconnectDelay } from '@/lib/api/reconnect';
import { pollWhileVisible } from '@/lib/visiblePolling';
import { mayPass } from '../readFailures';
import { onWorkspaceGitNews } from './workspaceGitNews';

/**
 * A failed read is made again this many times, the ceiling of the pause before it doubling from the
 * first: for one to two minutes, which a deploy's restarts fit in.
 */
const STATUS_RETRIES = 6;
const STATUS_RETRY_MIN_MS = 2_000;

export interface TurnGitRead {
  jobId: string;
  threadId: string | undefined;
  /** `null` when the read failed. */
  value: AgentGitWorkspaceMetadataApi | null;
  /** The Git panel's full read found it, and shows the same files. */
  full?: boolean;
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
 * Whether `read` is of the revision that the panel has read in full. That read's files stay: a
 * status names both ends of a rename, which the panel shows as one file.
 */
function alreadyRead(earlier: TurnGitRead | undefined, read: TurnGitRead) {
  const before = earlier?.full && earlier.threadId === read.threadId ? earlier.value : null;
  if (!before || !read.value || before.revision !== read.value.revision) return false;
  return read.full ? before.change_count === read.value.change_count : Boolean(before.revision);
}

/**
 * Read the status of `jobId`'s workspace, again after a pause while it fails, then once each time
 * the window has focus again. `settle` gets the answer, and `null` for each failure until the
 * panel has read the files, which leaves them counted.
 */
function readStatus(jobId: string, settle: (value: AgentGitWorkspaceMetadataApi | null) => void) {
  let ended = false;
  let counted = false;
  let failures = 0;
  let retry: ReturnType<typeof pollWhileVisible> | undefined;
  const readNow = () => retry?.now();
  const end = () => {
    ended = true;
    retry?.();
    window.removeEventListener('focus', readNow);
  };
  const read = async (): Promise<number | null> => {
    let value: AgentGitWorkspaceMetadataApi | null = null;
    let again = false;
    try {
      value = await getAgentJobGitMetadata(jobId);
    } catch (cause) {
      again = mayPass(cause);
    }
    if (ended) return null;
    if (value || !counted) settle(value);
    if (!again) end();
    failures += 1;
    if (!again || failures > STATUS_RETRIES) return null;
    return reconnectDelay(STATUS_RETRY_MIN_MS * 2 ** (failures - 1));
  };
  void read().then((delay) => {
    if (ended || delay === null) return;
    retry = pollWhileVisible(read, delay);
    window.addEventListener('focus', readNow);
  });
  return {
    end,
    panelCounted: () => {
      counted = true;
    },
  };
}

/**
 * The live workspace's Git status as the turn `jobId` reads it: `undefined` until a turn of its
 * conversation has been read, `null` when the read failed. The Git panel's own reads count too, and
 * a terminal may have changed the files (`workspaceGitNews`).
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
  /** The status the page already has as it mounts, of this turn or an earlier one. */
  start?: TurnGitRead;
}): AgentGitWorkspaceMetadataApi | null | undefined {
  const [read, setRead] = useState(start);
  /** How often the files may have changed without a turn. */
  const [touches, setTouches] = useState(0);
  useEffect(() => {
    if (!active || !jobId || !state) return undefined;
    const take = (next: TurnGitRead) =>
      setRead((earlier) =>
        keepsEarlier(earlier, next, state) || alreadyRead(earlier, next) ? earlier : next,
      );
    const reading = readStatus(jobId, (value) => take({ jobId, threadId, value }));
    const stopListening = onWorkspaceGitNews((news) => {
      if (news.threadId !== threadId) return;
      if (!news.found) {
        setTouches((count) => count + 1);
        return;
      }
      reading.panelCounted();
      take({ jobId: news.found.jobId, threadId, value: news.found.status, full: true });
    });
    return () => {
      stopListening();
      reading.end();
    };
  }, [active, jobId, state, threadId, tick, touches]);
  return read?.threadId === threadId ? read?.value : undefined;
}
