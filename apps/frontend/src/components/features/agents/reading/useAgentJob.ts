'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { getAgentJob } from '@/lib/api/agents';
import type { AgentJobApi, AgentThreadApi, StreamedTurn } from '@/lib/api/agents';
import type { Trajectory } from '@/lib/api/agents/spans';
import { attemptsOf, NO_TRAJECTORY, ofTurns } from '@/lib/trajectory/trajectory';
import { readThrough, streamPlace } from '@/lib/api/agents/trajectoryPlaces';
import { createDisplayJobAdapter } from '@/components/features/agents/adapt/jobAdapter';
import {
  ALL_UNREAD,
  hasAllOf,
  isUnread,
  readSteps,
  withoutRead,
  type StepsRead,
  type UnreadTurns,
} from '@/components/features/agents/stepsRead';
import { withWholePrompts } from './threadHistory';
import { useThreadHistory, type ThreadHistoryControl } from './useThreadHistory';
import {
  useTrajectoryLog,
  type TrajectoryLog,
} from '@/components/features/agents/useTrajectoryLog';
import { useTurnStream } from '@/components/features/agents/useTurnStream';
import { useAgentReads } from '@/components/features/agents/AgentReadProvider';
import { announceAgentSessionsChanged, onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { pause } from '@/lib/api/reconnect';
import { onRetryReads, readAnswered, readFailed } from '@/lib/api/serverReach';
import { pollWhileVisible } from '@/lib/visiblePolling';
import { jobReadError } from '@/components/features/agents/readFailures';
import { takesTaskAway, useKeepShownTask, useTaskStart, type LoadedTurn } from './shownTaskState';
import type { AgentJob } from '@/components/features/agents/types';
import {
  isActiveJobState,
  isActiveConversationState,
} from '@/components/features/agents/conversationJob';
import { hasActiveGoal } from '@/components/features/agents/liveWork';
import { leavingFor, restLeft, taskOpeningSeq } from '@/components/features/agents/taskOpening';
import {
  preserveResolvedTaskTitle,
  taskTitleNeedsGeneration,
} from '@/components/features/agents/taskTitles';
import {
  overlayPushed,
  PUSH_FALLBACK_POLL_MS,
  useAgentPushLive,
} from '@/components/features/agents/pushedRecords';
import { usePushedJobReads } from '@/components/features/agents/usePushedJobReads';
import { useTurnGitMetadata } from './useTurnGitMetadata';

/** How long a conversation that was read waits for its newest steps, to be drawn with them. */
export const STEPS_WAIT_MS = 100;

/**
 * Whether a read says that the turn on screen, still active here, has ended. Such a read is not
 * applied while the turn's stream is open: the stream ends it after its last records, and applying
 * the read would close the stream before them.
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

/** The turn's row with how its stream says that it goes on, unless the row tells of more. */
function withStreamed(row: AgentJobApi, turn: StreamedTurn | undefined): AgentJobApi {
  if (!turn || !isActiveJobState(row.state)) return row;
  const { state, current_attempt_id: told } = turn;
  if (told !== null && (row.current_attempt_id ?? 0) > told) return row;
  // A turn that waits still says nothing of the one before it, which may be running.
  if (state === row.state) return { ...row, ...turn };
  return { ...row, ...turn, conversation_state: state === 'queued' ? 'queued' : 'running' };
}

/** What is unread of a conversation that is held as it was in its `loaded` turn. */
function unreadSince(loaded: LoadedTurn, thread: AgentThreadApi | null): UnreadTurns {
  const turn = thread?.jobs.find((job) => job.id === loaded.jobId)?.turn_no;
  if (turn === undefined) return ALL_UNREAD;
  return { after: loaded.ended ? turn : turn - 1, through: Infinity };
}

/** The attempt up to which the log is whole for the conversation of the `loaded` turn. */
function wholeThrough(loaded: LoadedTurn | null, log: TrajectoryLog): number {
  return loaded ? (loaded.after ?? readThrough(log.now())) : 0;
}

/** Resolves with `read`, or after `ms`. */
async function within(ms: number, read: Promise<unknown>): Promise<void> {
  const timer = new AbortController();
  await Promise.race([read, pause(ms, timer.signal)]);
  timer.abort();
}

/** A turn, its conversation and what was done in it, kept live over SSE. */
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
  trajectory: Trajectory;
  /** The conversation's turn rows, as the API returned them. */
  threadJobs: AgentJobApi[];
  history?: ThreadHistoryControl;
  loading: boolean;
  error: string | null;
  reload: () => void;
} {
  const reads = useAgentReads();
  const start = useTaskStart(jobId, reads, keepShown);
  const [api, setApi] = useState<AgentJobApi | null>(start.api);
  const [trajectory, log] = useTrajectoryLog(start.trajectory);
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
  const [unread, setUnread] = useState<UnreadTurns | null>(start.loaded ? null : ALL_UNREAD);
  const scope = useRef(reads);
  const generation = useRef(0);
  /** The read under way, with how the turn's stream last said that it stands since it began. */
  const reading = useRef<{ jobId: string; turn?: StreamedTurn } | null>(null);
  /** The conversation is held as of a read of this turn, and as its stream told it since. */
  const loaded = useRef<LoadedTurn | null>(start.loaded);
  /**
   * The row on screen as the server sent it. The one drawn can have higher revisions, which a push
   * put there without the rest of its row.
   */
  const rowRead = useRef<RowRead | null>(null);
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
    const controller = new AbortController();
    const { signal } = controller;
    const requestGeneration = generation.current;
    let left = false;
    const stale = () => left || requestGeneration !== generation.current;
    if (scope.current !== reads) {
      scope.current = reads;
      loaded.current = null;
      prompts.current.clear();
      setApi(null);
      setThread(null);
      setUnread(ALL_UNREAD);
      log.start(NO_TRAJECTORY);
    }
    const read: { jobId: string; turn?: StreamedTurn } = { jobId };
    reading.current = read;
    unanswered.current = false;
    let movedOn = false;
    const openings = taskOpeningSeq();
    setLoading(true);

    /** Opens the conversation's newest turn where that is a later one, if the page goes there. */
    const opensNewer = (newest: string | null | undefined): boolean => {
      if (!moveToNewer.current || !newest || newest === jobId) return false;
      movedOn = true;
      moveToNewer.current(newest);
      return true;
    };

    /**
     * Draws the turn's row, its conversation and its newest steps in one commit, so that the turn
     * before it goes from the live view to the history once, and then each page of older steps.
     * `held` is what was held of this conversation, whole up to the attempt `after`.
     */
    const draw = (
      row: AgentJobApi,
      conversation: AgentThreadApi | null,
      steps: StepsRead,
      { held, after }: { held: LoadedTurn | null; after: number },
    ) => {
      const turns = new Set(conversation?.jobs.map(({ id }) => id)).add(jobId);
      if (!held) log.start(ofTurns(log.now(), turns));
      loaded.current = held && { ...held, after };
      setUnread(held ? unreadSince(held, conversation) : ALL_UNREAD);
      if (shownApi.current?.id !== jobId) rowRead.current = row;
      setApi((current) =>
        current?.id === jobId ? current : preserveResolvedTaskTitle(current, overlayPushed(row)),
      );
      setThread(conversation);
      steps.drawWith((attempts) => {
        if (stale()) return;
        log.read(attempts);
        setUnread((unread) => unread && withoutRead(unread, attempts));
      });
    };

    /** Holds all that was done of which the turn's row tells. */
    const holdAll = async (row: AgentJobApi, steps: StepsRead) => {
      const found = await steps.all;
      if (stale()) return;
      log.read(found);
      if (hasAllOf(log.now(), row)) return;
      // The turn ended, or began again, between the read of its log and the read of its row.
      const after = readThrough(log.now());
      const late = await readSteps(reads, jobId, { after, signal }).all;
      if (!stale()) log.read(late);
    };

    const load = async () => {
      // The page shows its kept copy meanwhile.
      const rest = standing.current === 'kept' ? restLeft() : 0;
      if (rest) await pause(rest, signal);
      signal.throwIfAborted();
      // What was done is read beside the row, and not after it. What came before the attempts that
      // are held says nothing of a turn that turns out to be another conversation's.
      const after = wholeThrough(loaded.current, log);
      const begun = readSteps(reads, jobId, { after, signal });
      const [row, conversation] = await Promise.all([
        reads.getAgentJob(jobId),
        readThread(jobId, Boolean(moveToNewer.current)),
      ]);
      if (stale() || opensNewer(conversation?.current_job_id)) return;
      const held = loaded.current?.threadId === row.thread_id ? loaded.current : null;
      const steps = held || after === 0 ? begun : readSteps(reads, jobId, { after: 0, signal });
      // A turn that is on screen stays as it is until its read is whole.
      const isShown = held?.jobId === jobId && held.after === undefined;
      if (!isShown) await within(STEPS_WAIT_MS, steps.begun);
      if (stale()) return;
      // The owner has clicked another task and the route has not moved yet. This page draws that
      // task's opening until it does, so what the row would start here (git metadata, the stream)
      // would be read for a page nobody sees. Loading stays on, as for `movedOn`.
      if (leavingFor(jobId, openings)) {
        movedOn = true;
        return;
      }
      prompts.current.set(row.id, row.task_prompt);
      if (!isShown) draw(row, conversation, steps, { held, after });
      await holdAll(row, steps);
      if (stale()) return;
      const running = isActiveJobState(row.state);
      loaded.current = { jobId, threadId: row.thread_id, reads, ended: !running };
      // The row can be older than what the stream has said since the read began.
      const shown = withStreamed(overlayPushed(row), read.turn);
      // Meanwhile the turn may have been read by itself, and further on. Then only this row is left
      // out: the row shown has had what the stream said.
      const older = isOlderRow(row, rowRead.current);
      if (!older) rowRead.current = row;
      setApi((current) =>
        older && current?.id === jobId ? current : preserveResolvedTaskTitle(current, shown),
      );
      setThread(conversation);
      setUnread(null);
      setError(null);
      standing.current = 'read';
      readAnswered();
    };

    load()
      .catch((cause: unknown) => {
        if (stale()) return;
        unanswered.current = readFailed(cause);
        if (unanswered.current) return;
        if (takesTaskAway(cause, { jobId, reads, standing })) setApi(null);
        setError(jobReadError(cause));
      })
      .finally(() => {
        controller.abort();
        if (reading.current === read) reading.current = null;
        if (!stale() && !movedOn && !unanswered.current) setLoading(false);
      });

    return () => {
      left = true;
      controller.abort();
      if (reading.current === read) reading.current = null;
    };
  }, [active, jobId, log, reads, readThread, tick]);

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

  const shownApi = useRef<AgentJobApi | null>(null);
  useEffect(() => {
    shownApi.current = api;
  }, [api]);
  // The stream opens only for a live turn, and only once what was done so far is here, so that it
  // brings only what is new. A kept copy is behind until it has been read again.
  const { current: at } = loaded;
  const isLive =
    active &&
    isActiveJobState(state) &&
    unread === null &&
    standing.current !== 'kept' &&
    at?.jobId === jobId &&
    at.reads === reads;
  // Only while the turn's own stream is open is the end of the turn left to it.
  const streaming = useTurnStream(jobId, isLive, {
    place: () => streamPlace(attemptsOf(log.now(), jobId)),
    onAttempt: (attempt) => log.head({ job_id: jobId, turn_no: api?.turn_no ?? 1 }, attempt),
    onRecord: (record) => log.record(jobId, record),
    onTurn: (turn) => {
      if (reading.current?.jobId === jobId) reading.current.turn = turn;
      // With the records that came before it.
      const held = log.now();
      setApi((current) => (current?.id === jobId ? withStreamed(current, turn) : current));
      // It waited for the turn before it, whose end this stream does not tell.
      if (!hasAllOf(held, { id: jobId, ...turn })) reload();
    },
    onOver: () => {
      if (loaded.current?.jobId === jobId) loaded.current.ended = true;
      log.now();
      reload();
    },
    // The turn's row alone, rather than all that was done, on every refusal.
    onCapped: (signal) => {
      const version = generation.current;
      void getAgentJob(jobId)
        .then((latest) => {
          if (!signal.aborted && generation.current === version) applyRow(latest);
        })
        .catch(() => undefined);
    },
    // A read ends the turn if it has ended.
    onGap: reload,
  });
  const applyRow = useCallback(
    (latest: AgentJobApi) => {
      // Until the turn asked for is read with its conversation, the page shows the one before it,
      // and this row alone would be drawn with that turn's steps. A failed read is made again.
      if (shownApi.current && shownApi.current.id !== latest.id) {
        if (!reading.current) reload();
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
    [reload, streaming],
  );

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
  useKeepShownTask(
    keepShown,
    { jobId, reads },
    {
      api,
      thread,
      trajectory,
      loaded: loaded.current,
      prompts: prompts.current,
      gitMetadata,
      standing: standing.current,
    },
  );
  const job = useMemo(() => {
    if (!api) return null;
    return adapter.project(api, {
      gitMetadata,
      gitMetadataPending: gitMetadata === undefined,
      thread: visibleThread,
      trajectory,
      isLoading: ({ turn_no: turnNo }) => isUnread(unread, turnNo),
    });
  }, [adapter, api, gitMetadata, trajectory, unread, visibleThread]);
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
  return { job, trajectory, threadJobs, history, loading, error, reload };
}
