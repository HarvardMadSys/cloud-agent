'use client';

// One call in a run's details, drawn as a line of a terminal log: a dot for
// how the call ended, the tool and what it ran on, then its recorded input
// and result indented under it. A long result shows its first lines and opens
// to the rest. The dot never says a call succeeded: a received result is only
// received, so it draws the plain dot, and only the outcomes a reader should
// find (failed, waiting, stopped, cancelled, unknown) take a colour or a ring.
// Only a failed call is red. A stopped call whose result is the runtime's
// message to the agent says no output was recorded, and only the Detailed
// view shows the message.

import { useId, useState } from 'react';

import { useT } from '@/components/providers';
import {
  CallOutcomeMark,
  callDuration,
  callFailed,
  toolResultLabel,
  type ToolUseEvent,
} from './ToolCallChip';
import { isStopNotice } from './stopNotice';
import { toolSummary } from './toolSummary';

/** The lines of a result shown before it is opened. */
export const RESULT_PREVIEW_LINES = 8;

const DOT_TONES = {
  received: 'bg-gray-400 dark:bg-gray-500',
  failed: 'bg-rose-600 dark:bg-rose-400',
  waiting: 'bg-amber-500 animate-pulse motion-reduce:animate-none',
  hollow: 'border border-gray-400 dark:border-gray-500',
} as const;

function dotTone(event: ToolUseEvent): string {
  if (callFailed(event)) return DOT_TONES.failed;
  if (event.resultState === 'waiting') return DOT_TONES.waiting;
  if (event.resultState === 'received' || (!event.resultState && event.output !== undefined))
    return DOT_TONES.received;
  return DOT_TONES.hollow;
}

/** What the call ran on, without the tool's name the heading already gives. */
function subjectOf(event: ToolUseEvent): string | undefined {
  const summary = toolSummary(event);
  const split = summary.indexOf(': ');
  return split < 0 ? undefined : summary.slice(split + 2);
}

function inputText(event: ToolUseEvent): string {
  if (event.input === undefined) return event.detail;
  return typeof event.input === 'string' ? event.input : JSON.stringify(event.input, null, 2);
}

/** A gutter glyph drawn before a line of the log, out of its text and selection. */
const GUTTER = 'relative pl-6 before:absolute before:left-0 before:select-none before:text-muted';
const INPUT_GUTTER = `${GUTTER} before:content-['$']`;
const RESULT_GUTTER = `${GUTTER} before:content-['⎿']`;

/**
 * A stopped call's result that is only the runtime's message to the agent: no
 * output of the call's own. Detailed shows the message under its own heading.
 */
function StopNoticeResult({ output, detailed }: { output: string[]; detailed: boolean }) {
  const t = useT();
  return (
    <>
      <p className={`${RESULT_GUTTER} text-xs text-muted`}>{t('transcript.noOutputBeforeStop')}</p>
      {detailed ? (
        <div className="space-y-0.5 pl-6">
          <p className="text-[12px] text-muted">{t('transcript.agentNotice')}</p>
          <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words font-mono text-[12px] leading-relaxed text-gray-700 dark:text-gray-300">
            {output.join('\n')}
          </pre>
        </div>
      ) : null}
    </>
  );
}

/** A call's result: its first lines, with the rest behind a toggle. */
function CallResult({ event, detailed }: { event: ToolUseEvent; detailed: boolean }) {
  const t = useT();
  const id = useId();
  const [open, setOpen] = useState(false);
  if (event.output === undefined) {
    return (
      <p className={`${RESULT_GUTTER} text-xs text-muted`}>
        {event.resultState === 'waiting'
          ? t('transcript.waitingResult')
          : toolResultLabel(event, t)}
      </p>
    );
  }
  if (isStopNotice(event.resultState, event.outputIsError))
    return <StopNoticeResult output={event.output} detailed={detailed} />;
  const full = event.output.join('\n');
  const lines = full.split('\n');
  // Folding a single line would hide no more than the toggle costs.
  const hidden = lines.length - RESULT_PREVIEW_LINES;
  const foldable = hidden > 1;
  const shown = foldable && !open ? lines.slice(0, RESULT_PREVIEW_LINES) : lines;
  const tone = callFailed(event)
    ? 'text-rose-700 dark:text-rose-300'
    : 'text-gray-800 dark:text-gray-200';
  return (
    <>
      <pre
        id={id}
        className={`${RESULT_GUTTER} max-h-96 overflow-auto whitespace-pre-wrap break-words font-mono text-xs leading-relaxed ${tone}`}
      >
        {full ? shown.join('\n') : t('transcript.noOutputText')}
      </pre>
      {foldable ? (
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen(!open)}
          className="ui-focus-ring ml-6 rounded font-mono text-[12px] text-muted hover:text-foreground"
        >
          {open
            ? t('transcript.resultFewerLines')
            : t('transcript.resultMoreLines', { count: hidden })}
        </button>
      ) : null}
    </>
  );
}

/** One call's recorded input and result, as the run's details show them. */
export function CallLogEntry({
  event,
  number,
  detailed,
}: {
  event: ToolUseEvent;
  number: number;
  /** Whether the transcript is in its Detailed view, which shows a stop's message to the agent. */
  detailed: boolean;
}) {
  const t = useT();
  const duration = callDuration(event);
  const subject = subjectOf(event);
  return (
    <section className="min-w-0 py-2">
      <p className="flex min-w-0 items-center gap-x-2 text-xs">
        <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${dotTone(event)}`} />
        <span className="shrink-0 font-semibold text-gray-900 dark:text-gray-100">
          {t('transcript.callNumber', { tool: event.tool, number })}
        </span>
        {subject ? (
          <span title={subject} className="min-w-0 truncate font-mono text-[12px] text-muted">
            ({subject})
          </span>
        ) : null}
        {event.diffStat ? (
          <span className="shrink-0 font-mono text-[12px] text-muted">{event.diffStat}</span>
        ) : null}
        <span className="ml-auto flex shrink-0 items-center gap-2 pl-2">
          {duration ? <span className="tabular-nums text-muted">{duration}</span> : null}
          {/* Without output, the result below says how the call ended. */}
          {event.output !== undefined ? <CallOutcomeMark event={event} /> : null}
        </span>
      </p>
      {/* The input and result stay siblings: one log line each under the heading. */}
      <div className="ml-[3px] mt-1 min-w-0 space-y-1 border-l border-gray-200 pl-3 dark:border-gray-700">
        <span className="sr-only">{t('transcript.call')}</span>
        <pre
          className={`${INPUT_GUTTER} max-h-48 overflow-auto whitespace-pre-wrap break-words font-mono text-[12px] leading-relaxed text-muted`}
        >
          {inputText(event)}
        </pre>
        <span className="sr-only">{t('transcript.result')}</span>
        <CallResult event={event} detailed={detailed} />
      </div>
    </section>
  );
}
