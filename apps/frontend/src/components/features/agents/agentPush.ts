'use client';

// What this tab has been told by the owner's change stream, shared by every
// list and page in it: whether pushes are flowing, the newest value of each
// pushed job and conversation, and a batched "these records changed" signal.
//
// Lists answer the signal by reading their page again; an open conversation
// patches the fields it was sent, and its usage line shows the usage it was
// sent. Either way the clocks they used to read on stay, much slower, for when
// pushes are not flowing.
import { useEffect, useSyncExternalStore } from 'react';

import type { AgentJobApi, AgentJobUsageApi } from '@/lib/api/agents';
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
import { isActiveJobState } from './conversationJob';

/** How a list re-reads while pushes flow: a backstop, not the way it learns. */
export const PUSH_FALLBACK_POLL_MS = 60_000;
/** Changes that land together are delivered together, so a list reads once. */
export const PUSH_BATCH_MS = 300;
/**
 * How long a dropped stream still counts as live while it reconnects.
 *
 * The server ends every stream within its cap, about every 14 minutes, and the
 * tab says hello again a second or so later. That hello has every list read
 * again anyway, so a reconnect within the grace leaves `live` alone; a stream
 * still down at its end is not live.
 */
export const PUSH_LIVE_GRACE_MS = 5_000;

export interface AgentRecordsChange {
  jobs: AgentJobChangeApi[];
  threads: AgentThreadChangeApi[];
  /**
   * Conversations in `threads` whose pushes in this batch moved only their
   * activity time, as each stored answer does: a page that reads a
   * conversation's rows for what a push leaves out can skip these.
   *
   * A goal written elsewhere moves the activity time too, but also the goal's
   * revision, so it is never one. Nor is a push more than one revision on from
   * the last: it merged an answer with another write, which may have changed
   * what the push leaves out. Nor is the first push for a conversation, or the
   * first after a gap: there is nothing to compare it with.
   */
  activityOnly: string[];
  /** Jobs whose usage changed. */
  usage: string[];
  /**
   * The newest usage sent for those jobs, by job. A job in `usage` without one
   * here is read again.
   */
  usageValues: Record<string, AgentJobUsageApi>;
  /** Conversations whose waiting messages changed. */
  queues: string[];
  /** Jobs whose tool calls awaiting approval changed. */
  mcp: string[];
  /** Conversations whose native pending-question set changed. */
  questionThreads: string[];
  /** Changes may have been missed: read again rather than trust patches. */
  resync: boolean;
}

const HINT_FIELD = {
  usage: 'usage',
  queue: 'queues',
  mcp: 'mcp',
  question: 'questionThreads',
} as const satisfies Record<AgentChangeHint, keyof AgentRecordsChange>;

let live = false;
const liveListeners = new Set<() => void>();
const recordListeners = new Set<(change: AgentRecordsChange) => void>();
const latestJobs = new Map<string, AgentJobChangeApi>();
const latestThreads = new Map<string, AgentThreadChangeApi>();

/** A value `===` compares whole. */
type Flat = string | number | boolean | null | undefined;

/**
 * A conversation's push as `onlyActivityMoved` compares it: field by field,
 * with `===`. That is enough only while every field is a flat value, and a
 * field that is not one fails to compile here.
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
    mcp: [],
    questionThreads: [],
    resync: false,
  };
  update(pending);
  flushTimer ??= setTimeout(flush, PUSH_BATCH_MS);
}

/** Keep `change` only if it is newer than what this tab already holds. */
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

/** Call `listener` whenever `isAgentPushLive` changes. Returns the function that stops. */
export function onAgentPushLiveChanged(listener: () => void): () => void {
  liveListeners.add(listener);
  return () => liveListeners.delete(listener);
}

/**
 * Whether pushes are flowing in this tab, or reconnecting within
 * `PUSH_LIVE_GRACE_MS`; lists poll slowly while they are.
 */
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

/** What a conversation's push says about when it was last active, and nothing else. */
const ACTIVITY_FIELDS: ReadonlySet<string> = new Set(['revision', 'updated_at']);

/**
 * Whether `change` moved the activity time `shown` had, and showed nothing new besides.
 *
 * Each stored answer moves its conversation's revision by exactly one. A write
 * that changes nothing the push shows, such as the queue resumed while a turn
 * runs, moves it too: a push further on than one merged an answer with
 * another write, and is not an answer's.
 */
function onlyActivityMoved(shown: ComparedThread | undefined, change: ComparedThread): boolean {
  if (!shown || shown.deleted || change.deleted) return false;
  if (shown.revision === undefined || change.revision !== shown.revision + 1) return false;
  if (!change.updated_at || change.updated_at === shown.updated_at) return false;
  const fields = new Set([...Object.keys(shown), ...Object.keys(change)]);
  return [...fields].every(
    (field) =>
      ACTIVITY_FIELDS.has(field) ||
      // `===` compares each field whole: `ComparedThread` holds flat values only.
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

export function receiveSync(): void {
  // Pushes may have been missed, so the next one is compared with nothing.
  shownThreads.clear();
  queue((batch) => {
    batch.resync = true;
  });
}

/**
 * Lay the newest pushed values over a job read from the API.
 *
 * A read that left before a change and arrived after its push must not put the
 * old title or state back; each row's revision says which of the two is newer.
 *
 * A push never ends a turn that is still active in the read. That turn's own
 * event stream does, after delivering its last events, and the reload it ends
 * with brings everything the push carried: ending it here would close that
 * stream before them.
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
 * Whether `candidate` is an older read of a job's usage than `shown`.
 *
 * A read the tab asked for and one it was pushed can arrive in either order;
 * each carries its snapshot's version, and the greater saw everything the
 * lesser did. Without versions on both, nothing is known to be older.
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
  setAgentPushLive(false);
}

/** What the tab leading an account tells its other tabs about the stream. */
type PushRelay =
  | { type: 'push-sync'; live: boolean }
  | { type: 'push-job'; change: AgentJobChangeApi }
  | { type: 'push-thread'; change: AgentThreadChangeApi }
  | { type: 'push-hint'; kind: AgentChangeHint; id: string; usage?: AgentJobUsageApi }
  | { type: 'push-live'; live: boolean };

/** Hold the stream in this tab, and tell the account's other tabs what it says. */
function holdChangeStream(relay: AccountLink | null): () => void {
  resetAgentPush();
  const tell = (message: PushRelay) => relay?.post(message);
  let grace: ReturnType<typeof setTimeout> | undefined;
  const endGrace = () => {
    clearTimeout(grace);
    grace = undefined;
  };
  // This tab and every one following it stop being live together.
  const stopLive = () => {
    endGrace();
    setAgentPushLive(false);
    tell({ type: 'push-live', live: false });
  };
  const controller = new AbortController();
  void streamAgentChanges({
    signal: controller.signal,
    onSync: (nowLive) => {
      endGrace();
      setAgentPushLive(nowLive);
      receiveSync();
      tell({ type: 'push-sync', live: nowLive });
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
    // A routine end says hello again within the grace, and the pollers keyed
    // on `live` would otherwise each read twice more for nothing. The grace
    // runs from the first drop: retries that fail within it do not extend it.
    onDisconnect: () => {
      if (isAgentPushLive()) grace ??= setTimeout(stopLive, PUSH_LIVE_GRACE_MS);
    },
  }).then(() => {
    // Given up for good: nothing will say hello again.
    if (!controller.signal.aborted) stopLive();
  });
  // A tab that starts following asks whether pushes are flowing. During a
  // grace it is told they are, and told otherwise with the rest if it runs out.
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

/** Take what the leading tab's stream says as if this tab had heard it. */
function followChangeStream(link: AccountLink): () => void {
  resetAgentPush();
  const unlisten = link.listen((received: AccountMessage) => {
    const message = received as PushRelay | { type: 'leader' };
    if (message.type === 'push-sync') {
      setAgentPushLive(message.live);
      receiveSync();
    } else if (message.type === 'push-job') receiveJobChange(message.change);
    else if (message.type === 'push-thread') receiveThreadChange(message.change);
    else if (message.type === 'push-hint') receiveHint(message.kind, message.id, message.usage);
    else if (message.type === 'push-live') setAgentPushLive(message.live);
    // A tab that took over pushes nothing until its own stream says hello,
    // and that hello has every tab read its lists again. A takeover follows a
    // tab closing or crashing, not the stream's routine end: it has no grace.
    else if (message.type === 'leader') setAgentPushLive(false);
  });
  link.post({ type: 'join' });
  return () => {
    unlisten();
    resetAgentPush();
  };
}

/**
 * Hold the signed-in owner's change stream for every tab of the account.
 *
 * Mounted once by the agents shell. One tab per account holds the stream and
 * relays it to the others (`accountLeader.ts`); where the browser cannot
 * coordinate tabs, each tab holds its own. Where the deployment pushes nothing
 * the stream ends at once and every list keeps its own clock.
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
