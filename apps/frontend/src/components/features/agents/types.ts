import type { SelectedSkillApi } from '@/lib/api/skills';
import type {
  GoalPauseReason,
  GoalReportOutcome,
  GoalReportParse,
  NativeForkBlockerApi,
} from '@/lib/api/agents';
import type { Message } from '@/lib/i18n/translate';
import type { LiveNote, LiveStage, LiveTool } from './trajectory/agentLiveStatus';

export type AgentJobState = 'queued' | 'running' | 'needs_review' | 'done' | 'failed' | 'cancelled';
export type ConversationState = 'queued' | 'running' | 'idle' | 'failed';

export interface AgentAttempt {
  id?: number;
  no: number;
  status: 'live' | 'superseded' | 'finished';
  /** Shown in the audit banner when a lease takeover superseded the attempt. */
  note?: string;
}

export type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

/**
 * One rendered row of the run's activity. `sourceEventId`, the stored event's global id, stays
 * stable when rows fold, because the reading anchor is restored by row.
 */
export type AgentEvent =
  | {
      kind: 'lifecycle';
      text: string;
      /** The same text as a translated string, which Chat shows instead. */
      message?: Message;
      at?: string | null;
      /** Runtime or platform bookkeeping, which Chat leaves to the Trajectory. */
      diagnostic?: boolean;
      attemptNo?: number;
      sourceEventId?: number;
    }
  /**
   * The model provider refused a request and the CLI is trying again. Back-to-back notices of one
   * attempt fold into one row (`TranscriptFold`) with the first notice's id and the latest one's
   * numbers.
   */
  | {
      kind: 'model_retry';
      /** The retry this notice announces, from 1. */
      attempt?: number;
      maxRetries?: number;
      delayMs?: number;
      /** The provider answered 503: unavailable rather than busy. */
      unavailable?: boolean;
      /** Why the request failed, in the provider's or the CLI's words. */
      message?: string;
      /** How many notices the row stands for. */
      notices?: number;
      /** Event time of the latest notice: the countdown runs from it. */
      at?: string | null;
      attemptNo?: number;
      sourceEventId?: number;
    }
  | {
      kind: 'thinking';
      text: string;
      reasoningBlocks?: { text: string; channel?: string }[];
      attemptNo?: number;
      sourceEventId?: number;
    }
  | {
      kind: 'message';
      text: string;
      attemptNo?: number;
      sourceEventId?: number;
      /** The answer this text completes or previews, when the host previewed it. */
      previewId?: string;
      /**
       * The answer's pieces so far; the complete message with the same `previewId` replaces the
       * row in place.
       */
      streaming?: boolean;
      /** Its run was told to end with a goal report (`startedUnderGoal`). */
      underGoal?: boolean;
      /** What the text ended with, in an owner's turn (`goalRows`). */
      report?: GoalReport;
    }
  | {
      kind: 'tool_use';
      tool: string;
      /** The MCP server a Codex call went to; Claude names it in `tool` instead. */
      mcpServer?: string;
      detail: string;
      input?: unknown;
      id?: string;
      /** Explicit delegation owner; never inferred from event order. */
      parentToolUseId?: string;
      /** Keeps anchors stable when an earlier start backfills. */
      activityKey?: string;
      /**
       * `skipped` is a call whose runtime had nothing to do, such as an edit that would change
       * nothing.
       */
      resultState?:
        | 'received'
        | 'failed'
        | 'skipped'
        | 'waiting'
        | 'not_recorded'
        | 'cancelled'
        | 'unknown';
      /** The owner's Stop ended the attempt while this call had no result. */
      stoppedByOwner?: boolean;
      at?: string | null;
      durationMs?: number;
      /** Collapsed output preview. */
      output?: string[];
      structuredOutput?: unknown;
      exitCode?: number;
      /** The kind an ACP agent records beside a call it names by a title, such as `execute`. */
      nativeKind?: string;
      /**
       * How the background task this call started ended. Absent while no end is recorded, which
       * does not mean it still runs.
       */
      backgroundEnd?: string;
      /** From this call to that task's end; `durationMs` is only what starting it took. */
      backgroundMs?: number;
      outputIsError?: boolean;
      outputTruncated?: boolean;
      attemptNo?: number;
      sourceEventId?: number;
    }
  | {
      kind: 'tool_result';
      text: string;
      structuredOutput?: unknown;
      exitCode?: number;
      toolUseId?: string;
      parentToolUseId?: string;
      cancelled?: boolean;
      /** The host recorded the result as skipped: an error on the wire, but `isError` is false. */
      skipped?: boolean;
      isError: boolean;
      truncated?: boolean;
      at?: string | null;
      attemptNo?: number;
      sourceEventId?: number;
    }
  /** A message the owner sent into the running turn, where it arrived. */
  | { kind: 'user_message'; text: string; attemptNo?: number; sourceEventId?: number };

export interface AgentThreadMessage {
  id: number;
  role: 'user' | 'assistant';
  content: string;
  contentTruncated?: boolean;
  nextOffset?: number | null;
  jobId: string;
  /** Sent into the turn while it ran; not the turn's prompt. */
  midTurn?: boolean;
  /**
   * It is of an owner's turn whose run was told to end with a goal report, or may have been: the
   * log is still being read.
   */
  underGoal?: boolean;
  /** What the text ended with, in an owner's turn (`goalRows`). */
  report?: GoalReport;
  /**
   * Set on a last reply that may end with a report while only its beginning is here. `content` is
   * all of that; the message's own has no part of the report.
   */
  unreadReport?: ReportReading & { content: string };
}

/** `path` is under the sandbox's `/uploads`. */
export interface AttachedFile {
  path: string;
  sizeBytes: number;
}

export interface AgentHistoryTurn {
  jobId: string;
  turnNo: number;
  state: AgentJobState;
  /** Only a completed native assistant boundary is a valid fork anchor. */
  forkable: boolean;
  forkUnavailable?: NativeForkBlockerApi;
  messages: AgentThreadMessage[];
  events: AgentEvent[];
  /** Absent for a person's turn. */
  goalTurn?: GoalTurn;
  attachments?: AttachedFile[];
  startedAt?: string | null;
  finishedAt?: string | null;
}

export interface DiffLine {
  marker: 'hunk' | 'ctx' | 'add' | 'del';
  text: string;
}

export interface AgentWorkspaceGitChange {
  code: string;
  path: string;
  /** The name a renamed file had, where one entry stands for both names. */
  from?: string;
  repo?: string | null;
  mount_path?: string | null;
}

export interface AgentDiffFile {
  path: string;
  add: number;
  del: number;
  lines: DiffLine[];
  /** On either side: its lines are then where the link points. */
  symlink?: true;
}

/** What one tool call consumed, as far as the turn's readings can say. */
export interface ToolCallResources {
  toolUseId: string;
  /** `exact`: the sandbox's own hooks marked the window; `message`: the platform's events. */
  timingSource: 'exact' | 'message';
  durationMs: number | null;
  /** Fewer than two readings means the two counters below were not measured. */
  sampleCount: number;
  cpuUsec: number | null;
  memPeakBytes: number | null;
  /** Whether the two counters above are this call's alone. */
  exclusive: boolean;
  processCount: number;
  /**
   * What the processes this call alone started consumed, accounted by the
   * guest kernel as each exited: a sum for CPU, the largest process for the
   * peak. Null when none did, or the kernel does not account that counter.
   */
  processCpuUsec: number | null;
  processMemPeakBytes: number | null;
  /** A process this call may own was left out, so those numbers are floors. */
  processResourcesPartial: boolean;
}

export interface ProcessObservation {
  processSeq: number;
  pid: number;
  comm: string;
  executable: string | null;
  startedOffsetMs: number;
  durationMs: number | null;
  exitCode: number | null;
  toolCallSeqs: number[];
  /** Exit-time accounting for the Linux process group; null until it exited. */
  cpuUsec: number | null;
  memPeakBytes: number | null;
  ioReadBytes: number | null;
  ioWriteBytes: number | null;
}

export interface TurnResources {
  cpuUsec: number | null;
  memPeakBytes: number | null;
  netRxBytes: number | null;
  netTxBytes: number | null;
  /** Share of the turn actually sampled; below 1 the numbers are floors. */
  coverage: number;
  /** The union of the calls' windows, never their sum. Null where never measured. */
  toolTimeMs: number | null;
  toolCalls: ToolCallResources[];
  /** The turn issued more calls than `toolCalls` carries. */
  toolCallsTruncated: boolean;
  processObserver?: string | null;
  processObservationComplete?: boolean;
  processes?: ProcessObservation[];
}

export interface AgentGoal {
  objective: string;
  state: 'active' | 'paused' | 'complete';
  revision: number;
  roundsUsed: number;
  /** `null` when the owner stated no bound. */
  maxRounds: number | null;
  pauseReason?: GoalPauseReason;
  pauseDetail?: string;
  completionBasis?: 'model_reported';
}

/** What an agent says about its goal at the end of a message (`goals/report.py`). */
export interface GoalReport {
  outcome: GoalReportOutcome;
  reason: string;
  evidence: string[];
}

/** What decides how the end of a turn's last message is read. */
export interface ReportReading {
  /** The platform's own reading, which only a goal round has. */
  reportParse?: GoalReportParse;
  /** The turn ended before the agent did, so its message may be cut off. */
  stopped?: boolean;
}

/** An automatic goal round, and what it said about the goal. */
export interface GoalTurn {
  round?: number;
  reportParse?: GoalReportParse;
  /** Set only when the parse was valid. */
  reportOutcome?: GoalReportOutcome;
  /** A failed parse's explanation, or the reason a valid report carried. */
  reportDetail?: string;
  /** What the report names as proof, read from the round's final message. */
  evidence?: string[];
}

export interface AgentJobRepository {
  repo: string;
  mountPath: string;
  baseSha?: string | null;
  ordinal: number;
}

export interface AgentWorkspacePullRequest {
  repo: string;
  number: number;
  url: string;
  headRef?: string | null;
  baseRef?: string | null;
  draft: boolean;
}

export interface AgentJob {
  skills?: SelectedSkillApi[];
  goal?: AgentGoal;
  /** Present only on an automatic goal round. */
  goalTurn?: GoalTurn;
  id: string;
  createdAt?: string | null;
  startedAt?: string | null;
  finishedAt?: string | null;
  pinnedAt?: string | null;
  archivedAt?: string | null;
  title: string;
  /** A fixture may set only `title`. */
  prompt?: string;
  state: AgentJobState;
  cancelRequested?: boolean;
  /** Activity across all turns, also when viewing an earlier job. */
  conversationState: ConversationState;
  /** The running turn waits for its owner to sign in to its agent. */
  signInWait?: true;
  /** Short badge text next to the title, such as a failure reason. */
  stateNote?: string;
  /**
   * Set when a follow-up would meet the same failure again. Only an admin can clear
   * `site_misconfigured`; `subscription_sign_in_required` offers the owner the sign-in.
   */
  failureCause?: 'repository_too_large' | 'site_misconfigured' | 'subscription_sign_in_required';
  attachmentCount?: number;
  attachments?: AttachedFile[];
  /**
   * A transcript page's bounded copy: its prompt may be cut short, and its files and goal are left
   * out.
   */
  threadPreview?: true;
  repo: string;
  projectId?: string;
  projectName?: string;
  repositories?: AgentJobRepository[];
  workspacePullRequests?: AgentWorkspacePullRequest[];
  baseRef?: string;
  baseSha: string;
  branch: string;
  runtime: string;
  model: string;
  modelConnectionId?: string;
  /** Undefined is Auto. */
  reasoningEffort?: string;
  attempts: AgentAttempt[];
  currentAttemptNo?: number;
  currentAttemptId?: number | null;
  events: AgentEvent[];
  liveNote?: LiveNote;
  liveNoteStartedAt?: string;
  liveStage?: LiveStage;
  liveTool?: LiveTool;
  /** The changed files, or none when there are too many to list: `changedFileCount` counts them. */
  diffFiles: string[];
  /** How many files changed, when the status read left their list out. */
  workspaceChangeCount?: number;
  workspaceGitChanges?: AgentWorkspaceGitChange[];
  /** Opaque base-relative workspace fingerprint used by the full-view cache. */
  workspaceGitRevision?: string;
  /** The metadata request is in flight; defer a full Git read. */
  workspaceGitMetadataPending?: boolean;
  /** The metadata request failed, so how many files changed is not known. */
  workspaceGitMetadataFailed?: boolean;
  /** The full Git view is known to be larger than the host returns. */
  workspaceGitTooLarge?: boolean;
  /** False when the retained workspace is not materialized. */
  workspaceGitAvailable?: boolean;
  diffFileDetails?: AgentDiffFile[];
  contextStatus?: 'new' | 'live' | 'restored' | 'lost';
  residentState?: 'stopped' | 'starting' | 'live' | 'restarting' | 'lost';
  sandboxId?: string;
  workspaceShared?: boolean;
  nativeState?: 'new' | 'ready' | 'fork_preparing' | 'lost';
  nativeForkAvailable?: boolean;
  nativeForkUnavailable?: NativeForkBlockerApi;
  /** On a fork, the turn of the task it was made from that it continues. */
  forkSourceJobId?: string;
  /** The newest pull request this conversation's agent opened. */
  workspacePrUrl?: string;
  durationMs?: number;
  prUrl?: string;
  threadId: string;
  /** The conversation this one was copied from, with the source's turn whose address opens it. */
  forkedFrom?: { jobId: string; title: string };
  turnNo: number;
  /** Completed turns before this job. */
  threadMessages?: AgentThreadMessage[];
  historyTurns?: AgentHistoryTurn[];
  /**
   * `threadMessages` already carries this job's own turn (a forked copy has no events), so the
   * current-prompt card would be a duplicate.
   */
  historyIncludesPrompt?: boolean;
}
