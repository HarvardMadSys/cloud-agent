'use client';

import { useEffect, useMemo, useState } from 'react';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { AgentJob } from '../types';
import type { LiveNote, LiveTool } from '../trajectory/agentLiveStatus';
import { toolKind, toolSummary } from './toolSummary';

/**
 * The notes `agentLiveStatus` infers, in the reader's language. Typed by its
 * `LiveNote`, so a note added or renamed there must be given its words here.
 */
const NOTES: Record<LiveNote, TranslationKey> = {
  'Running tool call': 'liveStatus.runningTool',
  'Waiting for LLM response': 'liveStatus.waiting',
  'Receiving LLM response': 'liveStatus.receiving',
};

/** How many of a running call's latest output lines show under the status. */
const OUTPUT_LINES = 3;

/** A terminal's escape sequences, such as colours, which a browser would show as text. */
const ESCAPES = new RegExp(`${String.fromCharCode(27)}\\[[0-?]*[ -/]*[@-~]`, 'g');

/** The last lines of `output` as a terminal leaves them: a carriage return rewrites its line. */
export function latestOutputLines(output: string, count = OUTPUT_LINES): string[] {
  const lines = output
    .replace(ESCAPES, '')
    .split('\n')
    // A line ends in "\r" before "\n" (CRLF) and before a redraw; the text
    // after the last "\r" that is not the end is what the terminal shows.
    .map((line) => line.replace(/\r+$/, ''))
    .map((line) => line.slice(line.lastIndexOf('\r') + 1));
  while (lines.length > 0 && !lines[lines.length - 1].trim()) lines.pop();
  return lines.slice(-count);
}

function ActivityTimer({ startedAt }: { startedAt?: string }) {
  const t = useT();
  const [observedAt] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const recordedAt = Date.parse(startedAt ?? '');
  const seconds = Math.max(
    0,
    Math.floor((now - (Number.isFinite(recordedAt) ? recordedAt : observedAt)) / 1000),
  );
  const minutes = Math.floor(seconds / 60);
  const elapsed = minutes ? `${minutes}m ${seconds % 60}s` : `${seconds}s`;

  return (
    <span
      role="timer"
      aria-label={t('liveStatus.elapsed')}
      aria-live="off"
      className="shrink-0 whitespace-nowrap tabular-nums"
    >
      {elapsed}
    </span>
  );
}

/** What the status says the call is running: a command as written, or the call's summary. */
function runningCall(tool: LiveTool): { command?: string; summary: string } | undefined {
  // A call the transcript does not draw has no name to give; the note stands in.
  if (!tool.call.tool) return undefined;
  const summary = toolSummary(tool.call);
  const split = summary.indexOf(': ');
  return toolKind(tool.call) === 'command' && split >= 0
    ? { command: summary.slice(split + 2), summary }
    : { summary };
}

/** The status's words: the call that runs, or the note. One polite live region. */
function StatusWords({ note, tool }: { note: LiveNote; tool?: LiveTool }) {
  const t = useT();
  const call = useMemo(() => (tool ? runningCall(tool) : undefined), [tool]);
  const words = call
    ? `${t('liveStatus.running')} ${call.command ?? call.summary}`
    : t(NOTES[note]);
  return (
    <span
      role="status"
      aria-label={t('liveStatus.region')}
      aria-live="polite"
      aria-atomic="true"
      title={words}
      className="min-w-0 truncate"
    >
      {call?.command ? (
        <>
          {t('liveStatus.running')}{' '}
          <code className="rounded bg-gray-100 px-1 py-px font-mono text-[12px] text-gray-800 dark:bg-white/10 dark:text-gray-200">
            {call.command}
          </code>
        </>
      ) : (
        words
      )}
    </span>
  );
}

/**
 * The last lines a running call printed, in a box as tall as those lines
 * whatever they hold, so new output never moves what is below it. Not a live
 * region: it changes too often to be announced.
 */
function LatestOutput({ output }: { output: string }) {
  const t = useT();
  const lines = useMemo(() => latestOutputLines(output), [output]);
  if (lines.length === 0) return null;
  return (
    <div
      role="group"
      aria-label={t('liveStatus.output')}
      className="ml-[18px] mt-1 h-14 overflow-hidden rounded-md bg-gray-50 px-2 py-1 font-mono text-[11px] leading-4 text-gray-600 dark:bg-white/5 dark:text-gray-300"
    >
      {lines.map((line, index) => (
        <div key={index} className="overflow-hidden text-ellipsis whitespace-pre">
          {line || ' '}
        </div>
      ))}
    </div>
  );
}

/**
 * What the running agent is doing now and for how long, in one line. A call
 * that runs is named by its command or what it works on, and timed from when
 * it was recorded as started; a runtime that reports a call's output as it
 * runs has its latest lines shown below. Chat shows it at the end of the
 * transcript, where the agent's next output will appear (`inline`); the other
 * views show it above the composer.
 */
export function LiveAgentStatus({
  job,
  inline = false,
  hidden = false,
}: {
  job: AgentJob;
  inline?: boolean;
  /** Said elsewhere: at the end of Chat's transcript, or by the row of a request being retried. */
  hidden?: boolean;
}) {
  if (hidden || job.state !== 'running' || !job.liveNote) return null;
  const tool = job.liveNote === 'Running tool call' ? job.liveTool : undefined;
  // A call is timed from its own recorded start, the rest from their note's.
  const startedAt = tool?.call.at ?? job.liveNoteStartedAt;
  const activity = [job.id, job.currentAttemptId, job.liveNote, tool?.call.id, startedAt];

  return (
    <div
      className={`text-[13px] leading-5 text-gray-600 dark:text-gray-300 ${
        inline ? 'py-2' : 'mb-2 px-2'
      }`}
    >
      <div className="flex items-start gap-2.5">
        <span
          aria-hidden="true"
          className="mt-1.5 h-2 w-2 shrink-0 animate-pulse rounded-full bg-blue-500 motion-reduce:animate-none"
        />
        <div className="flex min-w-0 flex-1 items-baseline gap-1.5">
          <StatusWords note={job.liveNote} tool={tool} />
          <span aria-hidden="true" className="shrink-0">
            ·
          </span>
          <ActivityTimer key={activity.join(':')} startedAt={startedAt} />
        </div>
      </div>
      {tool?.output ? <LatestOutput output={tool.output} /> : null}
    </div>
  );
}
