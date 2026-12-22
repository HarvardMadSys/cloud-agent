'use client';

// One step of the trajectory list, as one line that selects the step, and the
// header the list draws above the first step of each turn.

import { useT } from '@/components/providers';
import { formatDuration } from '@/lib/metricFormat';
import type { Translator } from '@/lib/i18n/translate';
import { ToolCallRowText } from '../conversation/ToolCallReadingView';
import { ActivityTimer } from '../conversation/LiveAgentStatus';
import { SteerBadge } from './SteerBadge';
import { taskStepText } from './taskStepText';
import { rowResultText, rowShowsResult, stepReading } from './toolStepReading';
import { RunningDot } from './TrajectoryLiveRow';
import type { TrajectoryRow } from './trajectoryRows';
import type { TrajectoryStep } from './trajectorySteps';
import { stepDetail, stepLabel } from './trajectoryStepText';

const ACTOR_TONE: Record<TrajectoryStep['actor'], string> = {
  user: 'bg-sky-50 dark:bg-sky-500/10 text-sky-700 dark:text-sky-400',
  assistant: 'bg-violet-50 dark:bg-violet-500/10 text-violet-700 dark:text-violet-400',
  tool: 'bg-amber-50 dark:bg-amber-500/10 text-amber-700 dark:text-amber-400',
  context: 'bg-emerald-50 dark:bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
  system: 'bg-gray-100 dark:bg-white/5 text-gray-600 dark:text-gray-400',
  runtime: 'bg-gray-100 dark:bg-white/5 text-gray-600 dark:text-gray-400',
  workspace: 'bg-slate-50 dark:bg-slate-500/10 text-slate-600 dark:text-slate-400',
};

const STATUS_TONE: Partial<Record<TrajectoryStep['status'], string>> = {
  failed: 'text-rose-600 dark:text-rose-400',
  waiting: 'text-amber-600 dark:text-amber-400',
  not_recorded: 'text-muted',
};

/**
 * The state a row ends with: failed, skipped, or still waiting. A run's outcome
 * names the state itself, so its row does not say it twice. A skipped call, such
 * as an edit that had nothing to change, did no harm, so it says so in grey.
 */
function stateNote(step: TrajectoryStep, t: Translator) {
  if (step.runOutcome) return null;
  if (step.status === 'failed') {
    return (
      <span className="shrink-0 text-[12px] text-rose-600 dark:text-rose-400">
        {t('trajectory.failed')}
      </span>
    );
  }
  if (step.status === 'skipped') {
    return <span className="shrink-0 text-[12px] text-muted">{t('trajectory.skipped')}</span>;
  }
  if (step.status !== 'waiting') return null;
  return (
    <span className="shrink-0 text-[12px] text-amber-600 dark:text-amber-400">
      {t(step.kind === 'assistant' ? 'trajectory.generating' : 'trajectory.waiting')}
    </span>
  );
}

/** A row's duration, which gives way in a narrow list only while the inspector narrows it. */
function durationTone(inspectorOpen: boolean): string {
  return `shrink-0 tabular-nums text-muted ${
    inspectorOpen ? 'hidden [@container(min-width:36rem)]:inline' : ''
  }`;
}

/**
 * A row's background. A failed step keeps a red left edge and a light red
 * tint, selected or not, so it stands out from a scan of the list. A run's
 * outcome row has its run's status (`OUTCOME_STATUS`), so only a failed run's
 * row is red; a run that recovered from tool errors is not.
 */
function rowTone(step: TrajectoryStep, open: boolean): string {
  if (step.status !== 'failed') {
    return `hover:bg-gray-50 dark:hover:bg-white/5 ${open ? 'bg-gray-50 dark:bg-gray-950' : ''}`;
  }
  return `shadow-[inset_3px_0_0_0_theme(colors.rose.500)] hover:bg-rose-100/70 dark:hover:bg-rose-500/15 ${
    open ? 'bg-rose-100 dark:bg-rose-500/20' : 'bg-rose-50/70 dark:bg-rose-500/[0.07]'
  }`;
}

/**
 * A row's words when no call reading draws them: a task call in words, an
 * assistant step that only made calls as a muted note, or the recorded line.
 */
function RowText({ step, wrap }: { step: TrajectoryStep; wrap: boolean }) {
  const t = useT();
  if (wrap && step.inputText?.trim()) return <>{step.inputText}</>;
  const task = taskStepText(t, step);
  if (task) return <span className="font-sans text-gray-700 dark:text-gray-300">{task}</span>;
  const detail = stepDetail(t, step);
  if (detail) return <>{detail}</>;
  if (step.kind === 'user') return <>{t('trajectory.noText')}</>;
  if (step.kind !== 'assistant') return null;
  const calls = step.toolKeys?.length ?? 0;
  if (calls === 0) {
    return <>{t(step.streaming ? 'trajectory.generatingText' : 'trajectory.noText')}</>;
  }
  return (
    <span className="italic text-muted">
      {t(calls === 1 ? 'trajectory.callsOnly.one' : 'trajectory.callsOnly.other', {
        count: calls,
      })}
    </span>
  );
}

/** The header above the first row of a turn, which opens the turn's Run details. */
export function TurnHeader({
  row,
  onOpenRun,
}: {
  row: TrajectoryRow;
  onOpenRun: (jobId: string, turnNo: number) => void;
}) {
  const t = useT();
  const { step } = row;
  return (
    <div
      data-turn-job={step.jobId}
      className={`flex scroll-mt-[calc(var(--trajectory-header)+0.5rem)] items-center gap-2 bg-gray-50 px-3 py-1 dark:bg-gray-950 ${row.tone}`}
    >
      <span className="text-[12px] font-medium uppercase tracking-wide text-muted">
        {t('turnNavigation.turn', { turn: step.turnNo })}
      </span>
      {row.runDetails ? (
        <button
          type="button"
          onClick={() => onOpenRun(step.jobId, step.turnNo)}
          className="ml-auto rounded px-1.5 py-0.5 text-[12px] text-gray-500 transition-colors hover:bg-white hover:text-gray-900 dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-gray-100"
        >
          {t('trajectory.runDetails')}
        </button>
      ) : null}
    </div>
  );
}

/** Whose step it is, as a badge, with its steer and delegation marks and its label. */
function StepName({ step }: { step: TrajectoryStep }) {
  const t = useT();
  const labelTone = STATUS_TONE[step.status] ?? 'text-gray-800 dark:text-gray-200';
  return (
    <>
      {step.kind === 'assistant' ? (
        <span
          aria-hidden="true"
          className="absolute left-1 top-4 h-1 w-1 rounded-full bg-gray-400 dark:bg-gray-500"
        />
      ) : null}
      <span className="flex w-[76px] shrink-0 justify-end" data-role-slot>
        <span
          className={`inline-flex h-[19px] items-center rounded px-1.5 text-[10px] font-semibold uppercase tracking-wide ${step.actor === 'assistant' ? 'w-full justify-center' : ''} ${ACTOR_TONE[step.actor]}`}
        >
          {t(`trajectory.actor.${step.actor}`)}
        </span>
      </span>
      <SteerBadge steer={step.steer} shrinks />
      {step.delegationParentKey ? (
        <span
          className="shrink-0 text-[12px] text-violet-700 dark:text-violet-300"
          title={t('trajectory.delegatedTitle')}
        >
          {t('trajectory.delegated')}
        </span>
      ) : null}
      {step.kind === 'tool' || step.kind === 'event' ? (
        <span
          title={step.toolName ?? stepLabel(t, step)}
          className={`max-w-48 shrink-0 truncate font-medium ${labelTone}`}
        >
          {stepLabel(t, step)}
        </span>
      ) : null}
    </>
  );
}

export function TrajectoryStepRow({
  row,
  open,
  inspectorOpen,
  range,
  running,
  wrap = false,
  onSelect,
}: {
  row: TrajectoryRow;
  /** The step is the one in the inspector. */
  open: boolean;
  /** The inspector is open, for any step, and narrows the list. */
  inspectorOpen: boolean;
  /** With an interval selected on the overview, whether the step is in it. */
  range?: 'inside' | 'outside';
  /** The step is the one in progress: from when its time counts. */
  running?: { startedAt?: string };
  /** A run's prompt above its to-dos: up to three lines of it, not one. */
  wrap?: boolean;
  onSelect: (key: string) => void;
}) {
  const t = useT();
  const { step } = row;
  const reading = stepReading(step);
  return (
    <div
      data-timeline-focus={range}
      className={`border-b border-gray-100 last:border-b-0 dark:border-white/5 ${
        range === 'outside' ? 'opacity-25' : ''
      }`}
    >
      <button
        type="button"
        data-step-key={step.key}
        data-context-row={row.context || undefined}
        data-parent-key={step.parentKey}
        data-delegation-parent-key={step.delegationParentKey}
        onClick={() => onSelect(step.key)}
        aria-current={open ? 'true' : undefined}
        className={`relative flex w-full scroll-mb-52 scroll-mt-[calc(var(--trajectory-header)+0.5rem)] items-baseline gap-2 py-1.5 pl-5 pr-3 text-left text-[12px] transition-colors ${rowTone(step, open)} ${row.tone}`}
      >
        {row.context ? <span className="sr-only">{t('trajectory.contextRow')}</span> : null}
        <StepName step={step} />
        <span
          className={`min-w-0 flex-1 ${wrap ? 'line-clamp-3 break-words' : 'truncate'} ${step.kind === 'tool' || step.kind === 'event' ? 'font-mono text-gray-500 dark:text-gray-400' : 'text-gray-700 dark:text-gray-300'}`}
        >
          {reading ? <ToolCallRowText reading={reading} /> : null}
          {reading ? null : <RowText step={step} wrap={wrap} />}
        </span>
        {rowShowsResult(step, reading) ? (
          <>
            <span aria-hidden="true" className="text-muted">
              →
            </span>
            <span className="min-w-0 flex-1 truncate font-mono text-gray-500 dark:text-gray-400">
              {rowResultText(step, reading) || t('trajectory.noOutput')}
            </span>
          </>
        ) : null}
        {stateNote(step, t)}
        {running ? (
          // The list's status line reads the time to screen readers: here it
          // would change the button's name every second.
          <span aria-hidden="true" className="flex shrink-0 items-center gap-1.5 text-muted">
            <RunningDot />
            <ActivityTimer key={running.startedAt} startedAt={running.startedAt} />
          </span>
        ) : null}
        {step.timing.durationMs !== null ? (
          <span data-step-duration className={durationTone(inspectorOpen)}>
            {formatDuration(step.timing.durationMs)}
          </span>
        ) : null}
      </button>
    </div>
  );
}
