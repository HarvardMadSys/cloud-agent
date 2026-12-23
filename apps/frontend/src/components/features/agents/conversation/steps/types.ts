// What the Chat transcript draws at its three levels. Going up a level only adds evidence: a row
// drawn at one level is drawn at every level above it.

import type { AgentEvent, ToolUseEvent } from '../../types';
import type { SetupState, LifecycleEvent } from '../transcriptStatus';
import type { SubagentLaunch } from '../activityOverview';

/**
 * How many rows of a group Standard draws before it folds the rest under its last line. One more
 * than these is drawn too, since that line would take the room of the row it hides.
 */
export const GROUP_ROWS = 5;
/** The last lines of a command's output its open row shows, and of a failed one's. */
export const OUTPUT_LINES = 10;
export const FAILED_OUTPUT_LINES = 20;
/** The first lines of a change its open row shows. */
export const DIFF_LINES = 12;

export type InspectEvent = (event: AgentEvent, jobId: string) => void;

export interface StepCall {
  event: ToolUseEvent;
  blockKey: string;
}

type ReasoningEvent = Extract<AgentEvent, { kind: 'thinking' }>;

interface RowBase {
  /** Stable while the run grows, and the key its disclosure is remembered under. */
  key: string;
  /**
   * The reading anchors (`data-block-key`) of every event the row stands for, the first being the
   * row's own. To-do calls, diagnostics and the agent's closing record, which draw nothing, leave
   * theirs on a neighbouring row.
   */
  anchors: string[];
  attemptNo?: number;
}

/** One call, or neighbouring edits of one file. */
export interface StepChatRow extends RowBase {
  kind: 'step';
  calls: StepCall[];
}

/** A call that started a subagent, with that subagent's own calls when Chat has them. */
export interface SubagentChatRow extends RowBase {
  kind: 'subagent';
  call: StepCall;
  agent?: SubagentLaunch['agent'];
  /** The subagent's calls, as rows with anchors of their own. */
  steps: StepChatRow[];
}

export interface SetupChatRow extends RowBase {
  kind: 'setup';
  phases: { event: LifecycleEvent; blockKey: string }[];
  state: SetupState;
}

export interface ReasoningChatRow extends RowBase {
  kind: 'reasoning';
  events: ReasoningEvent[];
}

/** A message, a retried request, a phase of a setup that failed, or a result no call took. */
export interface EventChatRow extends RowBase {
  kind: 'event';
  event: AgentEvent;
  /** Its place in the list of events. */
  index: number;
  /** Nothing drawn was recorded after it, so a retried request here may still be waiting. */
  newest?: boolean;
}

export type ChatRow =
  | StepChatRow
  | SubagentChatRow
  | SetupChatRow
  | ReasoningChatRow
  | EventChatRow;

/** A stretch of work Compact draws as one line. */
export interface WorkStretchBlock {
  kind: 'stretch';
  /** The same while the run grows, once it has a line. */
  key: string;
  rows: ChatRow[];
  /** The calls of the rows it opens to. The calls beneath a subagent's row are left out. */
  steps: number;
  /** The steps that failed, each in a row drawn as failed. */
  failed: number;
  /**
   * It holds no step, but messages or a result no call took. With neither steps nor notes (a
   * ready setup, reasoning, a past retry) it draws no line.
   */
  notes?: boolean;
}

/** What the agent did between two things it said, on one ground. */
export interface StepGroupBlock {
  kind: 'group';
  /** The same while the run grows. */
  key: string;
  /** Steps, subagents, and in Detailed the reasoning around them. */
  rows: ChatRow[];
}

export type ChatBlock = { kind: 'row'; row: ChatRow } | StepGroupBlock | WorkStretchBlock;
