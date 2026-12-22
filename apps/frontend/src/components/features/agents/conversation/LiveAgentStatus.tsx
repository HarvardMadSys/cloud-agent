'use client';

import { useMemo, useState } from 'react';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import { CrossfadeLabel, useHeldState } from '@/components/ui/CrossfadeLabel';
import { useNow } from '@/lib/useNow';
import { connectionAgentName } from '@/components/features/settings/modelConnectionDisplay';
import type { AgentJob } from '../types';
import type { RunState } from '../runState';
import { REPORTS_OUTPUT, type LiveNote, type LiveTool } from '../trajectory/agentLiveStatus';
import { LatestOutputLine } from './LatestOutputLine';
import { latestOutputLines } from './latestOutputLines';
import { toolKind, toolSummary } from './toolSummary';

const NOTES: Record<LiveNote, TranslationKey> = {
  'Starting agent': 'liveStatus.starting',
  'Waiting for first response': 'liveStatus.firstResponse',
  'Running tool call': 'liveStatus.runningTool',
  'Waiting for LLM response': 'liveStatus.waiting',
  'Receiving LLM response': 'liveStatus.receiving',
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
  'thinking',
]);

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

function runningCall(tool: LiveTool): { command?: string; summary: string } | undefined {
  if (!tool.call.tool) return undefined;
  const summary = toolSummary(tool.call);
  const split = summary.indexOf(': ');
  return toolKind(tool.call) === 'command' && split >= 0
    ? { command: summary.slice(split + 2), summary }
    : { summary };
}

export function StatusWords({
  said,
  agent,
  tool,
}: {
  said: TranslationKey;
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
    const activity = [job.liveNote, tool?.call.id, startedAt];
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
 */
export function LiveAgentStatus({
  job,
  run,
  inline = false,
  hidden = false,
  byRow = false,
}: {
  job: AgentJob;
  /** Without it, the line says only what the note names. */
  run?: RunState;
  inline?: boolean;
  /** Said elsewhere: at the end of the view above, or by the row of a request being retried. */
  hidden?: boolean;
  /** The running call's row shows it, so this only reads it out, which a row does not. */
  byRow?: boolean;
}) {
  const current = hidden || job.state !== 'running' ? null : liveStatusOf(job, run);
  // What it does is said long enough to read; that it does nothing, at once.
  const doing = current ? [job.id, job.currentAttemptId, ...current.activity].join(':') : '';
  const status = useHeldState(current && { ...current, doing }, doing, !current);
  if (!status) return null;
  const { said, agent, tool, startedAt } = status;

  if (byRow) {
    return (
      <div className="sr-only">
        <StatusWords said={said} agent={agent} tool={tool} />
      </div>
    );
  }
  return (
    <div
      data-glide-row=""
      // In Chat it is a step's row (`steps/StepHeader.tsx`), whose place the running call's takes.
      className={`leading-5 text-gray-600 dark:text-gray-300 ${
        inline ? 'py-[9px] text-[14px]' : 'mb-2 px-2 text-[13px]'
      }`}
    >
      <div className="flex items-start gap-2.5">
        <span
          aria-hidden="true"
          className={`flex h-5 shrink-0 items-center justify-center ${inline ? 'w-4' : ''}`}
        >
          <span className="h-2 w-2 ui-pulse rounded-full bg-blue-500 motion-reduce:animate-none" />
        </span>
        <div className="flex min-w-0 flex-1 items-baseline gap-1.5">
          <StatusWords said={said} agent={agent} tool={tool} />
          <span aria-hidden="true" className="shrink-0">
            ·
          </span>
          <ActivityTimer key={status.doing} startedAt={startedAt} />
        </div>
      </div>
      {REPORTS_OUTPUT.has(job.runtime) ? (
        <LatestOutputLine key={tool?.call.id} tool={tool} />
      ) : null}
    </div>
  );
}
