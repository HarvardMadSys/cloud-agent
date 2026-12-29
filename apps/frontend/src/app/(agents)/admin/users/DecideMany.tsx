'use client';
// Approving or declining several applications at once. The accounts are those that were ticked, as
// they were then: each is named here, and each request carries the version that was ticked, so the
// server refuses one that somebody has changed since. What could not be done is listed with why.
import { useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';
import { useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { FormField } from '@/components/ui/FormField';
import { updateAccount, type AccountEntry } from '@/lib/api/accounts';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { accessDenied } from '../shared';
import { actionsFor } from './AccountActions';
import { AccountState, isVerified } from './accountStates';
import { accountName, signInLabel } from './naming';
import { SameNameNotice } from './SameNameNotice';

export type Decision = 'approve' | 'reject';

const WORDS: Record<
  Decision,
  Record<'ask' | 'done', [one: TranslationKey, other: TranslationKey]>
> = {
  approve: {
    ask: ['adminAccounts.many.approveOne', 'adminAccounts.many.approveCount'],
    done: ['adminAccounts.many.approvedOne', 'adminAccounts.many.approved'],
  },
  reject: {
    ask: ['adminAccounts.many.rejectOne', 'adminAccounts.many.rejectCount'],
    done: ['adminAccounts.many.rejectedOne', 'adminAccounts.many.rejected'],
  },
};

function counted(t: Translator, decision: Decision, words: 'ask' | 'done', count: number): string {
  const [one, other] = WORDS[decision][words];
  return t(count === 1 ? one : other, { count });
}

interface Failure {
  account: AccountEntry;
  why: string;
}

function whyNot(cause: unknown, t: Translator): string {
  if (!(cause instanceof APIError)) return getErrorMessage(cause);
  // Without an answer it may still have been done.
  if (cause.statusCode === undefined) return t('adminAccounts.many.noAnswer');
  return cause.code === 'version_conflict'
    ? t('adminAccounts.many.changed')
    : getErrorMessage(cause);
}

/** Decides one account after another. Once access is refused, it tries no more of them. */
async function decide(accounts: AccountEntry[], decision: Decision, reason: string, t: Translator) {
  const failures: Failure[] = [];
  let denied = false;
  for (const account of accounts) {
    if (denied) {
      failures.push({ account, why: t('adminAccounts.many.notTried') });
      continue;
    }
    try {
      await updateAccount(account, decision, reason);
    } catch (cause) {
      denied = accessDenied(cause);
      failures.push({ account, why: whyNot(cause, t) });
    }
  }
  return failures;
}

/** One of the accounts, by its name and how it signs in, with what there is to know about it. */
function Person({ account, children }: { account: AccountEntry; children?: ReactNode }) {
  const t = useT();
  const name = accountName(account);
  const label = signInLabel(account);
  return (
    <li className="space-y-1 border-b border-border/60 py-2.5 last:border-b-0">
      <p className="break-words">
        <span className="font-medium text-foreground">{name ?? t('adminAccounts.unnamed')}</span>{' '}
        <span className={`text-xs text-secondary ${label === account.id ? 'font-mono' : ''}`}>
          {label}
        </span>
      </p>
      {children}
    </li>
  );
}

function People({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section aria-label={title}>
      {title && <h3 className="text-xs font-semibold text-secondary">{title}</h3>}
      <ul>{children}</ul>
    </section>
  );
}

const canDecide = (account: AccountEntry, decision: Decision) =>
  actionsFor(account).includes(decision);

export function DecideMany({
  accounts,
  decision,
  onClose,
  onDecided,
}: {
  /** As they were when they were ticked. Pass the same ones for as long as it is open. */
  accounts: AccountEntry[];
  decision: Decision;
  onClose: () => void;
  /** After the requests, whatever came of them. */
  onDecided: () => void;
}) {
  const t = useT();
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [failures, setFailures] = useState<Failure[] | null>(null);
  const included = accounts.filter((account) => canDecide(account, decision));
  const leftOut = accounts.filter((account) => !canDecide(account, decision));

  async function apply() {
    setBusy(true);
    const failed = await decide(included, decision, reason.trim(), t);
    setBusy(false);
    onDecided();
    if (failed.length) return setFailures(failed);
    toast.success(counted(t, decision, 'done', included.length));
    onClose();
  }

  if (failures)
    return (
      <DialogFrame
        size="lg"
        title={counted(t, decision, 'done', included.length - failures.length)}
        closeLabel={t('adminAccounts.close')}
        onClose={onClose}
        footer={<Button onClick={onClose}>{t('adminAccounts.close')}</Button>}
      >
        <div role="alert" className="text-sm">
          <People title={t('adminAccounts.many.failed')}>
            {failures.map(({ account, why }) => (
              <Person key={account.id} account={account}>
                <p className="break-words text-status-error">{why}</p>
              </Person>
            ))}
          </People>
        </div>
      </DialogFrame>
    );

  const ask = counted(t, decision, 'ask', included.length);
  return (
    <DialogFrame
      size="lg"
      title={ask}
      closeLabel={t('adminAccounts.many.cancel')}
      closeButton={false}
      onClose={onClose}
      busy={busy}
      initialFocus="button[data-cancel]"
      footer={
        <>
          <Button data-cancel="" held={busy} onClick={onClose}>
            {t('adminAccounts.many.cancel')}
          </Button>
          <Button
            look={decision === 'approve' ? 'primary' : 'danger'}
            busy={busy}
            disabled={included.length === 0}
            onClick={() => void apply()}
          >
            {ask}
          </Button>
        </>
      }
    >
      <div className="space-y-4 text-sm">
        {included.length > 0 && (
          <People>
            {included.map((account) => (
              <Person key={account.id} account={account}>
                {account.waitlist.purpose && (
                  <p className="whitespace-pre-wrap break-words text-secondary">
                    {account.waitlist.purpose}
                  </p>
                )}
                <SameNameNotice account={account} />
              </Person>
            ))}
          </People>
        )}
        {leftOut.length > 0 && (
          <People title={t('adminAccounts.many.leftOut')}>
            {leftOut.map((account) => (
              <Person key={account.id} account={account}>
                <p className="text-status-warning">
                  {isVerified(account) ? (
                    <AccountState account={account} />
                  ) : (
                    t('adminAccounts.emailUnverified')
                  )}
                </p>
              </Person>
            ))}
          </People>
        )}
        {decision === 'reject' && (
          <FormField
            label={t('adminAccounts.many.reasonLabel')}
            hint={t('adminAccounts.many.reapply')}
          >
            <textarea
              className="ui-input w-full"
              rows={3}
              maxLength={2000}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              disabled={busy}
            />
          </FormField>
        )}
      </div>
    </DialogFrame>
  );
}
