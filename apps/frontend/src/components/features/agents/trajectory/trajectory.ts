// The trajectory model: one row per stored event, unfolded.
//
// The chat view is a *reading* of the stream — tool results fold into the call
// that made them, repeated thinking collapses to one status line, and anything
// the normalizer did not recognize is dropped. That is right for reading and
// wrong for inspecting: someone asking "what actually happened in this turn"
// needs the rows the platform stored, in the order it stored them, including
// the ones no view knows how to render.
//
// So this projects the raw API events rather than the display model. Nothing
// here is folded, deduplicated, or hidden.

import type { AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { asRecord, asText } from './payload';

/** The lanes the minimap groups events into, coarse on purpose. */
export type TrajectoryLane = 'input' | 'model' | 'tools' | 'other';

export interface TrajectoryRow {
  id: number;
  /** Which turn of the thread this row belongs to. */
  turnNo: number;
  attemptId: number;
  seq: number;
  eventType: string;
  /** Who or what this row is, in the vocabulary the reader sees. */
  actor: 'user' | 'assistant' | 'tool' | 'context' | 'system' | 'runtime' | 'workspace';
  lane: TrajectoryLane;
  /** One-line label: the tool's name, the lifecycle phase, the event type. */
  label: string;
  /** Compact preview of what the row carries, already truncated. */
  detail: string;
  at: string | null;
  isError: boolean;
  payload: Record<string, unknown>;
  /** For a tool call: the result row that answered it, when one is stored. */
  resultOf?: number;
  /** Milliseconds from a tool call to its result, when both carry a time. */
  durationMs?: number;
}

const LANE_BY_TYPE: Record<string, TrajectoryLane> = {
  message: 'model',
  thinking: 'model',
  usage: 'other',
  // The first lane is the user's: their prompts and steers. A recorded system
  // prompt or context is neither, so it is on Other, under its own badge.
  context: 'other',
  system: 'other',
  tool_use: 'tools',
  tool_result: 'tools',
  diff: 'tools',
  lifecycle: 'other',
  error: 'other',
  raw: 'other',
};

const ACTOR_BY_TYPE: Record<string, TrajectoryRow['actor']> = {
  message: 'assistant',
  thinking: 'assistant',
  tool_use: 'assistant',
  tool_result: 'tool',
  diff: 'tool',
  usage: 'runtime',
  context: 'context',
  system: 'system',
  lifecycle: 'runtime',
  error: 'runtime',
  raw: 'runtime',
};

/**
 * Lifecycle phases in which the platform prepares, saves or publishes the
 * container and its workspace, rather than the agent session doing anything.
 */
const WORKSPACE_PHASES: ReadonlySet<string> = new Set([
  'started',
  'initial_archive',
  'workspace_preparing',
  'workspace_reused',
  'workspace_created',
  'checked_out',
  'base_imported',
  'context_restored',
  'uploads_imported',
  'setup',
  'environment_prepared',
  'workspace_ready',
  'workspace_finalizing',
  'shared_tool_errors_observed',
  'shared_workspace_settled',
  'publishing',
  'published',
  'shared_snapshot_publishing',
  'shared_snapshot_published',
]);

/** Lifecycle phases the agent session reports about itself: its start, compactions, its end. */
const SESSION_PHASES: ReadonlySet<string> = new Set([
  'init',
  'turn_started',
  'api_retry',
  'rate_limit',
  'context_injection',
  'context_prune',
  'context_snapshot',
  'compaction_start',
  'compaction_summary',
  'compaction_aborted',
  'compact_boundary',
  'background_task_ended',
  'result',
]);

/**
 * Who a lifecycle row is, from its phase rather than its type: the platform
 * preparing the workspace, or the agent session's own milestones. A phase on
 * neither list reads as the system's, so a new one is never taken for either.
 */
function lifecycleActor(payload: Record<string, unknown>): TrajectoryRow['actor'] {
  const phase = asText(payload.phase);
  if (WORKSPACE_PHASES.has(phase)) return 'workspace';
  if (SESSION_PHASES.has(phase)) return 'runtime';
  return 'system';
}

function actorOf(eventType: string, payload: Record<string, unknown>): TrajectoryRow['actor'] {
  if (eventType === 'lifecycle') return lifecycleActor(payload);
  // Own entries only: a type of `__proto__` must not find Object.prototype's.
  return Object.hasOwn(ACTOR_BY_TYPE, eventType) ? ACTOR_BY_TYPE[eventType] : 'runtime';
}

/** A single line, trimmed and bounded — rows are one line high. */
export function preview(value: unknown, limit = 160): string {
  return boundedLine(value, limit).text;
}

/**
 * `preview`, and whether it cut the line. A cut line is final for text that
 * only grows: whatever is appended lies past the part it shows.
 */
export function boundedLine(value: unknown, limit = 160): { text: string; full: boolean } {
  const text = asText(value).replace(/\s+/g, ' ').trim();
  return text.length > limit
    ? { text: `${text.slice(0, limit - 1)}…`, full: true }
    : { text, full: false };
}

function labelOf(eventType: string, payload: Record<string, unknown>): string {
  if (eventType === 'tool_use') return asText(payload.name || payload.tool) || 'tool';
  if (eventType === 'lifecycle') return asText(payload.phase) || 'lifecycle';
  return eventType;
}

/**
 * What a lifecycle row says beyond its phase: its text, then its scalar
 * facts as `key: value` pairs.
 *
 * The phase is already the label, and nested reports (a harness inventory, a
 * snapshot) have their own tabs. A phase's own text, such as a compaction
 * summary or an injected skill, leads the line. The text of a `result` is the
 * assistant's answer, which its own row above already shows: repeating it
 * attributed one sentence to the model and to the platform.
 */
function lifecycleDetail(payload: Record<string, unknown>): string {
  const ownText = asText(payload.phase) === 'result' ? '' : asText(payload.text);
  const facts: string[] = ownText ? [ownText] : [];
  for (const [key, value] of Object.entries(payload)) {
    if (key === 'phase' || key === 'text') continue;
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
      facts.push(`${key}: ${String(value)}`);
    }
  }
  return preview(facts.join(' · '));
}

function detailOf(eventType: string, payload: Record<string, unknown>): string {
  if (eventType === 'tool_use') {
    return preview(payload.detail ?? payload.input ?? payload.text);
  }
  if (eventType === 'tool_result') {
    return preview(payload.content ?? payload.output ?? payload.aggregated_output ?? payload.text);
  }
  if (eventType === 'lifecycle') return lifecycleDetail(payload);
  if (eventType === 'raw') {
    // The whole point of a raw row is that nobody parsed it. Show the line.
    return preview(payload.text ?? payload);
  }
  return preview(payload.text ?? payload.detail ?? payload);
}

/**
 * Project stored events into trajectory rows, pairing calls with results.
 *
 * Pairing is scoped to the attempt, because a retried turn repeats its tool
 * ids: matching on the bare id would time a call against another attempt's
 * answer. The duration is message-level — it opens when the model asked for
 * the call, so it carries whatever thinking preceded execution — and the view
 * says so rather than implying it measured the tool itself.
 */
export function toTrajectory(events: (AgentJobEventApi | AgentThreadEventApi)[]): TrajectoryRow[] {
  const resultByCall = new Map<string, AgentJobEventApi>();
  for (const event of events) {
    if (event.event_type !== 'tool_result') continue;
    const id = asText(asRecord(event.payload).tool_use_id);
    if (id) resultByCall.set(`${event.attempt_id}:${id}`, event);
  }

  return events.map((event) => {
    const payload = asRecord(event.payload);
    const eventType = event.event_type;
    const callId = eventType === 'tool_use' ? asText(payload.id) : '';
    const result = callId ? resultByCall.get(`${event.attempt_id}:${callId}`) : undefined;
    const started = event.created_at ? Date.parse(event.created_at) : NaN;
    const ended = result?.created_at ? Date.parse(result.created_at) : NaN;
    const durationMs =
      Number.isFinite(started) && Number.isFinite(ended) && ended >= started
        ? ended - started
        : undefined;

    return {
      id: event.id,
      turnNo: (event as AgentThreadEventApi).turn_no ?? 1,
      attemptId: event.attempt_id,
      seq: event.seq,
      eventType,
      // Own entries only: a type of `__proto__` must not find Object.prototype's.
      actor: actorOf(eventType, payload),
      lane: Object.hasOwn(LANE_BY_TYPE, eventType) ? LANE_BY_TYPE[eventType] : 'other',
      label: labelOf(eventType, payload),
      detail: detailOf(eventType, payload),
      at: event.created_at ?? null,
      isError:
        payload.is_error === true ||
        eventType === 'error' ||
        (typeof payload.exit_code === 'number' && payload.exit_code !== 0),
      payload,
      ...(result ? { resultOf: result.id } : {}),
      ...(durationMs !== undefined ? { durationMs } : {}),
    };
  });
}

/** Serialize the stored stream for download, exactly as the platform holds it. */
export function toSessionLog(events: (AgentJobEventApi | AgentThreadEventApi)[]): string {
  return events.map((event) => JSON.stringify(event)).join('\n');
}
