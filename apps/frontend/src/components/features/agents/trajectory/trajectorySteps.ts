// The inspectable projection of the stored stream.
//
// `trajectory.ts` keeps one row per stored event and is deliberately literal:
// nothing is folded, merged or hidden, and the session export depends on that.
// This module is the second layer the inspector reads — an assistant message
// with the blocks it carried, a tool call with the result that answered it,
// and a status computed only from evidence the platform actually recorded.
//
// Two rules shape everything below. Identity is scoped to `jobId + attemptId`,
// because a retried turn repeats its tool ids and its native message ids.
// Selection uses a stable key derived from that identity, never a row index or
// a visible step number, because both move when history backfills.

import type { AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { TrajectoryLane, TrajectoryRow } from './trajectory';
import { createConversationStepsReader, type ConversationStepsReader } from './conversationSteps';
import type { StepLabel } from './trajectoryStepText';
import type { RunOutcome, StepOutcome } from './runOutcome';
import { projectProtocolEvents } from './trajectoryProtocol';
import { asRecord } from './payload';
import { addEvent, createStepBuild, pushUser } from './trajectoryStepHandlers';
import { jobIdOf } from './trajectoryStepIdentity';
import {
  attachUsage,
  indexCalls,
  linkDelegations,
  numberSteps,
  settleSteps,
} from './trajectoryStepPasses';

/** A stored event, with or without the conversation labels a thread read adds. */
export type StoredEvent = AgentJobEventApi | AgentThreadEventApi;

/** The three detail shapes the inspector can render. */
export type StepKind = 'user' | 'assistant' | 'tool' | 'event';

/**
 * What the stored records can prove about a step. `waiting` is the only state
 * that claims something is still in flight, and it requires an active attempt.
 * `skipped` is a call whose runtime answered that it had nothing to do, such as
 * an edit that would change nothing: the host records it, and it is no failure.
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

/** One recorded content block of a native message, in the order it was stored. */
export interface AssistantBlock {
  type: 'thinking' | 'text';
  text: string;
  channel?: string;
}

/**
 * Usage attributable to a single native message. Every field is null when the
 * runtime did not record it; nothing here is derived from a turn total.
 */
export interface AssistantUsage {
  outputTokens: number | null;
  inputTokens: number | null;
  reasoningTokens: number | null;
  contentTokens: number | null;
  cacheReadTokens: number | null;
  cacheWriteTokens: number | null;
}

/** The result that answered a call, as the stored event records it. */
export interface ToolResultView {
  text: string;
  isError: boolean;
  exitCode: number | null;
  eventIds: number[];
}

/**
 * A time interval with the evidence that produced it.
 *
 * `session_timestamps` brackets the call record and the result record, which
 * includes queueing and forwarding; it is not tool CPU time. `tool_execution_hooks`
 * is the sandbox's own boundary marker and is only attached by the inspector
 * when the attempt telemetry reports it as exact.
 */
export interface StepTiming {
  source: 'tool_execution_hooks' | 'session_timestamps' | null;
  startedAt: string | null;
  finishedAt: string | null;
  durationMs: number | null;
}

/** One MCP server a runtime named at init, and the status it gave it. */
export interface HarnessMcpServer {
  name: string;
  status: string | null;
}

/**
 * What a runtime said about the harness it started, quoted from the record.
 *
 * Claude Code builds its own system prompt inside the CLI and never puts one on
 * the wire, so this is not a prompt and is never presented as one. It is the
 * configuration the CLI itself attested at init: the tool menu it loaded, the
 * servers it reached, and the permission mode it ran under. Nothing here is
 * derived from a name or a convention — a reader sees what the runtime said.
 */
export interface HarnessInventory {
  /** The runtime's own statement of the CLI it ran, when it made one. */
  runtimeVersion: string | null;
  /** The model the runtime reported starting with. */
  model: string | null;
  permissionMode: string | null;
  tools: string[];
  /** True when the platform's bound cut the tool list short. */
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
  /** True when any source payload was truncated by the platform. */
  truncated: boolean;
  timing: StepTiming;
  /** Assistant steps: the native message identity the runtime recorded. */
  nativeMessageId?: string;
  nativeItemId?: string;
  streaming?: boolean;
  inputText?: string;
  /**
   * User steps: set on a message the owner sent into the running turn (a
   * steer), with the number of the last step the agent took in that turn
   * before the turn took the message, or null when it had taken none.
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
   * Set when the records disagree — a repeated call id, or two results for one
   * call. The step stays visible and stops claiming a verified pairing.
   */
  ambiguity?: 'duplicate_call' | 'duplicate_result';
  /**
   * Event steps: what the runtime reported about the harness it started. Only
   * an event that carries such a report has one; the inspector shows the tabs
   * that read it only then.
   */
  harness?: HarnessInventory;
  /**
   * Runtime bookkeeping: excluded from execution counts, the timeline and the
   * step list. The stored records stay in Run details and in Session log.
   */
  diagnostic?: boolean;
  /**
   * Event steps: the host's count of an attempt's failed calls, shown as how
   * the run ended (`runOutcome.ts`). A view says its line from this.
   */
  runOutcome?: StepOutcome;
}

/** What the projection needs to know about a turn that the events cannot say. */
export interface TurnContext {
  /** Whether this attempt is the one still running, from the job row. */
  isAttemptActive: (jobId: string, attemptId: number) => boolean;
  /**
   * How this attempt's run ended, from the job row: null while it runs, for
   * an attempt before the row's last, and when no row says.
   */
  attemptOutcome?: (jobId: string, attemptId: number) => RunOutcome | null;
  inputs?: Array<{ jobId: string; turnNo: number; text: string; at: string | null }>;
}

// One reader per context: a page keeps its context while its turns' rows stay
// the same, and its reads then build only the turns that changed.
const readers = new WeakMap<TurnContext, ConversationStepsReader>();

/**
 * Project stored events into the steps a reader can select.
 *
 * Every stored event remains reachable: tool results join their call, known
 * protocol notifications share one log step per attempt, and other events
 * become their own steps. Grouping never changes the session-log export.
 *
 * Read again with the same context, as a page does for each event a running
 * turn streams, only the turns whose events changed are built again (see
 * `conversationSteps`); without one, the events are read whole.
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

/** The steps of the given events, read whole. */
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

  return steps;
}
