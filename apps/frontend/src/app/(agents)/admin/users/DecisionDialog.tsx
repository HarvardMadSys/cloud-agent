'use client';
// Asks once more before one action on one account: whom it is for, what it does, and for one that
// ends the account's access, what that stops, counted now. The account is the one that was on the
// page when the question opened, so the server refuses the action if somebody changed it since.
import { useState } from 'react';
import toast from 'react-hot-toast';
import { useAdminDictionary, useLocale, useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { FormField } from '@/components/ui/FormField';
import { updateAccount, type AccountAction, type AccountEntry } from '@/lib/api/accounts';
import { useAction } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';
import { APIError, getErrorMessage, worded } from '@/lib/utils/errors';
import { Notice } from '../console';
import { ActionComparison } from './ActionComparison';
import { accountNow, answered, AnswerLost } from './answer';
import { standing } from './accountStates';
import { ENDS_ACCESS, ImpactList, useAccountImpact } from './AccountImpact';
import { DONE, EXPLANATIONS, GIVES_REASON, LABELS, TAKES_AWAY } from './decisions';
import { accountLabel, accountName, signInLabel } from './naming';
import { SameNameNotice } from './SameNameNotice';

/** The account an action is for, by its name and how it signs in. */
export function Whom({ account }: { account: AccountEntry }) {
  const t = useT();
  const label = signInLabel(account, t);
  return (
    <p className="[overflow-wrap:anywhere]">
      <span className="font-medium text-foreground">
        {accountName(account) ?? t('adminAccounts.unnamed')}
      </span>{' '}
      <span className={label === account.id ? 'font-mono text-xs' : ''}>{label}</span>
    </p>
  );
}

/** What is known of the account once an answer was lost. Null where it could not be read again. */
export function useLostAnswer() {
  const { locale, t } = useLocale();
  const [now, setNow] = useState<AccountEntry | null>();
  const words = (account: AccountEntry | null) => {
    if (!account) return t('adminAccounts.lost.unread');
    const label = accountName(account) ?? accountLabel(account, t);
    return t('adminAccounts.lost.now', { label, state: standing(account, t, locale) });
  };
  return { now, setNow, words, text: now === undefined ? null : words(now) };
}

const isConflict = (cause: unknown) =>
  cause instanceof APIError && cause.code === 'version_conflict';

export function DecisionDialog({
  account,
  action,
  onClose,
  onDone,
  onChanged,
}: {
  /** As it was when the question opened. Pass the same one for as long as it is open. */
  account: AccountEntry;
  action: AccountAction;
  onClose: () => void;
  onDone: (action: AccountAction) => void;
  /** Somebody else has changed the account: it is to be read again. */
  onChanged: () => void;
}) {
  const t = useT();
  useAdminDictionary();
  const mounted = useMountedRef();
  const [reason, setReason] = useState('');
  const { busy, error, cause, run } = useAction();
  const lost = useLostAnswer();
  const ends = ENDS_ACCESS.has(action);
  const counted = useAccountImpact(account.id, ends);
  // The service would refuse it at the version asked about.
  const changed = lost.now != null && lost.now.waitlist.version !== account.waitlist.version;
  const stale = isConflict(cause) || changed;
  const label = accountName(account) ?? accountLabel(account, t);

  async function apply() {
    try {
      await answered((signal) => updateAccount(account, action, reason.trim(), signal));
    } catch (failure) {
      // One refused after a lost one may have been refused because that one was done.
      if (failure instanceof AnswerLost || (isConflict(failure) && lost.now !== undefined)) {
        const now = await accountNow(account.id);
        if (!mounted.current) return void toast.error(lost.words(now));
        lost.setNow(now);
        return onChanged();
      }
      if (!mounted.current) return void toast.error(`${label}: ${getErrorMessage(failure)}`);
      if (isConflict(failure)) onChanged();
      return worded({ version_conflict: 'adminAccounts.stale' })(failure);
    }
    toast.success(t(DONE[action], { label }));
    // Its page has been left, and nothing it would do next is wanted any more.
    if (mounted.current) onDone(action);
  }

  return (
    <DialogFrame
      // The comparison is a table of five columns.
      size={ends ? '2xl' : 'md'}
      title={t(LABELS[action])}
      closeLabel={t('adminAccounts.many.cancel')}
      closeButton={false}
      onClose={onClose}
      busy={busy !== false}
      initialFocus="button[data-cancel]"
      footer={
        <>
          <Button data-cancel="" held={busy !== false} onClick={onClose}>
            {t('adminAccounts.many.cancel')}
          </Button>
          <Button
            look={TAKES_AWAY.has(action) ? 'danger' : 'primary'}
            busy={busy !== false}
            held={counted.loading}
            disabled={stale}
            onClick={() => void run(apply)}
          >
            {t(LABELS[action])}
          </Button>
        </>
      }
    >
      <div className="space-y-4 text-sm leading-6 text-secondary">
        <div className="space-y-1">
          <Whom account={account} />
          <p>{t(EXPLANATIONS[action])}</p>
        </div>
        {action === 'approve' && <SameNameNotice account={account} linked={busy === false} />}
        {GIVES_REASON.has(action) && (
          <FormField label={t('adminAccounts.reasonLabel')}>
            <textarea
              className="ui-input w-full"
              rows={3}
              maxLength={2000}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              disabled={busy !== false || stale}
            />
          </FormField>
        )}
        {ends && (
          <>
            <ImpactList impact={counted.impact} error={counted.error} action={action} />
            <ActionComparison />
          </>
        )}
        {(error ?? lost.text) && <Notice error>{error ?? lost.text}</Notice>}
      </div>
    </DialogFrame>
  );
}
