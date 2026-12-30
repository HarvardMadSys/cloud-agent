import type { SelectedSkillApi } from '@/lib/api/skills';
import type {
  GoalPauseReason,
  GoalReportOutcome,
  GoalReportParse,
  NativeForkBlockerApi,
} from '@/lib/api/agents';
import type { Message } from '@/lib/i18n/translate';

export type AgentJobState = 'queued' | 'running' | 'needs_review' | 'done' | 'failed' | 'cancelled';
export type ConversationState = 'queued' | 'running' | 'idle' | 'failed';

export interface AgentAttempt {
  id?: number;
  no: number;
  status: 'live' | 'superseded' | 'finished';
  /** Shown in the audit banner when a lease takeover superseded the attempt. */
  note?: string;
}

/** How a call came out, as its span says. */
export type CallResult =
  | 'received'
  | 'failed'
  /** The runtime had nothing to do, such as an edit that would change nothing. */
  | 'skipped'
  | 'waiting'
  | 'not_recorded'
  | 'cancelled';

interface RowPlace {
  attemptNo?: number;
  /** The attempt's id and the span's number in it: the row's identity, whatever is said later. */
  spanId?: string;
}

/** One rendered row of the run's activity: what a span of the turn's trajectory is in Chat. */
export type AgentEvent = RowPlace &
  (
    | {
        kind: 'lifecycle';
        text: string;
        /** The same text as a translated string, which Chat shows instead. */
        message?: Message;
        at?: string | null;
        /** When what `text` names was over. Absent where it goes on, or took no time. */
        endedAt?: string | null;
        /** When a host claimed the attempt, which is where its sandbox's setup begins. */
        claimedAt?: string | null;
      }
    /**
     * The model provider refused a request and the CLI is trying again. Back-to-back notices of one
     * attempt are one row (`turnRows`) with the first notice's id and the latest one's numbers.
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
        /** When the latest notice came: the countdown runs from it. */
        at?: string | null;
      }
    | {
        kind: 'thinking';
        text: string;
        /** Whether it is the model's summary of its reasoning, if the runtime tells them apart. */
        summary?: boolean;
      }
    | {
        kind: 'message';
        text: string;
        /** The model is still writing it. */
        streaming?: boolean;
        /** Its run was told to end with a goal report (`runsUnderGoal`). */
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
        /** The `spanId` of the call that started the subagent which made this one. */
        starter?: string;
        /** The Codex thread of that subagent: `starter` can be a record that has no row. */
        thread?: string;
        resultState: CallResult;
        /** The owner's Stop ended the attempt while this call had no result. */
        stoppedByOwner?: boolean;
        at?: string | null;
        durationMs?: number;
        /** What the call returned, by line. Absent where it returned no words. */
        output?: string[];
        structuredOutput?: unknown;
        exitCode?: number;
        /** The kind an ACP agent records beside a call it names by a title, such as `execute`. */
        nativeKind?: string;
        /** The runtime's id of the command or subagent that the call left in the background. */
        taskId?: string;
        /**
         * How that ended. Absent while no end is recorded, which
         * does not mean it still runs.
         */
        backgroundEnd?: string;
        /** From this call to that task's end; `durationMs` is only what starting it took. */
        backgroundMs?: number;
        outputIsError?: boolean;
        outputTruncated?: boolean;
      }
    /** A result of a call that nothing else tells of. */
    | { kind: 'tool_result'; text: string; resultState: CallResult }
    /** A message the owner sent into the running turn, where it arrived. */
    | { kind: 'user_message'; text: string }
  );

export type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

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

/** A file from a recorded native diff, never the shared workspace's live Git view. */
export interface RecordedTurnFile {
  path: string;
  lines: DiffLine[];
  /** Absent for binary and metadata-only changes. */
  add?: number;
  del?: number;
}

export interface RecordedFileSelection {
  jobId: string;
  file: RecordedTurnFile;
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

/** What an agent says about its goal at the end of a message (`application/goals/report.py`). */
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

/** What a running turn's agent does now; `LiveAgentStatus` says each in the reader's language. */
export type LiveNote =
  | 'Starting agent'
  | 'Waiting for first response'
  | 'Running tool call'
  | 'Waiting for LLM response'
  | 'Retrying the request'
  | 'Receiving LLM response'
  | 'Summarizing the conversation';

export interface LiveTool {
  /** The call's row; `at` is when it started. */
  call: ToolUseEvent;
  /**
   * The end of what the call has printed so far, from a runtime that reports a command's output
   * while it runs (`REPORTS_OUTPUT` in `LiveAgentStatus.tsx`).
   */
  output?: string;
  /** The command has printed more than its records hold, so the newest output is not known. */
  outputCut?: boolean;
}

/**
 * `settled`: the agent's turn is over (`SETTLING` in `liveStatus.ts`) while the platform has yet to
 * end the attempt.
 */
export type LiveStage = 'setup' | 'agent' | 'settled';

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
