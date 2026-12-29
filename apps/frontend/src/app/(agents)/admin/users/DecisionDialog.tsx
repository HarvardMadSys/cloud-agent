'use client';
// Asks once more before one action on one account: whom it is for, what it does, and for one that
// ends the account's access, what that stops, counted now. The account is the one that was on the
// page when the question opened, so the server refuses the action if somebody changed it since.
import { useState } from 'react';
import toast from 'react-hot-toast';
import { useAdminDictionary, useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { FormField } from '@/components/ui/FormField';
import { updateAccount, type AccountAction, type AccountEntry } from '@/lib/api/accounts';
import { useAction } from '@/lib/useAction';
import { APIError, worded } from '@/lib/utils/errors';
import { Notice } from '../console';
import { ActionComparison } from './ActionComparison';
import { ENDS_ACCESS, ImpactList, useAccountImpact } from './AccountImpact';
import { DONE, explanation, GIVES_REASON, LABELS, TAKES_AWAY } from './decisions';
import { accountLabel, accountName, signInLabel } from './naming';
import { SameNameNotice } from './SameNameNotice';

/** The account an action is for, by its name and how it signs in. */
export function Whom({ account }: { account: AccountEntry }) {
  const t = useT();
  const label = signInLabel(account);
  return (
    <p className="[overflow-wrap:anywhere]">
      <span className="font-medium text-foreground">
        {accountName(account) ?? t('adminAccounts.unnamed')}
      </span>{' '}
      <span className={label === account.id ? 'font-mono text-xs' : ''}>{label}</span>
    </p>
  );
}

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
  const [reason, setReason] = useState('');
  const { busy, error, cause, run } = useAction();
  const ends = ENDS_ACCESS.has(action);
  const counted = useAccountImpact(account.id, ends);
  const stale = cause instanceof APIError && cause.code === 'version_conflict';

  async function apply() {
    await updateAccount(account, action, reason.trim())
      .catch((failure: unknown) => {
        if (failure instanceof APIError && failure.code === 'version_conflict') onChanged();
        throw failure;
      })
      .catch(worded({ version_conflict: 'adminAccounts.stale' }));
    toast.success(t(DONE[action], { label: accountName(account) ?? accountLabel(account, t) }));
    onDone(action);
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
          <p>{explanation(action, t)}</p>
        </div>
        {action === 'approve' && <SameNameNotice account={account} />}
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
        {error && <Notice error>{error}</Notice>}
      </div>
    </DialogFrame>
  );
}
