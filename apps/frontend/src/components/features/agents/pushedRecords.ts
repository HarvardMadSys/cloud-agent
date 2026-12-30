'use client';

// What this tab has been told by the owner's change stream: whether pushes are flowing, the newest
// value of each pushed job and conversation, and a batched "these records changed" signal. Lists
// poll much slower while pushes flow.
import { useSyncExternalStore } from 'react';

import type { AgentJobApi, AgentJobUsageApi } from '@/lib/api/agents';
import type {
  AgentChangeHint,
  AgentJobChangeApi,
  AgentThreadChangeApi,
} from '@/lib/api/agentChanges';
import { dropOpeningReads, endOpening, onOpeningReadLost } from '@/lib/api/openingReads';

import { isActiveJobState } from './conversationJob';

/** How a list re-reads while pushes flow: a backstop. */
export const PUSH_FALLBACK_POLL_MS = 60_000;
/**
 * How often the questions of a conversation that is not on screen are read while no pushes flow:
 * for a sidebar row, a notification.
 */
export const QUESTION_BACKGROUND_POLL_MS = 12_000;
/** Changes that land together are delivered together, so a list reads once. */
export const PUSH_BATCH_MS = 300;
export interface AgentRecordsChange {
  jobs: AgentJobChangeApi[];
  threads: AgentThreadChangeApi[];
  /**
   * Conversations in `threads` whose pushes in this batch moved only their activity time, as each
   * stored answer does, so a page can skip reading them again.
   */
  activityOnly: string[];
  usage: string[];
  /** The newest usage sent for those jobs. A job in `usage` without one here is read again. */
  usageValues: Record<string, AgentJobUsageApi>;
  /** Conversations whose waiting messages, or whether their turn can take one, changed. */
  queues: string[];
  /** Conversations whose native pending-question set changed. */
  questionThreads: string[];
  /** Changes may have been missed: read again rather than trust patches. */
  resync: boolean;
}

const HINT_FIELD = {
  usage: 'usage',
  queue: 'queues',
  question: 'questionThreads',
} as const satisfies Record<AgentChangeHint, keyof AgentRecordsChange>;

let live = false;
const liveListeners = new Set<() => void>();
const recordListeners = new Set<(change: AgentRecordsChange) => void>();
const latestJobs = new Map<string, AgentJobChangeApi>();
const latestThreads = new Map<string, AgentThreadChangeApi>();

type Flat = string | number | boolean | null | undefined;

/**
 * `onlyActivityMoved` compares pushes with `===`; a field that is not a flat value fails to
 * compile here.
 */
type ComparedThread<T extends { [K in keyof T]: Flat } = AgentThreadChangeApi> = T;

/** What each conversation's last push showed, since the last gap. */
const shownThreads = new Map<string, ComparedThread>();
let pending: AgentRecordsChange | null = null;
let flushTimer: ReturnType<typeof setTimeout> | null = null;

function flush(): void {
  flushTimer = null;
  const change = pending;
  pending = null;
  if (!change) return;
  for (const listener of [...recordListeners]) listener(change);
}

function queue(update: (change: AgentRecordsChange) => void): void {
  pending ??= {
    jobs: [],
    threads: [],
    activityOnly: [],
    usage: [],
    usageValues: {},
    queues: [],
    questionThreads: [],
    resync: false,
  };
  update(pending);
  flushTimer ??= setTimeout(flush, PUSH_BATCH_MS);
}

function newer<T extends { id: string; revision?: number; deleted?: boolean }>(
  held: Map<string, T>,
  change: T,
): boolean {
  if (change.deleted) {
    held.set(change.id, change);
    return true;
  }
  const known = held.get(change.id);
  if (known?.deleted) return false;
  if (known?.revision !== undefined && (change.revision ?? -1) <= known.revision) return false;
  held.set(change.id, change);
  return true;
}

export function isAgentPushLive(): boolean {
  return live;
}

export function setAgentPushLive(next: boolean): void {
  if (live === next) return;
  live = next;
  for (const listener of [...liveListeners]) listener();
}

export function onAgentPushLiveChanged(listener: () => void): () => void {
  liveListeners.add(listener);
  return () => liveListeners.delete(listener);
}

/** Whether pushes are flowing in this tab, or reconnecting within `PUSH_LIVE_GRACE_MS`. */
export function useAgentPushLive(): boolean {
  return useSyncExternalStore(onAgentPushLiveChanged, isAgentPushLive, () => false);
}

export function onAgentRecordsChanged(listener: (change: AgentRecordsChange) => void): () => void {
  recordListeners.add(listener);
  return () => recordListeners.delete(listener);
}

export function receiveJobChange(change: AgentJobChangeApi): void {
  if (newer(latestJobs, change)) queue((batch) => batch.jobs.push(change));
}

export function receiveThreadChange(change: AgentThreadChangeApi): void {
  if (!newer(latestThreads, change)) return;
  const activity = onlyActivityMoved(shownThreads.get(change.id), change);
  shownThreads.set(change.id, change);
  queue((batch) => {
    const first = !batch.threads.some((thread) => thread.id === change.id);
    batch.threads.push(change);
    if (!activity) batch.activityOnly = batch.activityOnly.filter((id) => id !== change.id);
    else if (first) batch.activityOnly.push(change.id);
  });
}

const ACTIVITY_FIELDS: ReadonlySet<string> = new Set(['revision', 'updated_at']);

/**
 * Whether `change` moved the activity time `shown` had and nothing else. Each write moves the
 * revision by one, so a push further on than one merged an answer with another write, and is not
 * an answer's.
 */
function onlyActivityMoved(shown: ComparedThread | undefined, change: ComparedThread): boolean {
  if (!shown || shown.deleted || change.deleted) return false;
  if (shown.revision === undefined || change.revision !== shown.revision + 1) return false;
  if (!change.updated_at || change.updated_at === shown.updated_at) return false;
  const fields = new Set([...Object.keys(shown), ...Object.keys(change)]);
  return [...fields].every(
    (field) =>
      ACTIVITY_FIELDS.has(field) ||
      shown[field as keyof ComparedThread] === change[field as keyof ComparedThread],
  );
}

export function receiveHint(kind: AgentChangeHint, id: string, usage?: AgentJobUsageApi): void {
  queue((batch) => {
    const ids = batch[HINT_FIELD[kind]];
    if (!ids.includes(id)) ids.push(id);
    if (kind !== 'usage') return;
    // The last word wins: a later "read it again" replaces an earlier value.
    if (usage) batch.usageValues[id] = usage;
    else delete batch.usageValues[id];
  });
}

/**
 * How long ago this page was opened, so no read it holds is older. One clock can stop while the
 * computer sleeps and the other can be set back: the longer time holds.
 */
function pageAgeMs(): number {
  return Math.max(performance.now(), Date.now() - performance.timeOrigin);
}

/**
 * The stream is up, or changes were missed: everything is read again. Not when nothing changed for
 * the last `quietMs` and the page was opened within them: its first reads are then still right, and
 * later changes are pushed. If one of those reads is lost, everything is read again after all.
 */
export function receiveSync(quietMs = 0): void {
  if (endOpening() && pageAgeMs() < quietMs) {
    onOpeningReadLost(resync);
    return;
  }
  dropOpeningReads();
  resync();
}

function resync(): void {
  // Pushes may have been missed, so the next one is compared with nothing.
  shownThreads.clear();
  queue((batch) => {
    batch.resync = true;
  });
}

/**
 * Lay the newest pushed values over a job read from the API; each row's revision says which is
 * newer. A push never ends a turn that is still active in the read: that turn's own event stream
 * does, after delivering its last events.
 */
export function overlayPushed(job: AgentJobApi): AgentJobApi {
  let result = job;
  const pushedJob = latestJobs.get(job.id);
  if (
    pushedJob?.revision !== undefined &&
    !pushedJob.deleted &&
    pushedJob.revision > job.revision &&
    pushedJob.state !== undefined &&
    !(isActiveJobState(job.state) && !isActiveJobState(pushedJob.state))
  ) {
    result = {
      ...result,
      revision: pushedJob.revision,
      state: pushedJob.state,
      conversation_state: pushedJob.conversation_state ?? result.conversation_state,
      waiting_for_sign_in: pushedJob.waiting_for_sign_in ?? result.waiting_for_sign_in,
      published_pr_url: pushedJob.published_pr_url ?? null,
    };
  }
  const pushedThread = latestThreads.get(job.thread_id);
  if (
    pushedThread?.revision !== undefined &&
    !pushedThread.deleted &&
    pushedThread.revision > job.thread_revision &&
    pushedThread.title !== undefined
  ) {
    result = {
      ...result,
      thread_revision: pushedThread.revision,
      title: pushedThread.title,
      title_source: pushedThread.title_source ?? result.title_source,
    };
  }
  return result;
}

/**
 * Whether `candidate` is an older read of a job's usage than `shown`, by their snapshots'
 * versions.
 */
export function isOlderUsage(
  candidate: AgentJobUsageApi,
  shown: AgentJobUsageApi | null | undefined,
): boolean {
  return Boolean(candidate.version && shown?.version && candidate.version < shown.version);
}

/** Forget everything this tab was told; for a new account and for tests. */
export function resetAgentPush(): void {
  if (flushTimer) clearTimeout(flushTimer);
  flushTimer = null;
  pending = null;
  latestJobs.clear();
  latestThreads.clear();
  shownThreads.clear();
  dropOpeningReads();
  setAgentPushLive(false);
}
