'use client';

// One recorded call, drawn as a chip in a run of calls: the kind of tool, the
// tool's name and what it ran on, how long it took, and how it ended as its
// record says. A name or a command never says the call succeeded, and a
// received result is only received: it draws no mark, so the marks a reader
// sees are the calls that failed, were stopped or cancelled, or have no result
// yet. Only a failed call is red, since only a failure may need the reader to act.

import { useT } from '@/components/providers';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import type { AgentEvent } from '../types';
import { OutcomeMark, ToolIcon, type CallOutcome } from './activityIcons';
import { startsSubagent } from './activityOverview';
import { SubagentSwitch } from './SubagentSwitch';
import { toolKind, toolSummary } from './toolSummary';
import type { TranscriptPresentation } from './transcriptPresentation';
import { useChanged } from './useArrivals';
import { formatDuration } from '@/lib/metricFormat';

export type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

export type InspectTranscriptEvent = (event: AgentEvent, jobId: string) => void;

/** How a call ended, from its recorded result and whether the owner stopped its attempt. */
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

/** Whether a call failed: the one ending drawn in red, since the reader may need to act on it. */
export function callFailed(event: ToolUseEvent): boolean {
  return callOutcome(event) === 'failed';
}

/** The outcomes a reader is told in words as well as by their mark. */
const SAID_OUTCOMES: ReadonlySet<CallOutcome> = new Set([
  'failed',
  'skipped',
  'stopped',
  'cancelled',
  'unknown',
]);

/** How a call ended: its mark, and its words where they matter. */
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

/** A call's recorded duration, when it is long enough to be worth reading: a second or more. */
export function callDuration(event: ToolUseEvent): string | null {
  return event.durationMs !== undefined && event.durationMs >= 1000
    ? formatDuration(event.durationMs)
    : null;
}

/**
 * A call's name and subject as its chip reads them, from `toolSummary`. An MCP
 * tool goes by its own name, with the server it belongs to beside it.
 * Compact shows the name alone.
 */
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

/**
 * A chip's ground: the calls a reader should find first stand out of a run. A
 * stopped or cancelled call did nothing wrong, so it keeps the plain ground and
 * only says how it ended.
 */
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
      {event.diffStat ? (
        <span className="max-w-20 shrink-0 truncate font-mono text-muted" title={event.diffStat}>
          {event.diffStat}
        </span>
      ) : null}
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
