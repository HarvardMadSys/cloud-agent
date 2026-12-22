'use client';

// The run panel's Overview tab: the turn's state and what to do about it, how
// it ran, its attempts and its workspace.

import { useT } from '@/components/providers';
import { Term } from '@/components/ui/Term';
import type { AgentJobApi, AgentJobApiState } from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/dictionaries/en';
import { say, type Message } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';

import { DetailRow, DetailRows, DetailSection, recordedAt } from './StepDetailParts';
import { elapsedLabel, type RunFacts } from './runFacts';
import { ErrorIcon, ErrorText } from '@/components/ui/ErrorText';

const STATE_LABEL: Record<AgentJobApiState, TranslationKey> = {
  queued: 'turnNavigation.state.queued',
  running: 'turnNavigation.state.running',
  succeeded: 'turnNavigation.state.needsReview',
  failed: 'turnNavigation.state.failed',
  cancelled: 'turnNavigation.state.cancelled',
};

type RestartProps = {
  restarting: boolean;
  restartError: Message | null;
  onRestart: () => void;
};

/**
 * The turn's state and elapsed time, why it failed or stopped, what to do
 * next, and the restart button.
 *
 * The button stays while a restart is on its way, says so and refuses a
 * second one, so focus stays on it then and after a failure. It is marked
 * aria-disabled rather than disabled, which a browser may take focus from.
 */
function RunSummary({
  turnNo,
  facts,
  restarting,
  restartError,
  onRestart,
}: { turnNo: number; facts: RunFacts } & RestartProps) {
  const t = useT();
  const { state, startedAt, finishedAt, failureNote, guidance, restartable } = facts;
  return (
    <section
      aria-label={t('runDetails.summary', { number: turnNo })}
      className={`rounded-xl border p-4 ${
        state === 'failed'
          ? 'border-red-200 bg-red-50/60 dark:border-red-500/25 dark:bg-red-500/5'
          : 'border-gray-200 bg-gray-50 dark:border-white/10 dark:bg-white/5'
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-xs text-gray-500 dark:text-gray-400">
            {t('turnNavigation.turn', { turn: turnNo })}
          </p>
          <h3
            className={`mt-1 text-lg font-semibold ${state === 'failed' ? 'text-red-800 dark:text-red-300' : 'text-gray-900 dark:text-gray-100'}`}
          >
            {state === 'failed' ? <ErrorIcon className="mr-1.5 align-[-0.125em]" /> : null}
            {state ? t(STATE_LABEL[state]) : t('runDetails.notRecorded')}
          </h3>
        </div>
        <div className="text-right">
          <p className="text-xs text-gray-500 dark:text-gray-400">{t('runDetails.elapsed')}</p>
          <p className="mt-1 text-sm font-medium tabular-nums text-gray-800 dark:text-gray-200">
            {elapsedLabel(startedAt, finishedAt, t)}
          </p>
        </div>
      </div>
      {failureNote ? (
        <p className="mt-3 text-sm leading-relaxed text-gray-800 [overflow-wrap:anywhere] dark:text-gray-200">
          {failureNote}
        </p>
      ) : null}
      {guidance ? (
        <p className="mt-2 text-xs leading-relaxed text-gray-600 dark:text-gray-300">{guidance}</p>
      ) : null}
      {restartable ? (
        <div className="mt-4">
          {restartError ? (
            <ErrorText className="text-[12px]">{say(t, restartError)}</ErrorText>
          ) : null}
          <button
            type="button"
            onClick={onRestart}
            aria-disabled={restarting || undefined}
            className="ui-focus-ring inline-flex min-h-9 items-center rounded-lg border border-red-200 bg-white px-3 py-2 text-xs font-medium text-red-700 transition-colors hover:border-red-300 hover:bg-red-50 aria-disabled:opacity-60 dark:border-red-500/30 dark:bg-transparent dark:text-red-300 dark:hover:border-red-500/50 dark:hover:bg-red-500/10"
          >
            {restarting ? t('runDetails.restarting') : t('runDetails.restart')}
          </button>
        </div>
      ) : null}
    </section>
  );
}

/** The Overview tab's content, for the panel that holds it. */
export function RunOverviewTab({
  turnNo,
  job,
  facts,
  restarting,
  restartError,
  onRestart,
  onOpenGitDiff,
}: {
  turnNo: number;
  /** The turn's row, when the page has it. */
  job?: AgentJobApi | null;
  facts: RunFacts;
  onOpenGitDiff: () => void;
} & RestartProps) {
  const t = useT();
  const { turnFallback, startedAt, finishedAt, openUrl } = facts;
  const attemptRows = job?.attempt_telemetry ?? [];
  return (
    <>
      <RunSummary
        turnNo={turnNo}
        facts={facts}
        restarting={restarting}
        restartError={restartError}
        onRestart={onRestart}
      />
      <DetailRows>
        <DetailRow label={t('stepDetails.started')}>{recordedAt(startedAt, t)}</DetailRow>
        <DetailRow label={t('stepDetails.finished')}>{recordedAt(finishedAt, t)}</DetailRow>
        <DetailRow label={t('runDetails.runtime')}>
          {job?.runtime ?? turnFallback?.runtime ?? t('stepDetails.notRecorded')}
        </DetailRow>
        <DetailRow label={t('stepDetails.model')}>
          {job?.model ?? turnFallback?.model ?? t('stepDetails.notRecorded')}
        </DetailRow>
        <DetailRow label={t('runDetails.reasoning')}>
          {job?.reasoning_effort ?? turnFallback?.reasoningEffort ?? t('effort.auto')}
        </DetailRow>
      </DetailRows>

      {attemptRows.length ? (
        <DetailSection title={t('runDetails.attempts')}>
          <ul className="space-y-1">
            {attemptRows.map((attempt) => (
              <li
                key={attempt.attempt_id}
                className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 rounded border border-gray-200 px-2.5 py-1.5 text-[12px] dark:border-white/10"
              >
                <span className="font-medium text-gray-800 dark:text-gray-200">
                  {t('turnNavigation.attempt', { attempt: attempt.attempt_no })}
                </span>
                <span className="text-gray-500 dark:text-gray-400">
                  <Term tip={t('runDetails.continuityTip')}>
                    {attempt.continuity_mode ?? t('runDetails.noContinuity')}
                  </Term>
                </span>
                <span className="text-gray-500 dark:text-gray-400">
                  {attempt.context_status ?? t('runDetails.noContext')}
                </span>
                <span className="ml-auto tabular-nums text-gray-500 dark:text-gray-400">
                  {formatDuration(attempt.duration_ms) ?? t('runDetails.noDuration')}
                </span>
              </li>
            ))}
          </ul>
        </DetailSection>
      ) : null}

      <DetailSection title={t('runDetails.workspace')}>
        <button
          type="button"
          onClick={onOpenGitDiff}
          className="ui-focus-ring inline-flex min-h-9 items-center rounded-lg border border-gray-200 px-3 py-2 text-xs font-medium text-gray-600 transition-colors hover:border-gray-300 hover:text-gray-900 dark:border-white/10 dark:text-gray-300 dark:hover:border-white/20 dark:hover:text-gray-50"
        >
          {t('runDetails.openDiff')}
        </button>
        <p className="text-[12px] text-muted">{t('runDetails.diffNote')}</p>
        {openUrl ? (
          <a
            href={openUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="text-[12px] font-medium ui-link"
          >
            {t('runDetails.openDraftPr')}
          </a>
        ) : null}
      </DetailSection>
    </>
  );
}
