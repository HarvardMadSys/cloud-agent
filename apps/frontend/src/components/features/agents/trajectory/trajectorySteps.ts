// The inspectable projection of the stored stream: a message with the blocks it carried, a tool
// call with its result, and a status computed only from recorded evidence. Identity is scoped to
// job and attempt, because a retried turn repeats its tool and message ids. Selection uses a stable
// key derived from it, never a row index or step number, which move when history backfills.

import type { AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { TrajectoryLane, TrajectoryRow } from './trajectory';
import { createConversationStepsReader, type ConversationStepsReader } from './conversationSteps';
import type { StepLabel } from './trajectoryStepText';
import type { RunOutcome, StepOutcome } from './runOutcome';
import { withPlatformRecords } from './platformRecords';
import type { SandboxSetup } from './sandboxSetup';
import { projectProtocolEvents } from './trajectoryProtocol';
import { asRecord } from '@/lib/record';
import { addEvent, createStepBuild, pushUser } from './trajectoryStepHandlers';
import { jobIdOf } from './trajectoryStepIdentity';
import {
  attachUsage,
  indexCalls,
  linkDelegations,
  numberSteps,
  settleSteps,
} from './trajectoryStepPasses';

export type StoredEvent = AgentJobEventApi | AgentThreadEventApi;

export type StepKind = 'user' | 'assistant' | 'tool' | 'event';

/**
 * What the stored records can prove about a step. `waiting` requires an active attempt. `skipped`
 * is a call whose runtime had nothing to do, which is no failure.
 */
export type StepStatus =
  | 'completed'
  | 'failed'
  | 'skipped'
  | 'waiting'
  | 'cancelled'
  | 'recorded'
  | 'unknown'
  | 'not_recorded';

export interface AssistantBlock {
  type: 'thinking' | 'text';
  text: string;
  channel?: string;
}

/** Usage attributable to a single native message; null where the runtime did not record it. */
export interface AssistantUsage {
  outputTokens: number | null;
  reasoningTokens: number | null;
  contentTokens: number | null;
}

export interface ToolResultView {
  text: string;
  isError: boolean;
  exitCode: number | null;
  eventIds: number[];
}

/**
 * `session_timestamps` brackets the call record and the result record, queueing and forwarding
 * included. `tool_execution_hooks` is the sandbox's own boundary marker, attached by the inspector
 * only when the attempt telemetry reports it as exact.
 */
export interface StepTiming {
  source: 'tool_execution_hooks' | 'session_timestamps' | null;
  startedAt: string | null;
  finishedAt: string | null;
  durationMs: number | null;
}

export interface HarnessMcpServer {
  name: string;
  status: string | null;
}

/**
 * What a runtime said at init about the harness it started, quoted from the record. Claude Code
 * never puts its system prompt on the wire, so this is not one and is never presented as one.
 */
export interface HarnessInventory {
  runtimeVersion: string | null;
  model: string | null;
  permissionMode: string | null;
  tools: string[];
  /** The platform's bound cut the tool list short. */
  toolsTruncated: boolean;
  mcpServers: HarnessMcpServer[];
}

export interface TrajectoryStep {
  /** Stable across backfill: derived from recorded identity, never a position. */
  key: string;
  kind: StepKind;
  jobId: string;
  turnNo: number;
  attemptId: number;
  /** Display number within its turn; recomputed, never used as identity. */
  stepNo: number;
  anchorEventId: number;
  sourceEvents: StoredEvent[];
  lane: TrajectoryLane;
  actor: TrajectoryRow['actor'];
  label: string;
  /** Set when `label` is a name this projection gave, so a view can translate it. */
  labelKey?: StepLabel;
  detail: string;
  at: string | null;
  isError: boolean;
  status: StepStatus;
  /** Some source payload was truncated by the platform. */
  truncated: boolean;
  timing: StepTiming;
  /** Assistant steps: the native message identity the runtime recorded. */
  nativeMessageId?: string;
  nativeItemId?: string;
  streaming?: boolean;
  inputText?: string;
  /**
   * User steps: set on a message sent into the running turn, with the last step the agent took
   * before it, or null for none.
   */
  steer?: { duringStep: number | null };
  blocks?: AssistantBlock[];
  usage?: AssistantUsage;
  /** Assistant steps: the tool steps that carry this message's calls. */
  toolKeys?: string[];
  /** Tool steps: the call identity and the message that issued it. */
  callId?: string;
  toolName?: string;
  /** Tool steps: the MCP server a Codex call went to; Claude names it in `toolName`. */
  mcpServer?: string;
  parentKey?: string;
  /** The tool that delegated this agent, separate from model-message ownership. */
  delegationParentKey?: string;
  /** Explicitly recorded activity from the agent this tool delegated. */
  delegatedKeys?: string[];
  /** Tool steps: the argument value, only when an argument key was recorded. */
  payloadValue?: unknown;
  /** Tool steps: a recorded one-line argument preview, when that is all there is. */
  payloadPreview?: string;
  result?: ToolResultView;
  outputPreview?: string;
  /**
   * The records disagree: a repeated call id, or two results for one call. The step stays visible
   * and stops claiming a verified pairing.
   */
  ambiguity?: 'duplicate_call' | 'duplicate_result';
  /** Event steps: what the runtime reported about the harness it started. */
  harness?: HarnessInventory;
  /**
   * Runtime bookkeeping: without a number, excluded from execution counts and the timeline, and
   * from the step list unless it is `listed`.
   */
  diagnostic?: boolean;
  /** A `diagnostic` step the list shows all the same (`platformRecords.ts`). */
  listed?: boolean;
  /** Event steps: the stages of the sandbox's setup, on the step that gathers them. */
  setup?: SandboxSetup;
  /** Event steps: the host's count of an attempt's failed calls, shown as how the run ended. */
  runOutcome?: StepOutcome;
}

/** What the projection needs to know about a turn that the events cannot say. */
export interface TurnContext {
  isAttemptActive: (jobId: string, attemptId: number) => boolean;
  /**
   * How this attempt's run ended, from the job row: null while it runs, for an attempt before the
   * row's last, and when no row says.
   */
  attemptOutcome?: (jobId: string, attemptId: number) => RunOutcome | null;
  /** The row names another attempt, or none: the turn went on without this one. */
  attemptReplaced?: (jobId: string, attemptId: number) => boolean;
  inputs?: Array<{ jobId: string; turnNo: number; text: string; at: string | null }>;
}

// One reader per context: a page keeps its context while its turns' rows stay the same, and its
// reads then build only the turns that changed.
const readers = new WeakMap<TurnContext, ConversationStepsReader>();

/**
 * Project stored events into the steps a reader can select. Every stored event remains reachable:
 * tool results join their call, known protocol notifications share one log step per attempt, and
 * other events become their own steps.
 */
export function buildTrajectorySteps(
  storedEvents: StoredEvent[],
  context?: TurnContext,
): TrajectoryStep[] {
  if (!context) return buildTrajectoryStepsWhole(storedEvents);
  let read = readers.get(context);
  if (!read) {
    read = createConversationStepsReader(buildTrajectoryStepsWhole);
    readers.set(context, read);
  }
  return read(storedEvents, context);
}

export function buildTrajectoryStepsWhole(
  storedEvents: StoredEvent[],
  context: TurnContext = { isAttemptActive: () => false },
): TrajectoryStep[] {
  const singleInput = context.inputs?.length === 1 ? context.inputs[0] : undefined;
  const events = projectProtocolEvents(storedEvents).map((event) =>
    !('job_id' in event) && singleInput
      ? { ...event, job_id: singleInput.jobId, turn_no: singleInput.turnNo }
      : event,
  );
  const originals = new Map(storedEvents.map((event) => [event.id, event]));
  const build = createStepBuild(context, indexCalls(events));
  const inputs = new Map((context.inputs ?? []).map((input) => [input.jobId, input]));
  for (const event of events) {
    const payload = asRecord(event.payload);
    const input = inputs.get(jobIdOf(event));
    if (input) pushUser(build, input.jobId, input.turnNo, input.text, input.at);
    addEvent(build, event, payload, input);
  }

  const { steps } = build;
  for (const input of inputs.values()) {
    pushUser(build, input.jobId, input.turnNo, input.text, input.at);
  }
  linkDelegations(steps, build.toolStepByKey);
  // A queued turn may have an input but no stored event yet.
  steps.sort((left, right) => left.turnNo - right.turnNo);
  attachUsage(steps, build.byKey);
  settleSteps(steps, originals, context);
  numberSteps(steps);

  return withPlatformRecords(steps, context);
}
