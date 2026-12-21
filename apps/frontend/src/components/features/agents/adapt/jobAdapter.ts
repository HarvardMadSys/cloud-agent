// Adapts the agent-jobs (Job) API shape to what the UI renders.
//
// The UI was designed against a richer mock than the API currently returns.
// This module makes that gap explicit rather than papering over it: fields the
// backend genuinely provides are mapped, and fields it does not are left empty
// so the UI renders an honest blank instead of an invented value. The
// surrounding conversation comes from `threadAdapter`; events, diffs and
// resources are read by the helpers beside it.

import type {
  AgentJobApi,
  AgentJobEventApi,
  AgentThreadApi,
  AgentThreadEventApi,
  AgentThreadMessageApi,
} from '@/lib/api/agents';
import { projectKey } from '@/lib/temporaryWorkspace';
import { recordedResultUrl } from '../conversation/recordedTurnOutputs';
import { isRecord } from '../trajectory/payload';
import type { AgentAttempt, AgentEvent, AgentHistoryTurn, AgentJob } from '../types';
import {
  workspaceGitProjection,
  type WorkspaceGitOptions,
} from '../workspace/workspaceGitMetadata';
import { attachedFiles } from './attachedFiles';
import { parsePatch } from './diff';
import { firstText } from './events';
import {
  failureCauseOf,
  ownerFailureMessage,
  storedGoalTurn,
  toDisplayGoal,
  toDisplayState,
} from './jobState';
import { toAttemptTelemetry, toTurnResources } from './resources';
import {
  displayHistoryTurn,
  extendsRecords,
  groupByJob,
  projectThread,
  sameRecords,
  threadFacts,
  transcriptRows,
  type HistoryProjector,
  type ThreadFacts,
} from './threadAdapter';
import {
  createTurnLogProjector,
  readTurnLog,
  type TurnLog,
  type TurnLogProjector,
} from './turnLog';

/** Describe the trusted execution backend reported for the current attempt. */
function sandboxLabel(started: AgentJobEventApi | undefined): string {
  if (!started) return '';

  const backend = firstText(started.payload, 'sandbox_backend');
  const runtime = firstText(started.payload, 'sandbox_runtime');
  return sandboxDisplayLabel(backend, runtime);
}

/** Kata reports itself as a container whose runtime is a VM. */
function sandboxDisplayLabel(backend: string, runtime: string): string {
  if (runtime === 'io.containerd.kata.v2') return 'Isolated VM';
  if (backend === 'container') return 'Container';
  if (backend === 'process') return 'Host process';
  return backend;
}

interface AdaptOptions extends WorkspaceGitOptions {
  events?: AgentJobEventApi[];
  threadEvents?: AgentThreadEventApi[];
  /** Keep complete durable replies visible while activity pages are still arriving. */
  historyLoading?: boolean;
  thread?: AgentThreadApi | null;
}

/**
 * A projection cache owned by one mounted conversation. Stored rows are
 * immutable: live appends keep their references, while reloads replace them.
 * A changed row, message or event rebuilds that turn, including late results.
 * Only the visible history is retained; there is no cross-owner or TTL cache.
 */
export function createDisplayJobAdapter(): typeof toDisplayJob {
  type CachedTurn = {
    job: AgentJobApi;
    messages: AgentThreadMessageApi[];
    events: AgentThreadEventApi[];
    historyLoading: boolean;
    turn: AgentHistoryTurn;
  };
  let scope: string | undefined;
  let cached = new Map<string, CachedTurn>();
  let history: AgentHistoryTurn[] = [];
  // The stored turns' events, grouped by turn. A running turn appends only its
  // own events, so the groups of the turns before it carry over unchanged
  // instead of the whole conversation being grouped again for every event.
  let grouped: {
    turns: string;
    events: AgentThreadEventApi[];
    groups: Map<string, AgentThreadEventApi[]>;
  } = { turns: '', events: [], groups: new Map() };
  const groupHistory = (jobs: AgentJobApi[], threadEvents: AgentThreadEventApi[]) => {
    const ids = new Set(jobs.map((job) => job.id));
    const turns = [...ids].join('\n');
    if (turns !== grouped.turns || !extendsRecords(threadEvents, grouped.events)) {
      grouped = {
        turns,
        events: threadEvents,
        groups: groupByJob(threadEvents.filter((event) => ids.has(event.job_id))),
      };
      return grouped.groups;
    }
    let groups = grouped.groups;
    for (const event of threadEvents.slice(grouped.events.length)) {
      if (!ids.has(event.job_id)) continue;
      // A stored turn's late event: its group is a new array, so that turn reads again.
      if (groups === grouped.groups) groups = new Map(groups);
      groups.set(event.job_id, [...(groups.get(event.job_id) ?? []), event]);
    }
    grouped = { turns, events: threadEvents, groups };
    return groups;
  };
  const projectHistory: HistoryProjector = (jobs, messages, threadEvents, historyLoading) => {
    const events = groupHistory(jobs, threadEvents);
    const nextCache = new Map<string, CachedTurn>();
    const nextHistory = jobs.map((job) => {
      const jobMessages = messages.get(job.id) ?? [];
      const jobEvents = events.get(job.id) ?? [];
      let entry = cached.get(job.id);
      if (
        !entry ||
        entry.job !== job ||
        entry.historyLoading !== historyLoading ||
        !sameRecords(entry.messages, jobMessages) ||
        !sameRecords(entry.events, jobEvents)
      ) {
        entry = {
          job,
          messages: jobMessages,
          events: jobEvents,
          historyLoading,
          turn: displayHistoryTurn(job, jobMessages, jobEvents, historyLoading),
        };
      }
      nextCache.set(job.id, entry);
      return entry.turn;
    });
    cached = nextCache;
    if (!sameRecords(history, nextHistory)) history = nextHistory;
    return history;
  };
  // A running turn projects again for every event it streams. Its log is
  // read only as far as it was appended, and the rows it had already made keep
  // their objects; a log read whole again (a reload) makes every row anew, and
  // a row that reads the same as before then keeps its earlier object. Either
  // way the rows that did not change are not rendered again.
  const projectLog = createTurnLogProjector();
  let live: { jobId: string; rows: AgentEvent[] } = { jobId: '', rows: [] };
  let factsCache:
    | { jobId: string; thread: AgentThreadApi; turn: number; facts: ThreadFacts }
    | undefined;
  return (job, options = {}) => {
    const nextScope = options.thread?.thread_id ?? job.thread_id;
    if (scope !== nextScope || options.threadEvents === undefined) {
      cached.clear();
      history = [];
      grouped = { turns: '', events: [], groups: new Map() };
      scope = nextScope;
      factsCache = undefined;
    }
    let facts: ThreadFacts | undefined;
    if (options.thread) {
      const turn = job.turn_no;
      if (
        factsCache?.jobId === job.id &&
        factsCache.thread === options.thread &&
        factsCache.turn === turn
      ) {
        facts = factsCache.facts;
      } else {
        facts = threadFacts(job, options.thread);
        factsCache = { jobId: job.id, thread: options.thread, turn, facts };
      }
    }
    const adapted = adaptJob(job, options, projectHistory, projectLog, facts);
    const rows =
      live.jobId === job.id ? keepUnchangedRows(live.rows, adapted.events) : adapted.events;
    live = { jobId: job.id, rows };
    return rows === adapted.events ? adapted : { ...adapted, events: rows };
  };
}

/**
 * `next`, with each row that reads the same as the row at its place in
 * `previous` replaced by that earlier object. Rows are only ever appended or
 * replaced where they stand, so a row's place identifies it.
 */
function keepUnchangedRows(previous: AgentEvent[], next: AgentEvent[]): AgentEvent[] {
  if (previous === next) return previous;
  let reused = 0;
  const rows = next.map((row, index) => {
    const earlier = previous[index];
    if (earlier === undefined || (earlier !== row && !sameRow(earlier, row))) return row;
    reused += 1;
    return earlier;
  });
  return reused === next.length && next.length === previous.length ? previous : rows;
}

/** Field by field; a field whose value is a new object is compared by content. */
function sameRow(left: AgentEvent, right: AgentEvent): boolean {
  const leftRecord = left as unknown as Record<string, unknown>;
  const rightRecord = right as unknown as Record<string, unknown>;
  let fields = 0;
  for (const key in leftRecord) {
    fields += 1;
    if (!Object.hasOwn(rightRecord, key)) return false;
    const value = leftRecord[key];
    if (value !== rightRecord[key] && !sameValue(value, rightRecord[key])) return false;
  }
  for (const key in rightRecord) if (Object.hasOwn(rightRecord, key)) fields -= 1;
  return fields === 0;
}

function sameValue(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (Array.isArray(left) || Array.isArray(right)) {
    return (
      Array.isArray(left) &&
      Array.isArray(right) &&
      left.length === right.length &&
      left.every((item, index) => sameValue(item, right[index]))
    );
  }
  if (!isRecord(left) || !isRecord(right)) return false;
  const keys = Object.keys(left);
  return (
    keys.length === Object.keys(right).length &&
    keys.every((key) => Object.hasOwn(right, key) && sameValue(left[key], right[key]))
  );
}

/**
 * What sending the turn's message again needs to know: how many files it
 * carried, and whether this record is a transcript page's bounded copy, whose
 * prompt may be cut short and whose files are left out.
 */
function messageFields(
  job: AgentJobApi,
): Pick<AgentJob, 'attachmentCount' | 'attachments' | 'threadPreview'> {
  const attachments = attachedFiles(job);
  return {
    ...(attachments ? { attachmentCount: attachments.length, attachments } : {}),
    ...(job.thread_preview ? { threadPreview: true } : {}),
  };
}

/** What the live attempt is doing, and how far it has got, as the job's fields. */
function liveFields({
  liveStatus: status,
  liveStage,
}: TurnLog): Pick<AgentJob, 'liveNote' | 'liveNoteStartedAt' | 'liveTool' | 'liveStage'> {
  return {
    liveNote: status?.note,
    liveNoteStartedAt: status?.startedAt,
    ...(status?.tool ? { liveTool: status.tool } : {}),
    ...(liveStage ? { liveStage } : {}),
  };
}

export function toDisplayJob(job: AgentJobApi, options: AdaptOptions = {}): AgentJob {
  return adaptJob(job, options);
}

function adaptJob(
  job: AgentJobApi,
  options: AdaptOptions,
  projectHistory?: HistoryProjector,
  projectLog: TurnLogProjector = readTurnLog,
  facts?: ThreadFacts,
): AgentJob {
  const failureCause = failureCauseOf(job.detail);
  const events = options.events ?? [];
  const patch = options.patch ?? '';
  const parsed = parsePatch(patch);
  const ownStoredMessages = (options.thread?.messages ?? []).filter(
    (message) => message.job_id === job.id,
  );
  const historyLoading = options.historyLoading === true;
  const log = projectLog(job, events);
  const renderedEvents = transcriptRows(log.rows, ownStoredMessages, historyLoading);

  const { attempts, currentAttemptIndex, telemetryAttemptIndex } = projectAttempts(job, log);

  const thread = projectThread(
    job,
    events,
    { thread: options.thread, threadEvents: options.threadEvents, historyLoading, facts },
    projectHistory,
  );
  const publishedPrUrl = thread.publishedPrUrl;
  // A link on the page, like the published one: a web address or none.
  const workspacePrUrl = recordedResultUrl(job.workspace_pr_url);

  return {
    id: job.id,
    createdAt: job.created_at,
    startedAt: job.started_at,
    finishedAt: job.finished_at,
    currentAttemptId: job.current_attempt_id,
    pinnedAt: job.pinned_at,
    archivedAt: job.archived_at,
    title: job.title ?? options.thread?.title ?? job.task_prompt.split('\n')[0].slice(0, 80),
    prompt: job.task_prompt,
    state: toDisplayState(job),
    cancelRequested: job.cancel_requested,
    conversationState: job.conversation_state,
    stateNote: job.detail ? ownerFailureMessage(job.detail) : undefined,
    ...(failureCause ? { failureCause } : {}),
    ...messageFields(job),
    // A temporary workspace has no repository; it is keyed and grouped under
    // the reserved project key instead (see `temporaryWorkspace`).
    repo: projectKey(job.repo),
    baseRef: job.base_ref ?? undefined,
    baseSha: (job.base_sha ?? '').slice(0, 7),
    // The conversation workspace's local branch, shared by every turn. A
    // temporary workspace has no repository, so it has no branch at all.
    branch: job.output_branch ?? '',
    runtime: job.runtime,
    model: job.model,
    ...(job.model_connection_id ? { modelConnectionId: job.model_connection_id } : {}),
    reasoningEffort: job.reasoning_effort ?? undefined,
    skills: job.skills ?? [],
    // The conversation's goal, and this turn's relationship to it. Assigned
    // after the literal rather than spread inside it: a ternary returning an
    // object, spread into another object, is indented differently by Prettier
    // and ESLint and the two refuse to agree. Both fields are optional; a
    // goalless conversation carries neither.
    ...(job.goal ? { goal: toDisplayGoal(job.goal) } : {}),
    // Through the same helper the stored turns use, not a second copy of it:
    // written out inline, every job got a `goalTurn` — including the ones whose
    // conversation has no goal at all — and "absent" stopped meaning anything.
    ...(storedGoalTurn(job) ? { goalTurn: storedGoalTurn(job) } : {}),
    ...(job.continuity_mode ? { continuityMode: job.continuity_mode } : {}),
    ...(job.context_status ? { contextStatus: job.context_status } : {}),
    ...(job.resident_state ? { residentState: job.resident_state } : {}),
    ...(job.sandbox_id ? { sandboxId: job.sandbox_id } : {}),
    ...(job.workspace_shared ? { workspaceShared: true } : {}),
    ...(job.native_state ? { nativeState: job.native_state } : {}),
    ...(job.native_fork_available ? { nativeForkAvailable: true } : {}),
    ...forkFields(job),
    ...(workspacePrUrl ? { workspacePrUrl } : {}),
    ...(typeof job.workspace_epoch === 'number' ? { workspaceEpoch: job.workspace_epoch } : {}),
    ...(typeof job.duration_ms === 'number' ? { durationMs: job.duration_ms } : {}),
    ...(job.resources ? { resources: toTurnResources(job.resources) } : {}),
    sandbox: sandboxLabel(log.started),
    attempts,
    currentAttemptNo: currentAttemptIndex >= 0 ? currentAttemptIndex + 1 : undefined,
    telemetryAttemptNo: telemetryAttemptIndex >= 0 ? telemetryAttemptIndex + 1 : undefined,
    events: renderedEvents,
    ...liveFields(log),
    ...workspaceGitProjection(parsed.files, options),
    workspaceDiffAvailable: typeof options.patch === 'string',
    diffFileDetails: parsed.details,
    diffStat: parsed.stat,
    gates: [],
    prLabel: publishedPrUrl ? `draft PR ${publishedPrUrl.split('/').pop()}` : undefined,
    prUrl: publishedPrUrl ?? undefined,
    threadId: job.thread_id,
    ...forkedFrom(options.thread),
    parentJobId: job.parent_job_id ?? undefined,
    turnNo: job.turn_no,
    threadMessages: thread.threadMessages,
    ...(thread.historyTurns ? { historyTurns: thread.historyTurns } : {}),
    historyIncludesPrompt: thread.historyIncludesPrompt,
  };
}

/** Where the conversation was copied from, when the thread read named a source. */
function forkedFrom(thread: AgentThreadApi | null | undefined): Pick<AgentJob, 'forkedFrom'> {
  const source = thread?.forked_from;
  return source ? { forkedFrom: { jobId: source.job_id, title: source.title } } : {};
}

/** Where a fork came from, and why the turn cannot be forked, when the server says so. */
function forkFields(job: AgentJobApi): Pick<AgentJob, 'forkSourceJobId' | 'nativeForkUnavailable'> {
  return {
    ...(job.fork_anchor_job_id ? { forkSourceJobId: job.fork_anchor_job_id } : {}),
    ...(job.native_fork_unavailable ? { nativeForkUnavailable: job.native_fork_unavailable } : {}),
  };
}

/** The attempts a job's event log shows, and where its current and telemetry attempts fall. */
function projectAttempts(job: AgentJobApi, { attemptIds, supersededIds }: TurnLog) {
  // Attempts are inferred from the event log rather than fetched: an attempt
  // is visible once it writes events. Supersession alone does not prove a
  // retry exists: lost retained sessions can fail without a replacement.
  const currentAttemptIndex =
    job.current_attempt_id === null ? -1 : attemptIds.indexOf(job.current_attempt_id);
  const telemetryAttemptIndex =
    job.telemetry_attempt_id == null ? -1 : attemptIds.indexOf(job.telemetry_attempt_id);
  const telemetryByAttemptId = new Map(
    job.attempt_telemetry.map((attempt) => [attempt.attempt_id, attempt]),
  );
  const attempts = attemptIds.map((id, index): AgentAttempt => {
    const recorded = telemetryByAttemptId.get(id);
    const telemetry = recorded ? toAttemptTelemetry(recorded) : undefined;
    return {
      id,
      no: index + 1,
      status: supersededIds.has(id) ? 'superseded' : job.state === 'running' ? 'live' : 'finished',
      note: supersededIds.has(id)
        ? index < attemptIds.length - 1
          ? 'This run was interrupted. Another run started.'
          : 'This run was interrupted.'
        : undefined,
      ...(telemetry ? { telemetry } : {}),
    };
  });
  return { attempts, currentAttemptIndex, telemetryAttemptIndex };
}
