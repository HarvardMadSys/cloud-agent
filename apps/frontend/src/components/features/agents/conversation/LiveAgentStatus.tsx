'use client';

import { useMemo, useState } from 'react';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import { CrossfadeLabel, useHeldState } from '@/components/ui/CrossfadeLabel';
import { useNow } from '@/lib/useNow';
import { connectionAgentName } from '@/components/features/settings/modelConnectionDisplay';
import type { AgentJob } from '../types';
import type { RunState } from '../runState';
import type { LiveNote, LiveTool } from '../trajectory/agentLiveStatus';
import { toolKind, toolSummary } from './toolSummary';

/**
 * The notes `agentLiveStatus` infers, in the reader's language. Typed by its
 * `LiveNote`, so a note added or renamed there must be given its words here.
 */
const NOTES: Record<LiveNote, TranslationKey> = {
  'Starting agent': 'liveStatus.starting',
  'Waiting for first response': 'liveStatus.firstResponse',
  'Running tool call': 'liveStatus.runningTool',
  'Waiting for LLM response': 'liveStatus.waiting',
  'Receiving LLM response': 'liveStatus.receiving',
};

/**
 * The words for a state of the run that the live attempt's note does not name:
 * its sandbox being set up, the agent at work between notes, and the run
 * finishing or stopping (`runState`).
 */
const STATE_WORDS: Partial<Record<RunState, TranslationKey>> = {
  settingUp: 'runStatus.settingUp',
  thinking: 'liveStatus.waiting',
  finishing: 'liveStatus.finishing',
  stopping: 'jobPage.stopping',
};

/** The states whose words, and start, are the live attempt's note's. */
const NOTED: ReadonlySet<RunState> = new Set([
  'starting',
  'awaitingFirst',
  'runningTool',
  'thinking',
]);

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

export function ActivityTimer({ startedAt }: { startedAt?: string }) {
  const t = useT();
  const [observedAt] = useState(() => Date.now());
  const now = useNow(true);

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

/**
 * The status's words: the call that runs, the note, or the run's state. One
 * polite live region.
 */
export function StatusWords({
  said,
  agent,
  tool,
}: {
  said: TranslationKey;
  /** The agent's name, for words that name it. */
  agent: string;
  tool?: LiveTool;
}) {
  const t = useT();
  const call = useMemo(() => (tool ? runningCall(tool) : undefined), [tool]);
  const words = call
    ? `${t('liveStatus.running')} ${call.command ?? call.summary}`
    : t(said, { agent });
  return (
    <span
      role="status"
      aria-label={t('liveStatus.region')}
      aria-live="polite"
      aria-atomic="true"
      title={words}
      className="min-w-0 truncate"
    >
      <CrossfadeLabel id={words} className="max-w-full align-bottom">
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
      </CrossfadeLabel>
    </span>
  );
}

/**
 * The last lines a running call printed, in a box as tall as those lines
 * whatever they hold, so new output never moves what is below it. Not a live
 * region: it changes too often to be announced.
 */
export function LatestOutput({ output }: { output: string }) {
  const t = useT();
  const lines = useMemo(() => latestOutputLines(output), [output]);
  if (lines.length === 0) return null;
  return (
    <div
      role="group"
      aria-label={t('liveStatus.output')}
      className="ml-[18px] mt-1 h-14 overflow-hidden rounded-md bg-gray-50 px-2 py-1 font-mono text-[12px] leading-4 text-gray-600 dark:bg-white/5 dark:text-gray-300"
    >
      {lines.map((line, index) => (
        <div key={index} className="overflow-hidden text-ellipsis whitespace-pre">
          {line || ' '}
        </div>
      ))}
    </div>
  );
}

/** What the line says, and from when its timer counts. */
export interface LiveStatus {
  said: TranslationKey;
  /** The agent's name, for words that name it. */
  agent: string;
  tool?: LiveTool;
  startedAt?: string;
  /** Identifies the activity: another one starts the timer again. */
  activity: unknown[];
}

/** The live status of a running job, or null when it says nothing. */
export function liveStatusOf(job: AgentJob, run: RunState | undefined): LiveStatus | null {
  const agent = connectionAgentName(job.runtime);
  // The note names what the agent does while it works; the run's state names the rest.
  if (job.liveNote && (run === undefined || NOTED.has(run))) {
    const tool = job.liveNote === 'Running tool call' ? job.liveTool : undefined;
    // A call is timed from its own recorded start, the rest from their note's.
    const startedAt = tool?.call.at ?? job.liveNoteStartedAt;
    const activity = [job.liveNote, tool?.call.id, startedAt];
    return { said: NOTES[job.liveNote], agent, tool, startedAt, activity };
  }
  const said = run === undefined ? undefined : STATE_WORDS[run];
  if (!said) return null;
  // Setup counts from the run's start; finishing and stopping from when the page saw them.
  const startedAt = run === 'settingUp' ? (job.startedAt ?? undefined) : undefined;
  return { said, agent, startedAt, activity: [run, startedAt] };
}

/**
 * What the running agent is doing now and for how long, in one line. A call
 * that runs is named by its command or what it works on, and timed from when
 * it was recorded as started; a runtime that reports a call's output as it
 * runs has its latest lines shown below. Given the run's state (`run`), it
 * also says while the sandbox is set up, the agent is between notes, and the
 * run finishes or stops. Chat shows it at the end of the transcript, where the
 * agent's next output will appear (`inline`), the Trajectory at the end of its
 * step list (`TrajectoryLiveRow`), and Context above the composer.
 */
export function LiveAgentStatus({
  job,
  run,
  inline = false,
  hidden = false,
}: {
  job: AgentJob;
  /** The run's state (`runState`). Without it, the line says only what the note names. */
  run?: RunState;
  inline?: boolean;
  /** Said elsewhere: at the end of the view above, or by the row of a request being retried. */
  hidden?: boolean;
}) {
  const current = hidden || job.state !== 'running' ? null : liveStatusOf(job, run);
  // What it does is said long enough to read; that it does nothing, at once.
  const doing = current ? [job.id, job.currentAttemptId, ...current.activity].join(':') : '';
  const status = useHeldState(current && { ...current, doing }, doing, !current);
  if (!status) return null;
  const { said, agent, tool, startedAt } = status;

  return (
    <div
      data-glide-row=""
      className={`text-[13px] leading-5 text-gray-600 dark:text-gray-300 ${
        inline ? 'py-2' : 'mb-2 px-2'
      }`}
    >
      <div className="flex items-start gap-2.5">
        <span
          aria-hidden="true"
          className="mt-1.5 h-2 w-2 shrink-0 ui-pulse rounded-full bg-blue-500 motion-reduce:animate-none"
        />
        <div className="flex min-w-0 flex-1 items-baseline gap-1.5">
          <StatusWords said={said} agent={agent} tool={tool} />
          <span aria-hidden="true" className="shrink-0">
            ·
          </span>
          <ActivityTimer key={status.doing} startedAt={startedAt} />
        </div>
      </div>
      {tool?.output ? <LatestOutput output={tool.output} /> : null}
    </div>
  );
}
