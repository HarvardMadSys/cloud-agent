'use client';

// The setup step's Summary: every stage of the sandbox's setup with when it was recorded and how
// long it took, and the environment's own scripts below the stage that ran them.

import { Fragment, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { Fact, Facts } from '@/components/ui/Facts';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';

import { scriptFailureMessage } from '../adapt/jobState';
import { useClaimedAt } from '../job-detail/claimedAt';
import {
  stageSpans,
  stageTimes,
  type SandboxSetup,
  type SetupScript,
  type SetupState,
} from './sandboxSetup';
import { recordedAt, STATUS_LABEL, TabPanel } from './StepDetailParts';
import type { TrajectoryStep } from './trajectorySteps';

type SetupStep = TrajectoryStep & { setup: SandboxSetup };

const SCRIPT_LABEL: Record<string, TranslationKey> = {
  setup: 'stepDetails.setup.script.setup',
  update: 'stepDetails.setup.script.update',
  start: 'stepDetails.setup.script.start',
};

// The host records the scripts once they have all ended well: only the attempt's error names one
// that failed.
const SCRIPT_STATE: Record<string, TranslationKey> = {
  succeeded: 'stepDetails.state.completed',
  skipped: 'stepDetails.state.skipped',
};

/** Where the setup ended, for one that never became ready. */
const ENDED: Partial<Record<SetupState, TranslationKey>> = {
  running: 'stepDetails.setup.running',
  failed: 'stepDetails.setup.failedHere',
  stopped: 'stepDetails.setup.stoppedHere',
  unfinished: 'stepDetails.setup.unfinishedHere',
  unknown: 'stepDetails.setup.unknownHere',
};

/** What the Status row says where the step's own status does not. */
const STATE_LABEL: Partial<Record<SetupState, TranslationKey>> = {
  running: 'stepDetails.setup.running',
  unfinished: 'stepDetails.setup.unfinished',
};

const FAILED = 'text-status-error';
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
        {state ? <span className="ml-1.5">{state}</span> : null}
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

/** Why the setup ended there, as far as the records say. `failureNote` is the run's own reason. */
function endReason(t: Translator, setup: SandboxSetup, failureNote?: string): string | undefined {
  if (setup.state === 'failed') {
    return setup.reason === undefined
      ? failureNote
      : (scriptFailureMessage(setup.reason) ?? setup.reason);
  }
  const lease = setup.state === 'unfinished' && setup.leaseExpired;
  return lease ? t('stepDetails.setup.leaseExpired') : undefined;
}

/** Every stage in the order it was recorded, and where a setup that never became ready ended. */
function SetupStages({
  setup,
  claimedAt,
  failureNote,
}: {
  setup: SandboxSetup;
  claimedAt: number | null | undefined;
  failureNote?: string;
}) {
  const t = useT();
  const times = stageTimes(setup, claimedAt);
  const scripts = setup.stages.some((stage) => stage.scripts.length > 0);
  const ended = ENDED[setup.state];
  const reason = endReason(t, setup, failureNote);
  return (
    <table className="w-full text-[12px]" aria-label={t('stepDetails.setup.stages')}>
      <thead>
        <tr className="text-secondary">
          <Head>
            {t('stepDetails.setup.stage')}{' '}
            <About name={t('stepDetails.setup.stages')}>
              <p>
                {t(
                  claimedAt == null ? 'stepDetails.setup.fromFirst' : 'stepDetails.setup.fromClaim',
                )}
              </p>
              {scripts ? <p>{t('stepDetails.setup.scriptsNote')}</p> : null}
            </About>
          </Head>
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
                <td className="py-1 align-top text-gray-800 dark:text-gray-200">
                  {t(stage.label)}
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
        {ended ? (
          <tr className="border-t border-gray-100 dark:border-white/5">
            <td
              colSpan={3}
              className={`py-1 ${setup.state === 'failed' ? FAILED : 'text-secondary'}`}
            >
              {t(ended)}
              {reason ? (
                <span className="block whitespace-pre-wrap [overflow-wrap:anywhere]">{reason}</span>
              ) : null}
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
  failureNote,
}: {
  step: SetupStep;
  idPrefix: string;
  /** Without one, the attempt is called by its id. */
  attemptNo?: number;
  startedAt?: string | null;
  /** Why the turn's run failed, for an attempt that recorded no reason of its own. */
  failureNote?: string;
}) {
  const t = useT();
  const { setup } = step;
  const claimedAt = useClaimedAt(step.jobId, startedAt, setup.stages[0].at);
  const { container, workspace } = stageSpans(setup, claimedAt);
  return (
    <TabPanel idPrefix={idPrefix} tab="summary">
      <Facts look="small">
        <Fact label={t('stepDetails.status')} tone={step.status === 'failed' ? 'error' : 'muted'}>
          {t(STATE_LABEL[setup.state] ?? STATUS_LABEL[step.status])}
        </Fact>
        {container !== undefined ? (
          <Fact label={t('stepDetails.setup.container')}>{formatDuration(container)}</Fact>
        ) : null}
        {workspace !== undefined ? (
          <Fact label={t('stepDetails.setup.workspace')}>{formatDuration(workspace)}</Fact>
        ) : null}
        <Fact label={t('stepDetails.recordedAt')}>{recordedAt(step.at, t)}</Fact>
        <Fact label={t(attemptNo === undefined ? 'stepDetails.attemptId' : 'stepDetails.attempt')}>
          {attemptNo ?? step.attemptId}
        </Fact>
      </Facts>
      <SetupStages {...{ setup, claimedAt, failureNote }} />
    </TabPanel>
  );
}

export function isSetupStep(step: TrajectoryStep): step is SetupStep {
  return step.setup !== undefined;
}
