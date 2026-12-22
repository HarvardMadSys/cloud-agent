'use client';

// The setup step's Summary: every stage of the sandbox's setup with when it was recorded and how
// long it took, and the environment's own scripts below the stage that ran them.

import { Fragment, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';

import { useClaimedAt } from '../job-detail/claimedAt';
import {
  stageSpans,
  stageTimes,
  type SandboxSetup,
  type SetupScript,
  type SetupState,
} from './sandboxSetup';
import { DetailRow, DetailRows, recordedAt, STATUS_LABEL, TabPanel } from './StepDetailParts';
import type { TrajectoryStep } from './trajectorySteps';

type SetupStep = TrajectoryStep & { setup: SandboxSetup };

const SCRIPT_LABEL: Record<string, TranslationKey> = {
  setup: 'stepDetails.setup.script.setup',
  update: 'stepDetails.setup.script.update',
  start: 'stepDetails.setup.script.start',
};

const SCRIPT_STATE: Record<string, TranslationKey> = {
  succeeded: 'stepDetails.state.completed',
  failed: 'stepDetails.state.failed',
  skipped: 'stepDetails.state.skipped',
  cancelled: 'stepDetails.state.cancelled',
  running: 'stepDetails.setup.scriptRunning',
};

/** Where the setup ended, for one that never became ready. */
const ENDED: Partial<Record<SetupState, TranslationKey>> = {
  running: 'stepDetails.setup.running',
  failed: 'stepDetails.setup.failedHere',
  stopped: 'stepDetails.setup.stoppedHere',
  unfinished: 'stepDetails.setup.unfinishedHere',
};

const FAILED = 'text-rose-600 dark:text-rose-400';
const FIGURE = 'py-1 pl-3 text-right align-top tabular-nums text-gray-700 dark:text-gray-300';

/** The setup row's duration in the step list, as Chat's setup row counts it. */
export function SetupDuration({
  step,
  startedAt,
  className,
}: {
  step: TrajectoryStep;
  /** When the turn's newest run started, as its row says. */
  startedAt?: string | null;
  className: string;
}) {
  const t = useT();
  const claimedAt = useClaimedAt(step.jobId, startedAt, step.setup?.stages[0].at);
  // Not a figure that its own read is about to replace.
  if (!step.setup || claimedAt === null) return null;
  const { whole, workspace } = stageSpans(step.setup, claimedAt);
  const duration = formatDuration(whole ?? workspace);
  if (duration === null) return null;
  return (
    <span
      data-step-duration
      title={t(whole === undefined ? 'trajectory.setup.workspaceTook' : 'trajectory.setup.took')}
      className={className}
    >
      {duration}
    </span>
  );
}

function ScriptRow({ script }: { script: SetupScript }) {
  const t = useT();
  const failed = script.state === 'failed';
  const label = Object.hasOwn(SCRIPT_LABEL, script.phase)
    ? t(SCRIPT_LABEL[script.phase])
    : script.phase;
  const state = Object.hasOwn(SCRIPT_STATE, script.state)
    ? t(SCRIPT_STATE[script.state])
    : script.state;
  return (
    <tr>
      <td className="py-1 pl-4 align-top text-secondary" colSpan={2}>
        {label}
        {state ? <span className={failed ? `ml-1.5 ${FAILED}` : 'ml-1.5'}>{state}</span> : null}
        {script.detail ? (
          <span className="block whitespace-pre-wrap [overflow-wrap:anywhere]">
            {script.detail}
          </span>
        ) : null}
      </td>
      <td className={FIGURE}>{formatDuration(script.durationMs) ?? '—'}</td>
    </tr>
  );
}

function Head({ children, tip }: { children: ReactNode; tip?: string }) {
  return (
    <th
      scope="col"
      title={tip}
      className="py-1 pl-3 text-right font-medium first:pl-0 first:text-left"
    >
      {children}
    </th>
  );
}

/** Every stage in the order it was recorded, and where a setup that never became ready ended. */
function SetupStages({
  setup,
  claimedAt,
}: {
  setup: SandboxSetup;
  claimedAt: number | null | undefined;
}) {
  const t = useT();
  const times = stageTimes(setup, claimedAt);
  const ended = ENDED[setup.state];
  // A stage whose own record says it failed is marked itself.
  const marked = setup.state === 'failed' && setup.stages.some((stage) => stage.failed);
  return (
    <table className="w-full text-[12px]" aria-label={t('stepDetails.setup.stages')}>
      <thead>
        <tr className="text-secondary">
          <Head>{t('stepDetails.setup.stage')}</Head>
          <Head tip={t('stepDetails.setup.offsetTip')}>{t('stepDetails.setup.offset')}</Head>
          <Head tip={t('stepDetails.setup.tookTip')}>{t('stepDetails.setup.took')}</Head>
        </tr>
      </thead>
      <tbody>
        {setup.stages.map((stage, index) => {
          const { offsetMs, tookMs } = times[index];
          return (
            <Fragment key={stage.key}>
              <tr className="border-t border-gray-100 dark:border-white/5">
                <td
                  className={`py-1 align-top ${stage.failed ? FAILED : 'text-gray-800 dark:text-gray-200'}`}
                >
                  {t(stage.label)}
                  {stage.failed ? (
                    <span className="ml-1.5">{t('stepDetails.state.failed')}</span>
                  ) : null}
                  {stage.ran === false ? (
                    <span className="ml-1.5 text-secondary">{t('stepDetails.setup.notRun')}</span>
                  ) : null}
                </td>
                <td className={FIGURE}>
                  {offsetMs === null ? '—' : `+${formatDuration(offsetMs)}`}
                </td>
                <td className={FIGURE}>{formatDuration(tookMs) ?? '—'}</td>
              </tr>
              {stage.scripts.map((script, at) => (
                <ScriptRow key={`${script.phase}:${at}`} script={script} />
              ))}
            </Fragment>
          );
        })}
        {ended && !marked ? (
          <tr className="border-t border-gray-100 dark:border-white/5">
            <td
              colSpan={3}
              className={`py-1 ${setup.state === 'failed' ? FAILED : 'text-secondary'}`}
            >
              {t(ended)}
            </td>
          </tr>
        ) : null}
      </tbody>
    </table>
  );
}

export function SetupStepDetails({
  step,
  idPrefix,
  attemptNo,
  startedAt,
}: {
  step: SetupStep;
  idPrefix: string;
  /** Without one, the attempt is called by its id. */
  attemptNo?: number;
  startedAt?: string | null;
}) {
  const t = useT();
  const { setup } = step;
  const claimedAt = useClaimedAt(step.jobId, startedAt, setup.stages[0].at);
  const { container, workspace } = stageSpans(setup, claimedAt);
  const scripts = setup.stages.some((stage) => stage.scripts.length > 0);
  return (
    <TabPanel idPrefix={idPrefix} tab="summary">
      <DetailRows>
        <DetailRow
          label={t('stepDetails.status')}
          tone={step.status === 'failed' ? 'error' : 'muted'}
        >
          {t(setup.state === 'running' ? 'stepDetails.setup.running' : STATUS_LABEL[step.status])}
        </DetailRow>
        {container !== undefined ? (
          <DetailRow label={t('stepDetails.setup.container')}>
            {formatDuration(container)}
          </DetailRow>
        ) : null}
        {workspace !== undefined ? (
          <DetailRow label={t('stepDetails.setup.workspace')}>
            {formatDuration(workspace)}
          </DetailRow>
        ) : null}
        <DetailRow label={t('stepDetails.recordedAt')}>{recordedAt(step.at, t)}</DetailRow>
        <DetailRow
          label={t(attemptNo === undefined ? 'stepDetails.attemptId' : 'stepDetails.attempt')}
        >
          {attemptNo ?? step.attemptId}
        </DetailRow>
      </DetailRows>
      <SetupStages setup={setup} claimedAt={claimedAt} />
      <p className="text-[12px] text-secondary">
        {t(claimedAt == null ? 'stepDetails.setup.fromFirst' : 'stepDetails.setup.fromClaim')}
        {scripts ? ` ${t('stepDetails.setup.scriptsNote')}` : null}
      </p>
    </TabPanel>
  );
}

export function isSetupStep(step: TrajectoryStep): step is SetupStep {
  return step.setup !== undefined;
}
