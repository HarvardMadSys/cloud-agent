'use client';

// One call in a run's details, drawn as a line of a terminal log: a dot for
// how the call ended, the tool and what it ran on, then its recorded input
// and result indented under it. A command reads as `$ command` under its
// description, with the exit code its result states, a change as the diff it
// asked for, and a read as its file and lines (`toolCallReading.ts`); any
// other call shows its arguments as recorded. A long result shows its first
// lines and opens to the rest, and a command's its last lines, where it says
// how it ended. The dot never says a call succeeded: a received result is only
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
import {
  lineRangeText,
  readToolCall,
  recordedExitCode,
  type ToolCallReading,
  withoutExitLine,
} from './toolCallReading';
import { DiffCounts, ExitCodeBadge, InlineDiff } from './ToolCallReadingView';
import { toolSummary } from './toolSummary';

/** The lines of a result shown before it is opened. */
export const RESULT_PREVIEW_LINES = 8;

const DOT_TONES = {
  received: 'bg-gray-400 dark:bg-gray-500',
  failed: 'bg-rose-600 dark:bg-rose-400',
  waiting: 'bg-amber-500 ui-pulse motion-reduce:animate-none',
  hollow: 'border border-gray-400 dark:border-gray-500',
} as const;

function dotTone(event: ToolUseEvent): string {
  if (callFailed(event)) return DOT_TONES.failed;
  if (event.resultState === 'waiting') return DOT_TONES.waiting;
  if (
    event.resultState === 'received' ||
    event.resultState === 'skipped' ||
    (!event.resultState && event.output !== undefined)
  )
    return DOT_TONES.received;
  return DOT_TONES.hollow;
}

/** What the call ran on, without the tool's name the heading already gives. */
function subjectOf(event: ToolUseEvent): string | undefined {
  const summary = toolSummary(event);
  const split = summary.indexOf(': ');
  return split < 0 ? undefined : summary.slice(split + 2);
}

/**
 * What the heading says the call ran on: a command's description, which the
 * `$ command` under it does not repeat, or a file with its lines or counts.
 */
function CallSubject({ event, reading }: { event: ToolUseEvent; reading: ToolCallReading | null }) {
  const t = useT();
  if (reading?.kind === 'command') {
    return reading.description ? (
      <span title={reading.description} className="min-w-0 truncate text-[12px] text-secondary">
        ({reading.description})
      </span>
    ) : null;
  }
  const subject = reading ? reading.path : subjectOf(event);
  return (
    <>
      {subject ? (
        <span title={subject} className="min-w-0 truncate font-mono text-[12px] text-secondary">
          ({subject})
        </span>
      ) : null}
      {reading?.kind === 'read' && reading.lines ? (
        <span className="shrink-0 text-[12px] text-secondary">
          {lineRangeText(t, reading.lines)}
        </span>
      ) : null}
      {reading?.kind === 'change' ? (
        <span className="text-[12px]">
          <DiffCounts reading={reading} />
        </span>
      ) : null}
    </>
  );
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
      <p className={`${RESULT_GUTTER} text-xs text-secondary`}>
        {t('transcript.noOutputBeforeStop')}
      </p>
      {detailed ? (
        <div className="space-y-0.5 pl-6">
          <p className="text-[12px] text-secondary">{t('transcript.agentNotice')}</p>
          <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words font-mono text-[12px] leading-relaxed text-gray-700 dark:text-gray-300">
            {output.join('\n')}
          </pre>
        </div>
      ) : null}
    </>
  );
}

/**
 * A call's result: its first lines, or with `fromEnd` its last, with the rest
 * behind a toggle on the side they were cut from.
 */
/** A call's result; a failed command's starts after the exit code line its badge shows. */
function resultText(output: string[], failedCommand: boolean | undefined): string {
  return withoutExitLine(output.join('\n'), failedCommand);
}

function CallResult({
  event,
  detailed,
  fromEnd = false,
}: {
  event: ToolUseEvent;
  detailed: boolean;
  fromEnd?: boolean;
}) {
  const t = useT();
  const id = useId();
  const [open, setOpen] = useState(false);
  if (event.output === undefined) {
    return (
      <p className={`${RESULT_GUTTER} text-xs text-secondary`}>
        {event.resultState === 'waiting'
          ? t('transcript.waitingResult')
          : toolResultLabel(event, t)}
      </p>
    );
  }
  if (isStopNotice(event.resultState, event.outputIsError))
    return <StopNoticeResult output={event.output} detailed={detailed} />;
  const full = resultText(event.output, fromEnd && event.outputIsError);
  const lines = full.split('\n');
  // Folding a single line would hide no more than the toggle costs.
  const hidden = lines.length - RESULT_PREVIEW_LINES;
  const foldable = hidden > 1;
  const cut = foldable && !open;
  const shown = !cut
    ? lines
    : fromEnd
      ? lines.slice(-RESULT_PREVIEW_LINES)
      : lines.slice(0, RESULT_PREVIEW_LINES);
  const tone = callFailed(event)
    ? 'text-rose-700 dark:text-rose-300'
    : 'text-gray-800 dark:text-gray-200';
  const more = fromEnd ? 'transcript.resultEarlierLines' : 'transcript.resultMoreLines';
  const toggle = foldable ? (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={id}
      onClick={() => setOpen(!open)}
      className="ui-focus-ring ml-6 rounded font-mono text-[12px] text-secondary hover:text-foreground"
    >
      {open ? t('transcript.resultFewerLines') : t(more, { count: hidden })}
    </button>
  ) : null;
  return (
    <>
      {fromEnd ? toggle : null}
      <pre
        id={id}
        className={`${RESULT_GUTTER} max-h-96 overflow-auto whitespace-pre-wrap break-words font-mono text-xs leading-relaxed ${tone}`}
      >
        {full ? shown.join('\n') : t('transcript.noOutputText')}
      </pre>
      {fromEnd ? null : toggle}
    </>
  );
}

/**
 * A call's input: the command it ran, the diff it asked for, or its arguments
 * as recorded. A read's file and lines are in its heading, which leaves it none.
 */
function CallInput({ event, reading }: { event: ToolUseEvent; reading: ToolCallReading | null }) {
  const t = useT();
  if (reading?.kind === 'read') return null;
  return (
    <>
      <span className="sr-only">{t('transcript.call')}</span>
      {reading?.kind === 'change' ? (
        <InlineDiff reading={reading} />
      ) : (
        <pre
          className={`${INPUT_GUTTER} max-h-48 overflow-auto whitespace-pre-wrap break-words font-mono text-[12px] leading-relaxed text-secondary`}
        >
          {reading?.kind === 'command' ? reading.command : inputText(event)}
        </pre>
      )}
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
  const reading = readToolCall(event);
  // Claude Code states a failed command's exit code on its result's first line.
  const exitCode =
    reading?.kind === 'command'
      ? recordedExitCode(event.exitCode, event.output?.[0], event.outputIsError)
      : null;
  return (
    <section className="min-w-0 py-2">
      <p className="flex min-w-0 items-center gap-x-2 text-xs">
        <span
          aria-hidden="true"
          className={`h-2 w-2 shrink-0 rounded-full transition-colors ${dotTone(event)}`}
        />
        <span className="shrink-0 font-semibold text-gray-900 dark:text-gray-100">
          {t('transcript.callNumber', { tool: event.tool, number })}
        </span>
        <CallSubject event={event} reading={reading} />
        {event.diffStat ? (
          <span className="shrink-0 font-mono text-[12px] text-muted">{event.diffStat}</span>
        ) : null}
        <span className="ml-auto flex shrink-0 items-center gap-2 pl-2">
          {exitCode !== null ? <ExitCodeBadge code={exitCode} /> : null}
          {duration ? <span className="tabular-nums text-muted">{duration}</span> : null}
          {/* Without output, the result below says how the call ended. */}
          {event.output !== undefined ? <CallOutcomeMark event={event} /> : null}
        </span>
      </p>
      {/* The input and result stay siblings: one log line each under the heading. */}
      <div className="ml-[3px] mt-1 min-w-0 space-y-1 border-l border-gray-200 pl-3 dark:border-gray-700">
        <CallInput event={event} reading={reading} />
        <span className="sr-only">{t('transcript.result')}</span>
        <CallResult event={event} detailed={detailed} fromEnd={reading?.kind === 'command'} />
      </div>
    </section>
  );
}
