// One row per stored event, projected from the raw API events rather than Chat's display model:
// nothing is folded, deduplicated, or hidden, unknown types included.

import { asText } from './payload';
import { cutText } from '@/lib/cutText';
import { asRecord } from '@/lib/record';
import type { StoredEvent } from './trajectorySteps';

/** The lanes the minimap groups events into, coarse on purpose. */
export type TrajectoryLane = 'input' | 'model' | 'tools' | 'other';

export interface TrajectoryRow {
  /** Who or what this row is, in the vocabulary the reader sees. */
  actor: 'user' | 'assistant' | 'tool' | 'context' | 'system' | 'runtime' | 'workspace';
  lane: TrajectoryLane;
  /** One-line label: the tool's name, the lifecycle phase, the event type. */
  label: string;
  /** Compact preview of what the row carries, already truncated. */
  detail: string;
  isError: boolean;
}

const LANE_BY_TYPE: Record<string, TrajectoryLane> = {
  message: 'model',
  thinking: 'model',
  usage: 'other',
  // The input lane is the user's prompts and steers; a recorded system prompt or context is
  // neither.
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
 * Lifecycle phases in which the platform prepares, saves or publishes the container and its
 * workspace.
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

/** Lifecycle phases the agent session reports about itself. */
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

/** A phase on neither list reads as the system's, so a new one is never taken for either. */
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

export function preview(value: unknown, limit = 160): string {
  return boundedLine(value, limit).text;
}

/** A single trimmed line, and whether it was cut. A cut line is final for text that only grows. */
export function boundedLine(value: unknown, limit = 160): { text: string; full: boolean } {
  const text = asText(value).replace(/\s+/g, ' ').trim();
  return text.length > limit
    ? { text: `${cutText(text, limit - 1)}…`, full: true }
    : { text, full: false };
}

function labelOf(eventType: string, payload: Record<string, unknown>): string {
  if (eventType === 'tool_use') return asText(payload.name || payload.tool) || 'tool';
  if (eventType === 'lifecycle') return asText(payload.phase) || 'lifecycle';
  return eventType;
}

/**
 * What a lifecycle row says beyond its phase: its text, then its scalar facts. The text of a
 * `result` is the assistant's answer, which its own row already shows.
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
    return preview(payload.text ?? payload);
  }
  return preview(payload.text ?? payload.detail ?? payload);
}

export function toTrajectoryRow(event: StoredEvent): TrajectoryRow {
  const payload = asRecord(event.payload);
  const eventType = event.event_type;
  return {
    actor: actorOf(eventType, payload),
    // Own entries only: a type of `__proto__` must not find Object.prototype's.
    lane: Object.hasOwn(LANE_BY_TYPE, eventType) ? LANE_BY_TYPE[eventType] : 'other',
    label: labelOf(eventType, payload),
    detail: detailOf(eventType, payload),
    isError:
      payload.is_error === true ||
      eventType === 'error' ||
      (typeof payload.exit_code === 'number' && payload.exit_code !== 0),
  };
}

/** Serialize the stored stream for download, exactly as the platform holds it. */
export function toSessionLog(events: StoredEvent[]): string {
  return events.map((event) => JSON.stringify(event)).join('\n');
}
