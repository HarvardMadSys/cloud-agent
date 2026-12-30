'use client';

import { useMemo, useState } from 'react';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import { CrossfadeLabel, useHeldState } from '@/components/ui/CrossfadeLabel';
import { useNow } from '@/lib/useNow';
import { connectionAgentName } from '@/components/features/agents/models/modelConnectionDisplay';
import type { AgentJob, LiveNote, LiveTool } from '../types';
import { runClock, wholeDuration } from '@/lib/metricFormat';
import type { RunState } from '../runState';
import { LatestOutputLine } from './LatestOutputLine';
import { latestOutputLines } from './latestOutputLines';
import { LiveMark } from './LiveMark';
import { GROUND_END } from './steps/StepHeader';
import { toolKind, toolSummary } from './toolSummary';

/** The runtimes that tell a command's output before it ends. */
const REPORTS_OUTPUT: ReadonlySet<string> = new Set(['codex', 'opencode', 'kilo']);

const NOTES: Record<LiveNote, TranslationKey> = {
  'Starting agent': 'liveStatus.starting',
  'Waiting for first response': 'liveStatus.firstResponse',
  'Running tool call': 'liveStatus.runningTool',
  'Waiting for LLM response': 'liveStatus.waiting',
  'Retrying the request': 'liveStatus.retrying',
  'Receiving LLM response': 'liveStatus.receiving',
  'Summarizing the conversation': 'liveStatus.summarizing',
};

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
  'answerWait',
  'thinking',
  'retrying',
]);

export function ActivityTimer({ startedAt }: { startedAt?: string }) {
  const t = useT();
  const [observedAt] = useState(() => Date.now());
  const now = useNow(true);

  const recordedAt = Date.parse(startedAt ?? '');
  return (
    <span
      role="timer"
      aria-label={t('liveStatus.elapsed')}
      aria-live="off"
      className="shrink-0 whitespace-nowrap tabular-nums"
    >
      {/* Whole: its step says no length before it ends. */}
      {runClock(now - (Number.isFinite(recordedAt) ? recordedAt : observedAt), wholeDuration)}
    </span>
  );
}

function runningCall(tool: LiveTool): { command?: string; summary: string } | undefined {
  if (!tool.call.tool) return undefined;
  const summary = toolSummary(tool.call);
  const split = summary.indexOf(': ');
  return toolKind(tool.call) === 'command' && split >= 0
    ? { command: summary.slice(split + 2), summary }
    : { summary };
}

/** The live region. Without `said` it is there, and says nothing. */
export function StatusWords({
  said,
  agent = '',
  tool,
}: {
  said?: TranslationKey;
  agent?: string;
  tool?: LiveTool;
}) {
  const t = useT();
  const call = useMemo(() => (tool ? runningCall(tool) : undefined), [tool]);
  const words = call
    ? `${t('liveStatus.running')} ${call.command ?? call.summary}`
    : said
      ? t(said, { agent })
      : '';
  return (
    <span
      role="status"
      aria-label={t('liveStatus.region')}
      aria-live="polite"
      aria-atomic="true"
      title={words || undefined}
      className="min-w-0 truncate"
    >
      <CrossfadeLabel id={words} className="max-w-full align-bottom">
        {call?.command ? (
          <>
            {t('liveStatus.running')}{' '}
            <code className="rounded bg-surface-hover px-1 py-px font-mono text-[12px] leading-4 text-foreground">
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
 * The last lines a running call has printed, for the Trajectory. In a box as tall as the lines it
 * may hold, so new output never moves what is below it. Not a live region: it changes too often to
 * be announced.
 */
export function LatestOutput({ output }: { output: string }) {
  const t = useT();
  const lines = useMemo(() => latestOutputLines(output), [output]);
  if (lines.length === 0) return null;
  return (
    <div
      role="group"
      aria-label={t('liveStatus.output')}
      className="ml-[18px] mt-1 h-14 overflow-hidden rounded-md bg-surface-hover/60 px-2 py-1 font-mono text-[12px] leading-4 text-secondary"
    >
      {lines.map((line, index) => (
        <div key={index} className="overflow-hidden text-ellipsis whitespace-pre">
          {line || ' '}
        </div>
      ))}
    </div>
  );
}

export interface LiveStatus {
  said: TranslationKey;
  agent: string;
  tool?: LiveTool;
  startedAt?: string;
  /** Identifies the activity: another one starts the timer again. */
  activity: unknown[];
}

/** The live status of a running job, or null when it says nothing. */
export function liveStatusOf(job: AgentJob, run: RunState | undefined): LiveStatus | null {
  const agent = connectionAgentName(job.runtime);
  if (job.liveNote && (run === undefined || NOTED.has(run))) {
    const tool = job.liveNote === 'Running tool call' ? job.liveTool : undefined;
    const startedAt = tool?.call.at ?? job.liveNoteStartedAt;
    const activity = [job.liveNote, tool?.call.spanId, startedAt];
    return { said: NOTES[job.liveNote], agent, tool, startedAt, activity };
  }
  const said = run === undefined ? undefined : STATE_WORDS[run];
  if (!said) return null;
  // Finishing and stopping are timed from when the page saw them.
  const startedAt = run === 'settingUp' ? (job.startedAt ?? undefined) : undefined;
  return { said, agent, startedAt, activity: [run, startedAt] };
}

/**
 * What the running agent is doing now and for how long, in one line. The line below it is a running
 * command's latest output, and is there for the whole run of an agent that reports any.
 *
 * Its words are the view's one live region. In a transcript (`inline`) the region stays for the
 * whole run, since one that comes with its first words may not be read out. The line below is left
 * out there: a call's own row shows its output, and the next call's row, as tall as this line,
 * takes its place without moving anything.
 */
export function LiveAgentStatus({
  job,
  run,
  inline = false,
  hidden = false,
  elsewhere = false,
  grounded = false,
}: {
  job: AgentJob;
  /** Without it, the line says only what the note names. */
  run?: RunState;
  inline?: boolean;
  /** Said elsewhere: at the end of the view above, or by the row of a request being retried. */
  hidden?: boolean;
  /** Shown elsewhere, by a row or a line that is no live region: this only reads it out. */
  elsewhere?: boolean;
  /** Under a group of steps, whose ground it ends: there the next step's row takes its place. */
  grounded?: boolean;
}) {
  const running = job.state === 'running';
  const current = hidden || !running ? null : liveStatusOf(job, run);
  // What it does is said long enough to read; that it does nothing, at once.
  const doing = current ? [job.id, job.currentAttemptId, ...current.activity].join(':') : '';
  const status = useHeldState(current && { ...current, doing }, doing, !current);
  if (!status && !(inline && running)) return null;
  return (
    <StatusLine
      {...{ status, inline, grounded }}
      shown={status !== null && !elsewhere}
      reportsOutput={!inline && REPORTS_OUTPUT.has(job.runtime)}
    />
  );
}

function StatusLine({
  status,
  shown,
  inline,
  grounded,
  reportsOutput,
}: {
  status: (LiveStatus & { doing: string }) | null;
  /** Else its words are only read out. */
  shown: boolean;
  inline: boolean;
  grounded: boolean;
  reportsOutput: boolean;
}) {
  const { said, agent, tool, startedAt, doing }: Partial<NonNullable<typeof status>> = status ?? {};
  // In Chat it is a step's row (`steps/StepHeader.tsx`), whose place the running call's takes.
  const room = inline ? 'text-[14px] phone:text-[15px]' : 'mb-2 px-2 text-[13px]';
  return (
    <div
      data-glide-row={shown ? '' : undefined}
      data-ground-end={shown && grounded ? '' : undefined}
      className={
        shown ? `leading-5 text-secondary ${room} ${grounded ? GROUND_END : ''}` : 'sr-only'
      }
    >
      <div
        className={`flex items-start gap-2.5 ${inline && shown ? 'py-1.5 [@media(pointer:coarse)]:py-3' : ''}`}
      >
        {shown ? (
          <span
            aria-hidden="true"
            // As wide for either mark, so the words stay where they are.
            className={`flex h-5 shrink-0 items-center justify-center ${inline ? 'w-4' : 'w-2'}`}
          >
            <LiveMark said={said} />
          </span>
        ) : null}
        <div className="flex min-w-0 flex-1 items-baseline gap-1.5">
          <StatusWords said={said} agent={agent} tool={tool} />
          {shown ? (
            <>
              <span aria-hidden="true" className="shrink-0">
                ·
              </span>
              <ActivityTimer key={doing} startedAt={startedAt} />
            </>
          ) : null}
        </div>
      </div>
      {shown && reportsOutput ? <LatestOutputLine key={tool?.call.spanId} tool={tool} /> : null}
    </div>
  );
}
