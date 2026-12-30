'use client';

import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { Tooltip } from '@/components/ui/Tooltip';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ForkIcon } from '@/components/features/agents/messageIcons';
import { ForkActionButton } from '../fork/ForkActionButton';
import type { RecoveryAction, RunRecovery } from './runRecovery';

/**
 * Unavailable is `aria-disabled`, not `disabled`, so the tooltip that says why still shows on
 * hover and focus.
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
  return (
    <Tooltip content={t(action.blocked ?? hint)}>
      <Button
        size="sm"
        busy={action.busy || undefined}
        held={Boolean(action.blocked) || undefined}
        onClick={() => action.run()}
      >
        {t(action.busy ? busyLabel : label)}
      </Button>
    </Tooltip>
  );
}

/** Sends the run's message again. */
export function RetryButton({
  action,
  label = 'outcome.retry',
}: {
  action: RecoveryAction;
  label?: TranslationKey;
}) {
  return (
    <RecoveryButton
      action={action}
      label={label}
      busyLabel="outcome.retrying"
      hint="outcome.retryHint"
    />
  );
}

/** The recovery's buttons, in the card's row of actions. */
export function RunRecoveryActions({ recovery }: { recovery: RunRecovery }) {
  const t = useT();
  const { resume, retry, fork } = recovery;
  return (
    <>
      {resume ? (
        <RecoveryButton
          action={resume}
          label="outcome.resume"
          busyLabel="outcome.resuming"
          hint="outcome.resumeHint"
        />
      ) : null}
      {retry ? <RetryButton action={retry} /> : null}
      {fork ? (
        <ForkActionButton
          label={t('outcome.forkFromRun', { number: fork.runNumber })}
          icon={<ForkIcon />}
          showLabel
          onClick={fork.onFork}
        />
      ) : null}
    </>
  );
}
