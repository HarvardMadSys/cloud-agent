'use client';

import { memo } from 'react';

import { useT } from '@/components/providers';
import { LiveDot } from '@/components/ui/LiveDot';
import { Button } from '@/components/ui/Button';
import { ACTOR_INK, SUBAGENT_INK, TOOL_INK } from '@/design/colors/trajectory';
import type { Translator } from '@/lib/i18n/translate';
import { durationTip, formatDuration } from '@/lib/metricFormat';
import { ToolCallRowText } from '../conversation/ToolCallReadingView';
import { ActivityTimer } from '../conversation/LiveAgentStatus';
import { InlineCode } from './inlineCode';
import { SetupDuration } from './SetupStepDetails';
import { SteerBadge } from '../SteerBadge';
import { taskStepText } from './taskStepText';
import { rowResultText, rowShowsResult, stepReading } from './toolStepReading';
import type { TrajectoryRow } from './trajectoryRows';
import type { TrajectoryStep } from './trajectorySteps';
import { isProse, stepDetail, stepLabel } from './trajectoryStepText';

const STATUS_TONE: Partial<Record<TrajectoryStep['status'], string>> = {
  failed: 'text-status-error',
  waiting: 'text-status-info',
  not_recorded: 'text-muted',
};

/**
 * The state a row ends with. A run's outcome names the state itself. A skipped call did no harm,
 * so it is grey.
 */
function stateNote(step: TrajectoryStep, t: Translator) {
  if (step.runOutcome) return null;
  if (step.status === 'failed') {
    return <span className="shrink-0 text-[12px] text-status-error">{t('trajectory.failed')}</span>;
  }
  if (step.status === 'skipped') {
    return <span className="shrink-0 text-[12px] text-muted">{t('trajectory.skipped')}</span>;
  }
  // A setup's own line says how far it is.
  if (step.status !== 'waiting' || step.setup) return null;
  return (
    <span className="shrink-0 text-[12px] text-status-info">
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

function StepDuration({ step, inspectorOpen }: { step: TrajectoryStep; inspectorOpen: boolean }) {
  const t = useT();
  const className = durationTone(inspectorOpen);
  if (step.setup) return <SetupDuration setup={step.setup} className={className} />;
  const { durationMs, clock } = step.timing;
  if (durationMs === null) return null;
  const title = t(clock === 'exact' ? 'stepDetails.duration' : 'stepDetails.callToResult');
  return (
    <span data-step-duration title={durationTip(durationMs, title)} className={className}>
      {formatDuration(durationMs)}
    </span>
  );
}

/**
 * A failed step keeps a red left edge and a light red tint, selected or not. Only a failed run's
 * outcome row is red (`OUTCOME_STATUS`).
 */
function rowTone(step: TrajectoryStep, open: boolean): string {
  if (step.status !== 'failed') {
    return `hover:bg-surface-hover ${open ? 'bg-surface-hover' : ''}`;
  }
  return `shadow-[inset_3px_0_0_0_rgb(var(--ui-status-error-mark))] ${
    open ? 'bg-status-error-tint' : 'bg-status-error-tint/60 hover:bg-status-error-tint'
  }`;
}

/**
 * A row's words when no call reading draws them: a task call in words, an assistant step that only
 * made calls as a muted note, or the recorded line.
 */
function RowText({ step, wrap }: { step: TrajectoryStep; wrap: boolean }) {
  const t = useT();
  if (wrap && step.inputText?.trim()) return <InlineCode text={step.inputText} />;
  const task = taskStepText(t, step);
  if (task) {
    return (
      <span className="font-sans text-secondary">
        <InlineCode text={task} />
      </span>
    );
  }
  const detail = stepDetail(t, step);
  if (detail) return isProse(step) ? <InlineCode text={detail} /> : <>{detail}</>;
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
      data-list-row=""
      data-turn-job={step.jobId}
      className={`flex items-center gap-2 border-b border-border px-3 pb-1.5 pt-3 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:py-0 ${row.tone}`}
    >
      <span className="text-[12px] font-medium text-muted">
        {t('turnNavigation.turn', { turn: step.turnNo })}
      </span>
      {row.runDetails ? (
        <Button
          look="text"
          onClick={() => onOpenRun(step.jobId, step.turnNo)}
          // Under a finger it is as high as the header, down to the edge of the first row.
          className="-my-[3px] ml-auto [@media(pointer:coarse)]:-mb-px [@media(pointer:coarse)]:mt-0"
        >
          {t('trajectory.runDetails')}
        </Button>
      ) : null}
    </div>
  );
}

/** What surrounds a row: an open group's guide line, and the fade outside an interval. */
function frameTone(grouped: boolean, range?: 'inside' | 'outside'): string {
  return `${grouped ? 'ml-[15px] border-l border-border' : ''} ${range === 'outside' ? 'opacity-25' : ''}`;
}

/**
 * A call is named by its tool, so its role is for screen readers and the column stays empty: calls
 * read as indented under the message that made them.
 */
function StepRole({ step }: { step: TrajectoryStep }) {
  const t = useT();
  return (
    <span className="w-[68px] shrink-0 truncate" data-role-slot>
      <span
        data-actor={step.actor}
        className={
          step.actor === 'tool' ? 'sr-only' : `font-medium capitalize ${ACTOR_INK[step.actor]}`
        }
      >
        {t(`trajectory.actor.${step.actor}`)}
      </span>
    </span>
  );
}

function StepName({ step }: { step: TrajectoryStep }) {
  const t = useT();
  const labelTone =
    STATUS_TONE[step.status] ?? (step.kind === 'tool' ? TOOL_INK : 'text-foreground');
  return (
    <>
      <SteerBadge steer={step.steer} shrinks />
      {step.delegationParentKey ? (
        <span
          className={`shrink-0 text-[12px] ${SUBAGENT_INK}`}
          title={t('trajectory.delegatedTitle')}
        >
          {t('trajectory.delegated')}
        </span>
      ) : null}
      {step.kind === 'tool' || step.kind === 'event' ? (
        <span
          title={step.toolName ?? stepLabel(t, step)}
          className={`max-w-48 shrink-0 truncate font-mono font-medium [@container(min-width:36rem)]:shrink ${labelTone}`}
        >
          {stepLabel(t, step)}
        </span>
      ) : null}
    </>
  );
}

/**
 * Half of a row that shows a result. Equal halves start every result at one place, whatever the
 * lengths of the tool's name and the duration. A long name shrinks in its half, so that the text
 * beside it keeps 64px. A narrow list has no room to spare for that.
 */
const ROW_HALF =
  'contents [@container(min-width:36rem)]:flex [@container(min-width:36rem)]:min-w-0 [@container(min-width:36rem)]:flex-1 [@container(min-width:36rem)]:items-baseline [@container(min-width:36rem)]:gap-3';

function StepRowView({
  step,
  tone,
  context,
  open,
  inspectorOpen,
  range,
  running,
  wrap = false,
  grouped = false,
  onSelect,
}: Pick<TrajectoryRow, 'step' | 'tone' | 'context'> & {
  open: boolean;
  /** The inspector is open, for any step, and narrows the list. */
  inspectorOpen: boolean;
  /** With an interval selected on the overview, whether the step is in it. */
  range?: 'inside' | 'outside';
  /** The step is the one in progress: from when its time counts. */
  running?: { startedAt?: string };
  /** A run's prompt above its to-dos: up to three lines of it. */
  wrap?: boolean;
  /** One of an open group of repeated calls, under the group's line. */
  grouped?: boolean;
  onSelect: (key: string) => void;
}) {
  const t = useT();
  const reading = stepReading(step);
  const showsResult = rowShowsResult(step, reading);
  const half = showsResult ? ROW_HALF : 'contents';
  return (
    <div
      data-timeline-focus={range}
      data-grouped={grouped || undefined}
      className={frameTone(grouped, range)}
    >
      <button
        type="button"
        data-list-row=""
        data-step-key={step.key}
        data-context-row={context || undefined}
        data-parent-key={step.parentKey}
        data-delegation-parent-key={step.delegationParentKey}
        onClick={() => onSelect(step.key)}
        aria-current={open ? 'true' : undefined}
        className={`relative flex min-h-8 w-full scroll-mb-52 items-baseline gap-3 py-1.5 pl-3 pr-3 text-left text-[12px] transition-colors [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:py-3 ${rowTone(step, open)} ${tone}`}
      >
        {context ? <span className="sr-only">{t('trajectory.contextRow')}</span> : null}
        <StepRole step={step} />
        <span className={half}>
          <StepName step={step} />
          <span
            className={`min-w-0 flex-1 text-secondary [@container(min-width:36rem)]:min-w-16 ${wrap ? 'line-clamp-3 break-words' : 'truncate'} ${step.kind === 'tool' || step.kind === 'event' ? 'font-mono' : ''}`}
          >
            {reading ? <ToolCallRowText reading={reading} /> : null}
            {reading ? null : <RowText step={step} wrap={wrap} />}
          </span>
        </span>
        <span className={half}>
          {showsResult ? (
            <>
              <span aria-hidden="true" className="text-muted">
                →
              </span>
              <span className="min-w-0 flex-1 truncate font-mono text-secondary">
                {rowResultText(step, reading) || t('trajectory.noOutput')}
              </span>
            </>
          ) : null}
          {stateNote(step, t)}
          {running ? (
            // The list's status line reads the time to screen readers: here it would change the
            // button's name every second.
            <span aria-hidden="true" className="flex shrink-0 items-center gap-1.5 text-muted">
              <LiveDot size="sm" />
              <ActivityTimer key={running.startedAt} startedAt={running.startedAt} />
            </span>
          ) : null}
          <StepDuration step={step} inspectorOpen={inspectorOpen} />
        </span>
      </button>
    </div>
  );
}

/**
 * One step's row. Memoised: the list is drawn again for every streamed event, key press and search
 * character, and most of its rows are as they were.
 */
export const TrajectoryStepRow = memo(StepRowView);
