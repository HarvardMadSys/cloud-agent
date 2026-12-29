// What happened in an attempt beside the agent's answers and calls, as a step: who it is of, its
// line, and whether it counts as one of the agent's steps.

import { translate } from '@/lib/i18n/translate';
import { asRecord } from '@/lib/record';
import type { ToldSpan } from '@/lib/trajectory/spans';
import { readableValue } from '../adapt/events';
import { harnessOf } from './harnessInventory';
import {
  OUTCOME_LABEL,
  OUTCOME_STATUS,
  outcomeDetail,
  toolErrorCount,
  type RunOutcome,
} from './runOutcome';
import { preview } from './stepLine';
import type { StepActor, TrajectoryStep } from './trajectorySteps';
import { stepName } from './trajectoryStepText';

/** What the platform did to prepare or save the container and its workspace. */
const OF_WORKSPACE: ReadonlySet<string> = new Set([
  'started',
  'initial_archive',
  'workspace_preparing',
  'checked_out',
  'base_imported',
  'uploads_imported',
  'setup',
  'environment_prepared',
  'workspace_ready',
  'shared_tool_errors_observed',
  'shared_workspace_settled',
]);

/** What the agent's session reports about itself. */
const OF_RUNTIME: ReadonlySet<string> = new Set([
  'init',
  'turn_started',
  'api_retry',
  'rate_limit',
  'context_injection',
  'context_prune',
  'context_snapshot',
  'compaction_start',
  'compaction_summary',
  'summary_replaced',
  'background_task_ended',
  'result',
  'error',
  'usage',
  'raw',
  'unread',
  'runtime_log',
  'turn_diff',
  'agent',
]);

/** A name on neither list reads as the system's, so a new one is never taken for either. */
function actorOf({ name, data }: ToldSpan): StepActor {
  if (name === 'diff') return 'tool';
  if (OF_WORKSPACE.has(name ?? '')) return 'workspace';
  return OF_RUNTIME.has(name ?? '') || 'notification' in data ? 'runtime' : 'system';
}

/** The events that count as steps of the turn. Of the others, only one that failed does. */
const COUNTED: ReadonlySet<string> = new Set([
  'error',
  'attempt_aborted',
  'attempt_superseded',
  'diff',
]);
/** The model's provider was asked again. It is listed, and is no failure of the turn's. */
const RETRY = 'api_retry';
/** Bookkeeping, however it came out. */
const NEVER_COUNTED: ReadonlySet<string> = new Set([
  RETRY,
  'unread',
  'unopened',
  'agent',
  'raw',
  'runtime_log',
  'turn_diff',
]);

function isCounted({ name, state, data }: ToldSpan): boolean {
  if (NEVER_COUNTED.has(name ?? '')) return false;
  return state === 'failed' || COUNTED.has(name ?? '') || 'notification' in data;
}

const PLAIN: ReadonlySet<string> = new Set(['string', 'number', 'boolean']);

/** An event's words, or else its plain facts. The words of a `result` are the answer's own. */
function detailOf({ name, output, data }: ToldSpan): string {
  if ('notification' in data) {
    const params = asRecord(asRecord(data.notification).params);
    return preview(params.summary ?? params.message ?? params.error ?? params);
  }
  const words = name === 'result' ? '' : preview(output);
  const facts = Object.entries(data).flatMap(([key, value]) =>
    PLAIN.has(typeof value) && value !== '' && key !== 'usage_scope'
      ? [`${key}: ${String(value)}`]
      : [],
  );
  return words || preview(facts.join(' · '));
}

type EventFields = Pick<TrajectoryStep, 'kind' | 'lane' | 'actor' | 'label' | 'detail' | 'status'> &
  Partial<TrajectoryStep>;

/** A result of a call that nothing else tells of. */
function resultWithoutCall({ output, state, facts }: ToldSpan): EventFields {
  const text = readableValue(output);
  const failed = state === 'failed';
  return {
    kind: 'tool',
    lane: 'tools',
    actor: 'tool',
    ...stepName('toolResult'),
    detail: preview(text),
    status: failed ? 'failed' : facts.status === 'skipped' ? 'skipped' : 'recorded',
    result: { text, isError: failed, exitCode: facts.exit_code ?? null },
  };
}

/**
 * The host's count of an attempt's failed calls, as the step that ends the run, named by how the
 * turn's row says the run ended. Only a run that failed is drawn as failed.
 */
function endOfRun(toolErrors: number, outcome: RunOutcome | null): EventFields {
  const runOutcome = { outcome, toolErrors };
  return {
    kind: 'event',
    lane: 'other',
    actor: 'runtime',
    ...stepName(outcome ? OUTCOME_LABEL[outcome] : 'toolErrors'),
    detail: outcomeDetail((name, vars) => translate('en', name, vars), runOutcome),
    status: outcome ? OUTCOME_STATUS[outcome] : 'recorded',
    runOutcome,
  };
}

/** What an event's step says. `outcome` is how the run ended whose attempt it is in. */
export function eventFields(span: ToldSpan, outcome: RunOutcome | null): EventFields {
  if (span.name === 'tool_result') return resultWithoutCall(span);
  const toolErrors = span.name === 'error' ? toolErrorCount(readableValue(span.output)) : null;
  if (toolErrors !== null) return endOfRun(toolErrors, outcome);
  const harness = harnessOf(span.data);
  const isRetry = span.name === RETRY;
  const failed = !isRetry && (span.state === 'failed' || span.name === 'error');
  return {
    kind: 'event',
    lane: span.name === 'diff' ? 'tools' : 'other',
    actor: actorOf(span),
    ...(span.name === 'runtime_log' ? stepName('runtimeRecords') : { label: span.name ?? 'event' }),
    detail: detailOf(span),
    status: failed ? 'failed' : 'recorded',
    ...(harness ? { harness } : {}),
    ...(isCounted(span) ? {} : { diagnostic: true }),
    ...(isRetry ? { listed: true } : {}),
  };
}
