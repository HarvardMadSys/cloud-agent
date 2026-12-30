'use client';

import { useMemo } from 'react';

import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import type { AgentJobApi } from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { RecordedTurnOutputs } from '../conversation/recordedTurnOutputs';
import type { RecordedFileSelection } from '../types';
import { TurnDeliverables } from '../conversation/TurnDeliverables';
import { InlineCode } from './inlineCode';
import { OutcomeMessage } from './OutcomeMessage';
import { lastMessage, type PlanTodos } from './planSections';
import { OUTCOME_LABEL, runOutcomeOf, type RunOutcome } from './runOutcome';
import { todoName } from './TrajectorySection';
import type { TrajectoryStep } from './trajectorySteps';

const STATUS: Record<string, { mark: string; tone: string; words: TranslationKey }> = {
  completed: {
    mark: '✓',
    tone: 'text-status-success',
    words: 'trajectory.task.status.completed',
  },
  in_progress: {
    mark: '•',
    tone: 'text-status-info',
    words: 'trajectory.task.status.inProgress',
  },
  pending: { mark: '○', tone: 'text-muted', words: 'trajectory.task.status.pending' },
};

/** The run's to-dos as its calls left them: a mark for the reader, words for a screen reader. */
export function PlanChecklist({
  todos: { tasks, whole },
  tone,
}: {
  todos: PlanTodos;
  /** Classes that fade a run another task ran; else empty. */
  tone: string;
}) {
  const t = useT();
  const done = tasks.filter((task) => task.status === 'completed').length;
  return (
    <div
      data-list-row=""
      data-run-checklist=""
      className={`border-b border-border/60 px-3 py-2 text-[12px] ${tone}`}
    >
      <p className="font-medium text-foreground">
        {t('composer.todos')}
        {whole ? (
          <span className="font-normal tabular-nums text-muted">
            {' '}
            {t('trajectory.plan.done', { done, total: tasks.length })}
          </span>
        ) : null}
      </p>
      <ul className="mt-1 space-y-0.5">
        {tasks.map((task, index) => {
          const recorded = task.status ?? '';
          const status = Object.hasOwn(STATUS, recorded) ? STATUS[recorded] : null;
          const subject = task.subject === `Task #${task.id}` ? undefined : task.subject;
          return (
            <li key={task.id ?? index} className="flex items-baseline gap-2">
              <span
                aria-hidden="true"
                className={`w-3 shrink-0 text-center ${status?.tone ?? 'text-muted'}`}
              >
                {status?.mark ?? '–'}
              </span>
              <span className="min-w-0 break-words text-secondary">
                <InlineCode text={todoName(t, { id: task.id, subject })} />
                <span className="sr-only">
                  {': '}
                  {status ? t(status.words) : recorded || t('runDetails.notRecorded')}
                </span>
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

const OUTCOME_TONE: Record<RunOutcome, string> = {
  completed: 'text-status-success',
  failed: 'text-status-error',
  stopped: 'text-muted',
  cancelled: 'text-muted',
};

/** How a run ended, below its last step. Nothing while it goes on, or when no row says. */
export function RunOutcomeCard({
  job,
  tone,
  steps,
  outputs,
  onSelectStep,
  onOpenFile,
  onFold,
}: {
  job: AgentJobApi | undefined;
  /** Classes that fade a run another task ran; else empty. */
  tone: string;
  steps: readonly TrajectoryStep[];
  outputs?: RecordedTurnOutputs | null;
  onSelectStep: (key: string) => void;
  onOpenFile?: (selection: RecordedFileSelection) => void;
  /** Told that the reader opens or folds the message. */
  onFold?: () => void;
}) {
  const t = useT();
  const outcome = job ? runOutcomeOf(job) : null;
  const message = useMemo(
    () => (job && outcome ? lastMessage(steps, job.id) : null),
    [steps, job, outcome],
  );
  if (!job || !outcome) return null;
  return (
    <section
      aria-label={t('trajectory.outcomeCard.region')}
      data-list-row=""
      data-run-outcome={job.id}
      className={`border-b border-border/60 px-3 py-2.5 text-[12px] last:border-b-0 ${tone}`}
    >
      <p className={`font-medium ${OUTCOME_TONE[outcome]}`}>
        {t(`trajectory.label.${OUTCOME_LABEL[outcome]}`)}
      </p>
      {message ? (
        <>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <span className="text-secondary">
              {t(
                message.final && outcome === 'completed'
                  ? 'trajectory.outcomeCard.finalMessage'
                  : 'trajectory.outcomeCard.lastMessage',
              )}
            </span>
            <Button
              look="text"
              onClick={() => onSelectStep(message.step.key)}
              className="-my-[3px] shrink-0 [@media(pointer:coarse)]:-my-[11px]"
            >
              {t('trajectory.outcomeCard.openStep')}
            </Button>
          </div>
          <OutcomeMessage key={message.step.key} text={message.text} onFold={onFold} />
        </>
      ) : null}
      {onOpenFile ? <TurnDeliverables job={job} outputs={outputs} onOpenFile={onOpenFile} /> : null}
    </section>
  );
}
