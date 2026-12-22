'use client';

// One recorded call as a chip. A received result is only received, so it draws no mark, and only a
// failed call is red.

import { useT } from '@/components/providers';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import type { AgentEvent, ToolUseEvent } from '../types';
import { OutcomeMark, ToolIcon, type CallOutcome } from './activityIcons';
import { startsSubagent } from './activityOverview';
import { SubagentSwitch } from './SubagentSwitch';
import { toolKind, toolSummary } from './toolSummary';
import type { TranscriptPresentation } from './transcriptPresentation';
import { useChanged } from './useArrivals';
import { formatDuration } from '@/lib/metricFormat';

export type InspectTranscriptEvent = (event: AgentEvent, jobId: string) => void;

function callOutcome(event: ToolUseEvent): CallOutcome {
  const state = event.resultState;
  if (state === 'unknown') return 'unknown';
  if (event.stoppedByOwner) return 'stopped';
  if (state === 'cancelled') return 'cancelled';
  if (state === 'skipped') return 'skipped';
  if (event.outputIsError || state === 'failed') return 'failed';
  if (state === 'not_recorded') return 'not_recorded';
  if (state === 'waiting') return 'waiting';
  if (state === 'received' || event.output !== undefined) return 'received';
  return 'not_recorded';
}

const OUTCOME_LABELS: Record<CallOutcome, TranslationKey> = {
  received: 'transcript.callReceived',
  failed: 'transcript.callFailed',
  skipped: 'transcript.callSkipped',
  waiting: 'transcript.callWaiting',
  cancelled: 'transcript.callCancelled',
  stopped: 'transcript.callStopped',
  not_recorded: 'transcript.callNotRecorded',
  unknown: 'transcript.callUnknown',
};

export function toolResultLabel(event: ToolUseEvent, t: Translator): string {
  return t(OUTCOME_LABELS[callOutcome(event)]);
}

export function callFailed(event: ToolUseEvent): boolean {
  return callOutcome(event) === 'failed';
}

const SAID_OUTCOMES: ReadonlySet<CallOutcome> = new Set([
  'failed',
  'skipped',
  'stopped',
  'cancelled',
  'unknown',
]);

export function CallOutcomeMark({ event }: { event: ToolUseEvent }) {
  const t = useT();
  const outcome = callOutcome(event);
  return (
    <OutcomeMark
      outcome={outcome}
      label={t(OUTCOME_LABELS[outcome])}
      showLabel={SAID_OUTCOMES.has(outcome)}
    />
  );
}

/** A call's recorded duration, when it is a second or more. */
export function callDuration(event: ToolUseEvent): string | null {
  return event.durationMs !== undefined && event.durationMs >= 1000
    ? formatDuration(event.durationMs)
    : null;
}

/** An MCP tool goes by its own name, with its server beside it. Compact shows the name alone. */
function chipLabel(event: ToolUseEvent, presentation?: TranscriptPresentation) {
  const summary = toolSummary(event);
  const split = summary.indexOf(': ');
  const tool = split < 0 ? summary : summary.slice(0, split);
  const subject = presentation === 'compact' || split < 0 ? undefined : summary.slice(split + 2);
  const mcp = /^mcp__(.+?)__(.+)$/.exec(tool);
  return {
    summary,
    name: mcp ? mcp[2] : tool,
    server: mcp ? mcp[1] : event.mcpServer,
    subject,
  };
}

/** A stopped or cancelled call did nothing wrong, so it keeps the plain ground. */
function chipTone(event: ToolUseEvent, outcome: CallOutcome): string {
  if (outcome === 'failed')
    return 'bg-rose-50 ring-1 ring-inset ring-rose-200 dark:bg-rose-500/10 dark:ring-rose-500/30';
  if (outcome === 'unknown')
    return 'bg-amber-50 ring-1 ring-inset ring-amber-200 dark:bg-amber-500/10 dark:ring-amber-500/30';
  if (startsSubagent(event))
    return 'bg-violet-50 ring-1 ring-inset ring-violet-200 dark:bg-violet-500/10 dark:ring-violet-500/30';
  return 'bg-gray-100 dark:bg-gray-800';
}

export function ToolCallChip({
  event,
  blockKey,
  presentation,
  jobId,
  onInspectEvent,
  nested = false,
}: {
  event: ToolUseEvent;
  blockKey?: string;
  presentation?: TranscriptPresentation;
  jobId?: string;
  onInspectEvent?: InspectTranscriptEvent;
  /** Drawn under the call that started its subagent, which already names it. */
  nested?: boolean;
}) {
  const t = useT();
  const kind = toolKind(event);
  const outcome = callOutcome(event);
  const resultLabel = t(OUTCOME_LABELS[outcome]);
  const duration = callDuration(event);
  const timed = useChanged(duration);
  const { summary, name, server, subject } = chipLabel(event, presentation);
  const label = (
    <>
      {server ? <span className="text-secondary">{server} · </span> : null}
      <span className="font-medium text-gray-800 dark:text-gray-200">{name}</span>
      {subject ? <span className="text-secondary"> {subject}</span> : null}
    </>
  );
  return (
    <li
      data-block-key={blockKey}
      title={`${summary} · ${resultLabel}`}
      className={`inline-flex min-w-0 max-w-full items-center gap-1.5 rounded-md px-2 py-1 ${chipTone(event, outcome)}`}
    >
      <ToolIcon
        kind={kind}
        className={kind === 'subagent' ? 'text-violet-600 dark:text-violet-400' : undefined}
      />
      {event.parentToolUseId && !nested ? (
        <span
          title={t('transcript.delegatedBy', { id: event.parentToolUseId })}
          className="shrink-0 text-[12px] text-gray-600 dark:text-gray-400"
        >
          {t('transcript.subagentTool')}
        </span>
      ) : null}
      {onInspectEvent && jobId ? (
        <button
          type="button"
          onClick={() => onInspectEvent(event, jobId)}
          aria-label={t('transcript.inspectTool', { summary })}
          className="ui-focus-ring min-w-0 max-w-80 truncate rounded text-left hover:underline"
        >
          {label}
        </button>
      ) : (
        <span className="min-w-0 max-w-80 truncate">{label}</span>
      )}
      {duration ? (
        <span className={`shrink-0 tabular-nums text-muted ${timed ? 'ui-enter' : ''}`}>
          {duration}
        </span>
      ) : null}
      <OutcomeMark outcome={outcome} label={resultLabel} showLabel={SAID_OUTCOMES.has(outcome)} />
      <SubagentSwitch event={event} jobId={jobId} compact />
    </li>
  );
}
