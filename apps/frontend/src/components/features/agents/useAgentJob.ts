'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  endsEvents,
  getAgentJob,
  listAllAgentThreadEvents,
  streamAgentJob,
} from '@/lib/api/agents';
import type {
  AgentJobApi,
  AgentThreadApi,
  AgentThreadEventApi,
  AgentThreadEventsPage,
} from '@/lib/api/agents';
import { createDisplayJobAdapter } from './adapt/jobAdapter';
import { useStreamLog } from './conversation/useStreamLog';
import {
  resumeAfter,
  staysWhole,
  usableLog,
  withWholePrompts,
  type HeldThreadLog,
} from './conversation/threadHistory';
import { useThreadHistory, type ThreadHistoryControl } from './conversation/useThreadHistory';
import { useAgentReads } from './AgentReadProvider';
import { announceAgentSessionsChanged, onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { pause, reconnectDelay, StreamRefusedError } from '@/lib/api/reconnect';
import { onRetryReads, readAnswered, readFailed } from '@/lib/api/serverReach';
import { pollWhileVisible } from '@/lib/visiblePolling';
import { earlyEvents } from './earlyEvents';
import { jobReadError } from './readFailures';
import { takesTaskAway, useKeepShownTask, useTaskStart } from './shownTaskState';
import type { AgentJob } from './types';
import { isActiveJobState, isActiveConversationState } from './conversationJob';
import { hasActiveGoal } from './goal/liveWork';
import { applyAgentLifecycleEvent } from './agentLifecycle';
import { leavingFor, restLeft, taskOpeningSeq } from './taskOpening';
import { preserveResolvedTaskTitle, taskTitleNeedsGeneration } from './taskTitles';
import { overlayPushed, PUSH_FALLBACK_POLL_MS, useAgentPushLive } from './agentPush';
import { usePushedJobReads } from './usePushedJobReads';
import { useTurnGitMetadata } from './workspace/useTurnGitMetadata';

/**
 * Bounds of the ceiling of the pause before a turn's event stream is opened again; each pause is
 * random in its upper half (`reconnectDelay`).
 */
export const STREAM_RETRY_MIN_MS = 1_000;
export const STREAM_RETRY_MAX_MS = 30_000;

/**
 * Whether a read says that the turn on screen, still active here, has ended. Such a read is not
 * applied while the turn's stream is open: the stream ends it after delivering its last events,
 * and applying the read would close the stream before them.
 */
function endsStreamingTurn(current: AgentJobApi | null, latest: AgentJobApi): boolean {
  return (
    current?.id === latest.id && isActiveJobState(current.state) && !isActiveJobState(latest.state)
  );
}

/** How far a turn's row had got when it was read. */
type RowRead = Pick<AgentJobApi, 'id' | 'revision' | 'thread_revision'>;

/**
 * Whether `row` is from before `last`. The poll, the pushes and the full read each ask by
 * themselves, so an answer can arrive after a newer one. A row at the same revisions is not older:
 * they do not count what comes from beside it, such as the sandbox or the conversation's other
 * turns.
 */
function isOlderRow(row: AgentJobApi, last: RowRead | null): boolean {
  if (last?.id !== row.id) return false;
  return row.revision < last.revision || row.thread_revision < last.thread_revision;
}

/**
 * Read the turn's row on an interval and when the page is shown again: one read at a time, none
 * while the page is hidden, and none applied after the conversation is read again.
 */
function pollRow(
  jobId: string,
  {
    intervalMs,
    limit = Infinity,
    generation,
  }: { intervalMs: number; limit?: number; generation: { readonly current: number } },
  apply: (latest: AgentJobApi) => void,
): () => void {
  const version = generation.current;
  let requests = 0;
  return pollWhileVisible(
    async (signal) => {
      requests += 1;
      const latest = await getAgentJob(jobId).catch(() => null);
      if (latest && !signal.aborted && generation.current === version) apply(latest);
      return requests < limit ? intervalMs : null;
    },
    intervalMs,
    { everyReturn: true },
  );
}

/** The turn whose log was last read in full, and how far its stream has got since. */
export interface LoadedTurn {
  jobId: string;
  reads: ReturnType<typeof useAgentReads>;
  cursor: number;
  /** Every event of that turn is in the log: it had ended when read, or its stream said so. */
  ended: boolean;
}

/**
 * The last turn whose events are all in the log. While a later turn is read, the turns up to it
 * stay as they were drawn.
 */
function lastTurnRead(
  loaded: LoadedTurn | null,
  reads: LoadedTurn['reads'],
  thread: AgentThreadApi | null,
): number {
  if (loaded?.reads !== reads) return 0;
  const turnNo = thread?.jobs.find((job) => job.id === loaded.jobId)?.turn_no;
  if (turnNo === undefined) return 0;
  return loaded.ended ? turnNo : turnNo - 1;
}

/** One job, its event log, and its patch, kept live over SSE. */
export function useAgentJob(
  jobId: string,
  {
    active = true,
    hideForkedHistory = false,
    keepShown = false,
    onNewerTurn,
  }: {
    active?: boolean;
    hideForkedHistory?: boolean;
    /**
     * Keep the task when it is left, and start from the one kept (`shownTasks`): it shows from the
     * first render, and is read again as a reload reads it.
     */
    keepShown?: boolean;
    /**
     * Called with the conversation's newest turn when `jobId` is an earlier one; nothing of the
     * earlier turn is published and loading stays on.
     */
    onNewerTurn?: (newestJobId: string) => void;
  } = {},
): {
  job: AgentJob | null;
  /** Every turn's stored stream, unfolded. */
  events: AgentThreadEventApi[];
  /** The conversation's turn rows, as the API returned them. */
  threadJobs: AgentJobApi[];
  history?: ThreadHistoryControl;
  loading: boolean;
  error: string | null;
  reload: () => void;
  /** From now on, read the log with every piece of its answers, and again if it lacks some. */
  readWhole: () => void;
} {
  const reads = useAgentReads();
  const start = useTaskStart(jobId, reads, keepShown);
  const [api, setApi] = useState<AgentJobApi | null>(start.api);
  const { log, ops: stream } = useStreamLog(jobId, start.heldLog?.events);
  const [thread, setThread] = useState<AgentThreadApi | null>(start.thread);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const { readThread, history } = useThreadHistory(
    jobId,
    reads,
    thread,
    setThread,
    loading,
    start.read,
  );
  const seen = useRef<Map<number, AgentThreadEventApi>>(start.seen);
  const seenScope = useRef({ jobId: start.jobId, reads });
  const historyRead = useRef<{
    jobId: string;
    events: Map<number, AgentThreadEventApi>;
    lifecycleEvents: Map<number, AgentThreadEventApi>;
  } | null>(null);
  const generation = useRef(0);
  /**
   * The row on screen as the server sent it. The one drawn can have higher revisions, which a push
   * put there without the rest of its row.
   */
  const rowRead = useRef<RowRead | null>(null);
  // The conversation's log as of its last complete read: reading again reads only what was added
  // since and what could still change.
  const heldLog = useRef<HeldThreadLog | null>(start.heldLog);
  const wantsWhole = useRef(false);
  const loadedStreamCursor = useRef<LoadedTurn | null>(start.loaded);
  /** The prompts of the turns read here, by job id. The conversation has previews of long ones. */
  const prompts = useRef(start.prompts);
  const standing = useRef(start.standing);

  const moveToNewer = useRef(onNewerTurn);
  moveToNewer.current = onNewerTurn;

  const reload = useCallback(() => {
    reads.invalidate(jobId);
    generation.current += 1;
    setTick((value) => value + 1);
  }, [jobId, reads]);
  const readWhole = useCallback(() => {
    if (wantsWhole.current) return;
    wantsWhole.current = true;
    if (!heldLog.current?.whole) reload();
  }, [reload]);

  // A read the server did not answer leaves the page as it was, still loading, until
  // `serverReach.ts` asks for a retry.
  const unanswered = useRef(false);
  useEffect(
    () =>
      onRetryReads(() => {
        if (unanswered.current) reload();
      }),
    [reload],
  );

  useEffect(
    () =>
      onAgentSessionsChanged((change) => {
        if (!active || !jobId) return;
        // Until this job resolves, its conversation is unknown, so any change invalidates the
        // pending load.
        const threadId = api?.id === jobId ? api.thread_id : undefined;
        if (threadId && !change.threadIds.includes(threadId)) return;
        const { title } = change;
        if (threadId && change.titleSource === 'generated' && title !== undefined) {
          setApi((current) =>
            current && current.title_source !== 'manual'
              ? { ...current, title, title_source: 'generated' }
              : current,
          );
          return;
        }
        if (change.deleted) setApi(null);
        reload();
      }),
    [active, api?.id, api?.thread_id, jobId, reload],
  );

  useEffect(() => {
    if (!active || !jobId) return undefined;
    let cancelled = false;
    const controller = new AbortController();
    const requestGeneration = generation.current;
    const stale = () => cancelled || requestGeneration !== generation.current;
    if (seenScope.current.jobId !== jobId || seenScope.current.reads !== reads) {
      if (seenScope.current.reads !== reads) {
        setApi(null);
        stream.reset();
        setThread(null);
        heldLog.current = null;
        prompts.current.clear();
      }
      seen.current = new Map();
      seenScope.current = { jobId, reads };
    }
    const read = {
      jobId,
      events: new Map(seen.current),
      lifecycleEvents: new Map<number, AgentThreadEventApi>(),
    };
    let movedOn = false;
    unanswered.current = false;
    historyRead.current = read;
    setLoading(true);
    let progressive =
      loadedStreamCursor.current?.jobId !== jobId || loadedStreamCursor.current.reads !== reads;
    const publishPage = (page: AgentThreadEventApi[]) => {
      // A refresh keeps the complete transcript and its live appends visible until the replacement
      // snapshot is complete.
      if (!progressive || stale()) return;
      stream.merge(page);
      for (const event of page) if (event.job_id === jobId) seen.current.set(event.id, event);
    };

    // Nothing of the conversation is here yet, so its first events are asked for with it.
    const whole = wantsWhole.current;
    const unread = progressive && !whole && seen.current.size === 0 && !heldLog.current;
    const early = unread ? earlyEvents(reads, jobId, controller.signal) : undefined;
    /** Shows an ended turn whole, as a kept task is shown: the read after its row stands behind. */
    const showEarly = (page: AgentThreadEventsPage) => {
      if (stale()) return;
      publishPage(page.events);
      if (!endsEvents(page)) return;
      const cursor = page.events.findLast((event) => event.job_id === jobId)?.id ?? 0;
      loadedStreamCursor.current = { jobId, reads, cursor, ended: true };
      standing.current = 'kept';
      progressive = false;
    };

    // The turn's row is read before its events: a turn stores every event before it ends, so events
    // read after a row that says it ended are all of them.
    const openings = taskOpeningSeq();
    const readRows = () =>
      Promise.all([reads.getAgentJob(jobId), readThread(jobId, Boolean(moveToNewer.current))]);
    const readUnlessLeft = () => {
      controller.signal.throwIfAborted();
      return readRows();
    };
    // The page shows its kept copy meanwhile.
    const rest = standing.current === 'kept' ? restLeft() : 0;
    const rows = rest ? pause(rest, controller.signal).then(readUnlessLeft) : readRows();
    rows
      .then(async ([job, foundThread]) => {
        if (stale()) return null;
        const newest = foundThread?.current_job_id;
        if (moveToNewer.current && newest && newest !== jobId) {
          movedOn = true;
          moveToNewer.current(newest);
          return null;
        }
        const kept = usableLog(heldLog.current, foundThread, reads, whole);
        const after = kept?.after ?? 0;
        const first = whole ? undefined : reads.takeEvents(job, after);
        await early?.beside(job, first);
        if (stale()) return null;
        // The owner has clicked another task and the route has not moved yet.
        // This page draws that task's opening until it does, so the events and
        // everything the row would start here (git metadata, the stream) would
        // be read for a page nobody sees. Loading stays on, as for `movedOn`.
        if (leavingFor(jobId, openings)) {
          movedOn = true;
          return null;
        }
        prompts.current.set(job.id, job.task_prompt);
        // Keep a live same-turn row until the complete snapshot below can end it with all of its
        // final events.
        if (shownApi.current?.id !== jobId) rowRead.current = job;
        setApi((current) =>
          current?.id === jobId ? current : preserveResolvedTaskTitle(current, overlayPushed(job)),
        );
        const held = kept?.events ?? [];
        // The turn's row, its conversation and its log reach the page in one commit, so the turn
        // before it goes from the live view to the history once.
        if (progressive && seen.current.size === 0) {
          stream.open(held, new Set(foundThread?.jobs.map((row) => row.id)));
        }
        setThread(foundThread);
        const start = early?.show(showEarly);
        const added = await listAllAgentThreadEvents(jobId, {
          after,
          signal: controller.signal,
          onPage: (page) => {
            early?.drop();
            publishPage(page);
          },
          first: first ?? start,
          whole,
        });
        return [job, foundThread, [...held, ...added], staysWhole(kept, added, whole)] as const;
      })
      .then((snapshot) => {
        if (!snapshot || stale()) return;
        const [job, foundThread, foundEvents, hasPieces] = snapshot;
        // The stream stays open during a same-turn reload and its cursor has already advanced past
        // events the snapshot may lack, so keep them.
        const merged = new Map(foundEvents.map((event) => [event.id, event]));
        const replay = new Map(read.lifecycleEvents);
        for (const [id, event] of read.events) {
          if (!merged.has(id)) replay.set(id, event);
        }
        for (const [id, event] of read.events) merged.set(id, event);
        const completeEvents = [...merged.values()].sort((left, right) => left.id - right.id);
        heldLog.current = foundThread && {
          threadId: foundThread.thread_id,
          reads,
          events: completeEvents,
          // The rows as read before these events, not as a push or frame moved them since.
          after: resumeAfter(completeEvents, [job, ...foundThread.jobs]),
          whole: hasPieces,
        };
        if (historyRead.current === read) historyRead.current = null;
        const ownEvents = completeEvents.filter((event) => event.job_id === jobId);
        let cursor = 0;
        for (const event of ownEvents) cursor = Math.max(cursor, event.id);
        loadedStreamCursor.current = { jobId, reads, cursor, ended: !isActiveJobState(job.state) };
        let latest = overlayPushed(job);
        // An active row can predate a lifecycle frame received during this read. Apply new frames
        // in stream order, but leave a terminal row and a newer attempt alone.
        if (isActiveJobState(latest.state)) {
          for (const event of [...replay.values()].sort((a, b) => a.id - b.id)) {
            if (latest.current_attempt_id != null && event.attempt_id < latest.current_attempt_id)
              continue;
            latest = applyAgentLifecycleEvent(latest, event);
          }
        }
        // Meanwhile the turn may have been read by itself, and further on. Then only this row is
        // left out: nothing else writes the conversation, the log was read after this row, and the
        // row shown has had the stream's events.
        const older = isOlderRow(job, rowRead.current);
        if (!older) rowRead.current = job;
        setApi((current) =>
          older && current?.id === jobId ? current : preserveResolvedTaskTitle(current, latest),
        );
        stream.settle(completeEvents);
        setThread(foundThread);
        ownEvents.forEach((event) => seen.current.set(event.id, event));
        setError(null);
        standing.current = 'read';
        readAnswered();
      })
      .catch((cause: unknown) => {
        if (stale()) return;
        unanswered.current = readFailed(cause);
        if (unanswered.current) return;
        if (takesTaskAway(cause, { jobId, reads, standing })) setApi(null);
        setError(jobReadError(cause));
      })
      .finally(() => {
        early?.drop();
        if (historyRead.current === read) historyRead.current = null;
        if (cancelled || movedOn || unanswered.current) return;
        if (requestGeneration === generation.current) setLoading(false);
      });

    return () => {
      cancelled = true;
      controller.abort();
      if (historyRead.current === read) historyRead.current = null;
    };
  }, [active, jobId, reads, readThread, stream, tick]);

  // The previous turn's Git status stays on screen until the new turn has its own.
  const state = api?.id === jobId ? api.state : undefined;
  const gitMetadata = useTurnGitMetadata({
    active,
    jobId,
    threadId: api?.thread_id,
    state,
    tick,
    start: start.git,
  });

  // The stream opens only for a live turn and only after the history snapshot, so its stored
  // backlog is not transferred twice. A kept log is behind until it has been read again.
  const loadedCursor = loadedStreamCursor.current;
  const isLive =
    isActiveJobState(state) &&
    standing.current !== 'kept' &&
    loadedCursor?.jobId === jobId &&
    loadedCursor.reads === reads;
  const currentTurnNo =
    api?.turn_no ?? thread?.jobs.find((threadJob) => threadJob.id === jobId)?.turn_no ?? 1;
  // Whether this turn's own stream is open or opening. Only then is the end of the turn left to it.
  const streaming = useRef(false);
  const streamFailures = useRef(0);
  // The conversation was read because the stream could not connect, and that read may have failed
  // too: read once more when the server answers again.
  const readWhileDown = useRef(false);
  const [streamAttempt, setStreamAttempt] = useState(0);
  useEffect(() => {
    streamFailures.current = 0;
    readWhileDown.current = false;
  }, [jobId]);
  const shownApi = useRef<AgentJobApi | null>(null);
  useEffect(() => {
    shownApi.current = api;
  }, [api]);
  const applyRow = useCallback(
    (latest: AgentJobApi) => {
      // Until the turn asked for is read with its conversation, the page shows the one before it,
      // and this row alone would be drawn with that turn's events. A failed read is made again.
      if (shownApi.current && shownApi.current.id !== latest.id) {
        if (!historyRead.current) reload();
        return;
      }
      if (isOlderRow(latest, rowRead.current)) return;
      if (endsStreamingTurn(shownApi.current, latest)) {
        if (!streaming.current) reload();
        return;
      }
      rowRead.current = latest;
      setApi((current) =>
        endsStreamingTurn(current, latest)
          ? current
          : preserveResolvedTaskTitle(current, overlayPushed(latest)),
      );
    },
    [reload],
  );
  useEffect(() => {
    if (!active || !jobId || !isLive) return undefined;
    const controller = new AbortController();
    let finished = false;
    let failure: unknown;
    let retry: ReturnType<typeof setTimeout> | undefined;
    streaming.current = true;
    void streamAgentJob(jobId, {
      signal: controller.signal,
      lastEventId:
        loadedStreamCursor.current?.jobId === jobId && loadedStreamCursor.current.reads === reads
          ? loadedStreamCursor.current.cursor
          : 0,
      onOpen: () => {
        if (controller.signal.aborted || !readWhileDown.current) return;
        readWhileDown.current = false;
        reload();
      },
      onEvent: (event) => {
        if (controller.signal.aborted) return;
        streamFailures.current = 0;
        const threadEvent = { ...event, job_id: jobId, turn_no: currentTurnNo };
        if (historyRead.current?.jobId === jobId) {
          historyRead.current.events.set(event.id, threadEvent);
        }
        // The stream can replay across a reconnect, so dedupe on the server's event id.
        if (seen.current.has(event.id)) return;
        seen.current.set(event.id, threadEvent);
        if (loadedStreamCursor.current?.jobId === jobId)
          loadedStreamCursor.current.cursor = event.id;
        if (historyRead.current?.jobId === jobId) {
          historyRead.current.lifecycleEvents.set(event.id, threadEvent);
        }
        stream.queue(threadEvent);
        setApi((cur) => (cur?.id === jobId ? applyAgentLifecycleEvent(cur, event) : cur));
      },
      onFinished: () => {
        if (controller.signal.aborted) return;
        finished = true;
        streamFailures.current = 0;
        if (loadedStreamCursor.current?.jobId === jobId) loadedStreamCursor.current.ended = true;
        // Commit the frames received in this window before the reload replaces the log.
        stream.flush();
        reload();
      },
      onError: (error) => {
        failure = error;
      },
    })
      .catch(() => undefined)
      .then(() => {
        if (controller.signal.aborted || finished) return;
        streaming.current = false;
        const refusal = failure instanceof StreamRefusedError ? failure : undefined;
        // The stream could not connect, or failed. Read the conversation, which ends the turn if it
        // has ended, and open the stream again after a pause. After a 429, the cap on this
        // account's open streams, read only the turn's row rather than download its events on every
        // refusal.
        if (refusal?.statusCode === 429) {
          const version = generation.current;
          void getAgentJob(jobId)
            .then((latest) => {
              if (!controller.signal.aborted && generation.current === version) applyRow(latest);
            })
            .catch(() => undefined);
        } else {
          readWhileDown.current = true;
          reload();
        }
        const ceiling = Math.min(
          STREAM_RETRY_MAX_MS,
          STREAM_RETRY_MIN_MS * 2 ** streamFailures.current,
        );
        streamFailures.current += 1;
        retry = setTimeout(
          () => setStreamAttempt((attempt) => attempt + 1),
          reconnectDelay(ceiling, refusal?.retryAfterMs),
        );
      });
    return () => {
      streaming.current = false;
      controller.abort();
      clearTimeout(retry);
    };
  }, [active, applyRow, currentTurnNo, isLive, jobId, reads, reload, stream, streamAttempt]);

  usePushedJobReads({ active, jobId, api, setApi, applyRow, generation });
  const pushLive = useAgentPushLive();

  // A claim may recover an earlier failed title. Outlast the server's 120s retry window; while
  // pushes flow, the title arrives with its conversation's row.
  const awaitingTitle =
    api?.id === jobId &&
    taskTitleNeedsGeneration(api) &&
    (state === 'running' || state === 'succeeded');
  useEffect(() => {
    if (!active || !awaitingTitle || pushLive) return undefined;
    return pollRow(jobId, { intervalMs: 2_000, limit: 65, generation }, (latest) => {
      if (isOlderRow(latest, rowRead.current)) return;
      setApi((current) => {
        if (current?.id !== latest.id) return current;
        return preserveResolvedTaskTitle(current, {
          ...current,
          title: latest.title,
          title_source: latest.title_source,
        });
      });
      if (latest.title_source === 'generated' && !taskTitleNeedsGeneration(latest)) {
        // Completed conversations do not drive sidebar polling, so tell every list.
        announceAgentSessionsChanged({
          threadIds: [latest.thread_id],
          title: latest.title ?? undefined,
          titleSource: 'generated',
        });
      }
    });
  }, [active, awaitingTitle, jobId, pushLive, tick]);

  // A queued or terminal turn's stream cannot report another turn finishing, so refresh the row
  // until the conversation settles. With an active goal, `conversation_state` is idle between
  // rounds although another round is owed.
  const conversationActive = isActiveConversationState(api?.conversation_state);
  const goalActive = hasActiveGoal(api?.goal);
  const metadataActive =
    api?.id === jobId && (goalActive || (state !== 'running' && conversationActive));
  const metadataInterval = pushLive ? PUSH_FALLBACK_POLL_MS : 5_000;
  useEffect(() => {
    if (!active || !jobId || !metadataActive) return undefined;
    return pollRow(jobId, { intervalMs: metadataInterval, generation }, applyRow);
  }, [active, applyRow, jobId, metadataActive, metadataInterval, tick]);

  const visibleThread = useMemo(() => {
    if (!thread) return thread;
    const whole = withWholePrompts(thread, prompts.current);
    if (!hideForkedHistory) return whole;
    const jobs = whole.jobs.filter((row) => !row.forked_from_job_id);
    const own = new Set(jobs.map((row) => row.id));
    return {
      ...whole,
      jobs,
      messages: whole.messages.filter((message) => own.has(message.job_id)),
    };
  }, [hideForkedHistory, thread]);
  const adapter = useMemo(
    () => ({ jobId, reads, project: createDisplayJobAdapter() }),
    [jobId, reads],
  );
  const historyLoading = !(loadedCursor?.jobId === api?.id && loadedCursor?.reads === reads);
  const readThroughTurn = lastTurnRead(loadedCursor, reads, thread);
  useKeepShownTask(
    keepShown,
    { jobId, reads },
    {
      api,
      thread,
      events: log,
      heldLog: heldLog.current,
      loaded: loadedCursor,
      prompts: prompts.current,
      gitMetadata,
      standing: standing.current,
    },
  );
  // The rows of the turn on screen, which is the one being left until the next one's row is read.
  const shownId = api?.id;
  const shownEvents = useMemo(() => log.filter((row) => row.job_id === shownId), [log, shownId]);
  const job = useMemo(() => {
    if (!api) return null;
    return adapter.project(api, {
      events: shownEvents,
      gitMetadata,
      gitMetadataPending: gitMetadata === undefined,
      thread: visibleThread,
      threadEvents: log,
      historyLoading,
      readThroughTurn,
    });
  }, [adapter, api, gitMetadata, historyLoading, log, readThroughTurn, shownEvents, visibleThread]);
  // The thread read is a snapshot, so the current turn's row comes from the live one.
  const threadJobs = useMemo(() => {
    const rows = thread?.jobs ?? [];
    if (!api) return rows;
    const index = rows.findIndex((row) => row.id === api.id);
    if (index === -1) return rows;
    const merged = [...rows];
    merged[index] = api;
    return merged;
  }, [api, thread]);
  return { job, events: log, threadJobs, history, loading, error, reload, readWhole };
}
