'use client';

import { useEffect, useRef, useState } from 'react';
import { getAgentJobGitMetadata, type AgentGitWorkspaceMetadataApi } from '@/lib/api/agents';
import { reconnectDelay } from '@/lib/api/reconnect';
import { pollWhileVisible } from '@/lib/visiblePolling';
import { mayPass } from '../readFailures';
import { nextWorkspaceRead, onWorkspaceGitNews } from './workspaceGitNews';

/**
 * Until one answers, a task's failed reads are made again this many times, the ceiling of the pause
 * before it doubling from the first: for one to two minutes, which a deploy's restarts fit in.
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
  /** The number of the read (`nextWorkspaceRead`); a status the page mounted with has none. */
  read?: number;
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

/** Whether both answers are of one revision of the workspace. */
function sameRevision(earlier: TurnGitRead, next: TurnGitRead): boolean {
  return Boolean(next.value?.revision) && earlier.value?.revision === next.value?.revision;
}

/**
 * Whether the panel's full read already gave the files of `next`, which then stay as they are: a
 * status names both ends of a rename, which the panel shows as one file.
 */
function alreadyRead(earlier: TurnGitRead, next: TurnGitRead): boolean {
  if (!earlier.full || !earlier.value || !next.value) return false;
  if (!next.full) return sameRevision(earlier, next);
  return (
    earlier.value.available === next.value.available &&
    earlier.value.revision === next.value.revision &&
    earlier.value.change_count === next.value.change_count
  );
}

/** What is known once `next` has come: the answer to the read that began last, whenever it came. */
function newest(earlier: TurnGitRead | undefined, next: TurnGitRead, state: string): TurnGitRead {
  if (!earlier || earlier.threadId !== next.threadId) return next;
  if (keepsEarlier(earlier, next, state)) return earlier;
  const held = earlier.read ?? 0;
  const read = Math.max(held, next.read ?? 0);
  if (alreadyRead(earlier, next)) return read === held ? earlier : { ...earlier, read };
  // The panel's view of the same revision, however old, only counts its files better.
  if (next.full && sameRevision(earlier, next)) return { ...next, read };
  return read === held ? earlier : next;
}

/** The failed status reads of a task since one was answered. */
interface Failures {
  threadId: string | undefined;
  count: number;
}

/**
 * Read the status of `jobId`'s workspace, again after a pause while it fails, then once each time
 * the window has focus again. `settle` gets the answer with the number of its read. A failure has
 * the number of the first read, so that it takes away no count that the panel has made since.
 */
function readStatus(
  jobId: string,
  failures: Failures,
  settle: (value: AgentGitWorkspaceMetadataApi | null, read: number) => void,
): () => void {
  let ended = false;
  let first: number | undefined;
  let retry: ReturnType<typeof pollWhileVisible> | undefined;
  const readNow = () => {
    if (retry) retry.now();
    else retry = pollWhileVisible(readOnce);
  };
  const end = () => {
    ended = true;
    retry?.();
    window.removeEventListener('focus', readNow);
  };
  /** The pause before the next read, or null to wait for the window's focus. */
  const readOnce = async (): Promise<number | null> => {
    const read = nextWorkspaceRead();
    first ??= read;
    try {
      const value = await getAgentJobGitMetadata(jobId);
      if (ended) return null;
      failures.count = 0;
      settle(value, read);
      end();
      return null;
    } catch (cause) {
      if (ended) return null;
      settle(null, first);
      if (!mayPass(cause)) {
        end();
        return null;
      }
    }
    failures.count += 1;
    if (failures.count > STATUS_RETRIES) return null;
    return reconnectDelay(STATUS_RETRY_MIN_MS * 2 ** (failures.count - 1));
  };
  void readOnce().then((delay) => {
    if (ended) return;
    if (delay !== null) retry = pollWhileVisible(readOnce, delay);
    window.addEventListener('focus', readNow);
  });
  return end;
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
  const failures = useRef<Failures>({ threadId, count: 0 });
  useEffect(() => {
    if (!active || !jobId || !state) return undefined;
    // A reload during an outage goes on with the retries that are left.
    if (failures.current.threadId !== threadId) failures.current = { threadId, count: 0 };
    const take = (next: TurnGitRead) => setRead((earlier) => newest(earlier, next, state));
    const stopReading = readStatus(jobId, failures.current, (value, number) =>
      take({ jobId, threadId, value, read: number }),
    );
    const stopListening = onWorkspaceGitNews((news) => {
      if (news.threadId !== threadId) return;
      if (!news.found) {
        setTouches((count) => count + 1);
        return;
      }
      const { jobId: readBy, status, read: number } = news.found;
      take({ jobId: readBy, threadId, value: status, full: true, read: number });
    });
    return () => {
      stopListening();
      stopReading();
    };
  }, [active, jobId, state, threadId, tick, touches]);
  return read?.threadId === threadId ? read?.value : undefined;
}
