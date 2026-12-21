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
import { preview, type TrajectoryLane, type TrajectoryRow } from './trajectory';
import { AnswerSteps } from './streamedAnswer';
import { createConversationStepsReader, type ConversationStepsReader } from './conversationSteps';
import { stepName, type StepLabel } from './trajectoryStepText';
import { projectProtocolEvents } from './trajectoryProtocol';
import { asRecord, asText, isTruncatedPayload } from './payload';
import {
  assistantStep,
  eventStep,
  orphanResultStep,
  readRecord,
  toolStep,
  userStep,
} from './trajectoryStepBuilders';
import {
  assistantKeyOf,
  jobIdOf,
  messageIdOf,
  scopeOf,
  toolStepKey,
  turnNoOf,
  usageIdOf,
} from './trajectoryStepIdentity';
import {
  attachUsage,
  indexCalls,
  linkDelegations,
  numberSteps,
  settleSteps,
} from './trajectoryStepPasses';
import { blockOf } from './trajectoryStepRecords';

/** A stored event, with or without the conversation labels a thread read adds. */
export type StoredEvent = AgentJobEventApi | AgentThreadEventApi;

/** The three detail shapes the inspector can render. */
export type StepKind = 'user' | 'assistant' | 'tool' | 'event';

/**
 * What the stored records can prove about a step. `waiting` is the only state
 * that claims something is still in flight, and it requires an active attempt.
 */
export type StepStatus =
  | 'completed'
  | 'failed'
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
}

/** What the projection needs to know about a turn that the events cannot say. */
export interface TurnContext {
  /** Whether this attempt is the one still running, from the job row. */
  isAttemptActive: (jobId: string, attemptId: number) => boolean;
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
  const calls = indexCalls(events);

  const steps: TrajectoryStep[] = [];
  const byKey = new Map<string, TrajectoryStep>();
  const answers = new AnswerSteps(byKey);
  const toolStepByKey = new Map<string, TrajectoryStep>();

  const pushUser = (
    jobId: string,
    turnNo: number,
    text: string,
    at: string | null,
    event?: StoredEvent,
  ): TrajectoryStep => {
    const key = `user:${jobId || `attempt:${event?.attempt_id}`}`;
    const current = byKey.get(key);
    if (current) {
      if (event) current.sourceEvents.push(event);
      return current;
    }
    const step = userStep(key, jobId, turnNo, text, at, event);
    byKey.set(key, step);
    steps.push(step);
    return step;
  };
  const inputs = new Map((context.inputs ?? []).map((input) => [input.jobId, input]));

  const pushAssistant = (event: StoredEvent, usageId: string): TrajectoryStep => {
    const step = assistantStep(event, usageId, context);
    byKey.set(step.key, step);
    steps.push(step);
    return step;
  };

  const pushTool = (event: StoredEvent): TrajectoryStep => {
    const step = toolStep(event, calls, context);
    toolStepByKey.set(step.key, step);
    byKey.set(step.key, step);
    steps.push(step);
    return step;
  };

  for (const event of events) {
    const payload = asRecord(event.payload);
    const usageId = usageIdOf(payload);
    const input = inputs.get(jobIdOf(event));
    if (input) pushUser(input.jobId, input.turnNo, input.text, input.at);

    if (event.event_type === 'input') {
      // A subagent's prompt is its delegating call's input, not this turn's.
      if (asText(payload.parent_tool_use_id) || asText(payload.agent_thread_id)) continue;
      const step = pushUser(
        jobIdOf(event),
        turnNoOf(event),
        asText(payload.text),
        event.created_at ?? null,
        event,
      );
      if (!input) {
        step.inputText = asText(payload.text);
        step.detail = preview(payload.text);
      }
      step.truncated ||= isTruncatedPayload(payload);
      continue;
    }

    // An answer still being written: one step per answer, grown by its pieces,
    // until the complete message with the same preview id takes its place.
    const previewId = event.event_type === 'message' ? asText(payload.preview_id) : '';
    const previewKey = `preview:${scopeOf(event)}:${previewId}`;
    if (previewId && typeof payload.stream_state === 'string') {
      const rewrite = payload.stream_state === 'reset';
      if (answers.addPiece(previewKey, event, asText(payload.text), rewrite)) continue;
      const step = pushAssistant(event, '');
      byKey.delete(step.key);
      step.key = previewKey;
      byKey.set(previewKey, step);
      continue;
    }
    let previewSources: StoredEvent[] = [];
    let previewIndex = -1;
    const previewStep = previewId
      ? answers.complete(previewKey, assistantKeyOf(event, messageIdOf(payload)))
      : undefined;
    if (previewStep) {
      // Its pieces stay reachable through the step that has the whole text.
      previewIndex = steps.indexOf(previewStep);
      steps.splice(previewIndex, 1);
      previewSources = previewStep.sourceEvents;
    }

    if (event.event_type === 'message' || event.event_type === 'thinking') {
      const messageId = messageIdOf(payload);
      const key = assistantKeyOf(event, messageId);
      const current = byKey.get(key);
      if (current && current.kind === 'assistant') {
        const block = blockOf(event);
        current.sourceEvents.push(...previewSources, event);
        if (block) {
          if (typeof payload.native_item_id === 'string') {
            const channel = asText(payload.stream_channel) || 'summary';
            const previous = current.blocks?.find(
              (item) => item.type === block.type && (item.channel ?? 'summary') === channel,
            );
            if (payload.stream_state === 'delta') block.text = (previous?.text ?? '') + block.text;
            block.channel = channel;
            current.blocks = [
              ...(current.blocks ?? []).filter(
                (item) => !(item.type === block.type && (item.channel ?? 'summary') === channel),
              ),
              block,
            ];
            current.streaming = typeof payload.stream_state === 'string';
          } else {
            current.blocks = [...(current.blocks ?? []), block];
          }
          current.detail = preview(
            (current.blocks ?? [])
              .filter((item) => item.type === 'text')
              .map((item) => item.text)
              .join(' ') || block.text,
          );
          if (current.streaming) {
            current.status = context.isAttemptActive(jobIdOf(event), event.attempt_id)
              ? 'waiting'
              : 'recorded';
          } else if (block.type === 'text') {
            current.status = 'completed';
            Object.assign(current, stepName('assistant'));
          } else if (typeof payload.native_item_id === 'string') {
            current.status = 'recorded';
          }
        }
        current.truncated = current.truncated || isTruncatedPayload(payload);
        continue;
      }
      const step = pushAssistant(event, messageId);
      if (previewSources.length) {
        step.sourceEvents.unshift(...previewSources);
        // Where the answer was being written, not after what followed it.
        steps.splice(previewIndex, 0, steps.pop() as TrajectoryStep);
      }
      continue;
    }

    if (event.event_type === 'tool_use') {
      const callId = asText(payload.id);
      const key = toolStepKey(event, callId);
      const existing = toolStepByKey.get(key);
      if (existing) {
        // The same call id twice in one attempt: keep both records on the step
        // and stop claiming a verified pairing.
        existing.sourceEvents.push(event);
        existing.ambiguity = 'duplicate_call';
        continue;
      }
      // DSH groups tool-call blocks by their owning model message. A tool
      // item ID only identifies the call; it cannot create a model message.
      const parentKey = usageId ? assistantKeyOf(event, usageId) : '';
      if (parentKey && !byKey.has(parentKey)) pushAssistant(event, usageId);
      const step = pushTool(event);
      if (parentKey && byKey.get(parentKey)?.kind === 'assistant') {
        step.parentKey = parentKey;
        const parent = byKey.get(parentKey);
        parent?.toolKeys?.push(step.key);
        if (parent && !parent.sourceEvents.some((source) => source.id === event.id)) {
          parent.sourceEvents.push(event);
        }
      }
      continue;
    }

    if (event.event_type === 'tool_result') {
      const callId = asText(payload.tool_use_id);
      if (callId && toolStepByKey.has(toolStepKey(event, callId))) continue; // joined to its call
      steps.push(orphanResultStep(event, payload, callId));
      continue;
    }

    if (event.event_type === 'tool_output') {
      // The call indexes all its fragments before rendering; an orphan stays
      // available as a runtime record instead of inventing a completed result.
      const id = asText(payload.tool_use_id);
      if (calls.callCounts.has(`${scopeOf(event)}:${id}`)) continue;
    }

    const reading = readRecord(event, payload);
    const key = reading.runtimeNotification
      ? `runtime:${scopeOf(event)}`
      : `event:${jobIdOf(event)}:${event.attempt_id}:${event.id}`;
    if (reading.runtimeNotification) {
      const existing = byKey.get(key);
      if (existing) {
        existing.sourceEvents.push(event);
        existing.truncated ||= isTruncatedPayload(payload);
        existing.detail = `${existing.sourceEvents.length} runtime records`;
        continue;
      }
    }
    const step = eventStep(event, payload, key, reading);
    byKey.set(key, step);
    steps.push(step);
  }

  for (const input of inputs.values()) pushUser(input.jobId, input.turnNo, input.text, input.at);
  linkDelegations(steps, toolStepByKey);
  // A queued turn may have an input but no stored event yet.
  steps.sort((left, right) => left.turnNo - right.turnNo);
  attachUsage(steps, byKey);
  settleSteps(steps, originals, context);
  numberSteps(steps);

  return steps;
}
