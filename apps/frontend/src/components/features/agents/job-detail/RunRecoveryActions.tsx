'use client';

import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ForkIcon } from '../conversation/messageIcons';
import { ForkActionButton } from '../fork/ForkActionButton';
import type { RecoveryAction, RunRecovery } from './runRecovery';

/**
 * Resume or Retry. One that cannot send now stays on screen marked
 * unavailable, and its tooltip says why. Unavailable is `aria-disabled`, not
 * `disabled`, so the tooltip still shows on hover and focus.
 */
function RecoveryButton({
  action,
  label,
  busyLabel,
  hint,
}: {
  action: RecoveryAction;
  label: TranslationKey;
  busyLabel: TranslationKey;
  hint: TranslationKey;
}) {
  const t = useT();
  const inactive = Boolean(action.blocked) || action.busy;
  return (
    <Tooltip content={t(action.blocked ?? hint)}>
      <button
        type="button"
        aria-disabled={inactive || undefined}
        aria-busy={action.busy || undefined}
        onClick={() => {
          if (!inactive) action.run();
        }}
        className="rounded-md bg-white dark:bg-gray-900 px-3 py-1.5 text-[13px] font-medium text-gray-700 dark:text-gray-300 shadow-sm ring-1 ring-inset ring-gray-200 dark:ring-white/10 hover:bg-gray-50 dark:hover:bg-white/5 aria-disabled:cursor-not-allowed aria-disabled:opacity-40 aria-disabled:hover:bg-white dark:aria-disabled:hover:bg-gray-900"
      >
        {t(action.busy ? busyLabel : label)}
      </button>
    </Tooltip>
  );
}

/**
 * The ways on from a run that stopped or failed, on its card: Resume asks the
 * agent to continue, Retry sends the run's message again, and the fork starts
 * a new task from an earlier run, through the page's Fork confirmation.
 */
export function RunRecoveryActions({ recovery }: { recovery: RunRecovery }) {
  const t = useT();
  const { resume, retry, fork } = recovery;
  if (!resume && !retry && !fork) return null;
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2">
      {resume ? (
        <RecoveryButton
          action={resume}
          label="outcome.resume"
          busyLabel="outcome.resuming"
          hint="outcome.resumeHint"
        />
      ) : null}
      {retry ? (
        <RecoveryButton
          action={retry}
          label="outcome.retry"
          busyLabel="outcome.retrying"
          hint="outcome.retryHint"
        />
      ) : null}
      {fork ? (
        <ForkActionButton
          label={t('outcome.forkFromRun', { number: fork.runNumber })}
          icon={<ForkIcon />}
          onClick={fork.onFork}
        />
      ) : null}
    </div>
  );
}
