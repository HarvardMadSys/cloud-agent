'use client';
// Approving or declining several applications at once. The accounts are those that were ticked, as
// they were then: each is named here, and each request carries the version that was ticked, so the
// server refuses one that somebody has changed since. What could not be done is listed with why.
import { useEffect, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';
import { useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { FormField } from '@/components/ui/FormField';
import type { AccountEntry } from '@/lib/api/accounts';
import { AUTH_EXPIRED_EVENT } from '@/lib/api/client';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { useMountedRef } from '@/lib/useMountedRef';
import { actionsFor } from './decisions';
import { decidedBefore, DecidedBy } from './AccountHistory';
import { AccessState, AccountState, isWaiting } from './accountStates';
import { decideEach, type Decision, type Outcome } from './decideEach';
import { accountName, signInLabel } from './naming';
import { SameNameNotice } from './SameNameNotice';

const WORDS: Record<
  Decision,
  Record<'ask' | 'done', [one: TranslationKey, other: TranslationKey]> & { did: TranslationKey }
> = {
  approve: {
    ask: ['adminAccounts.many.approveOne', 'adminAccounts.many.approveCount'],
    done: ['adminAccounts.many.approvedOne', 'adminAccounts.many.approved'],
    did: 'adminAccounts.count.approved',
  },
  reject: {
    ask: ['adminAccounts.many.rejectOne', 'adminAccounts.many.rejectCount'],
    done: ['adminAccounts.many.rejectedOne', 'adminAccounts.many.rejected'],
    did: 'adminAccounts.filter.rejected',
  },
};

const REFUSED: Record<NonNullable<Outcome['refused']>, TranslationKey> = {
  access: 'adminAccounts.many.accessRefused',
  session: 'adminAccounts.many.signedOut',
};

function counted(t: Translator, decision: Decision, words: 'ask' | 'done', count: number): string {
  const [one, other] = WORDS[decision][words];
  return t(count === 1 ? one : other, { count });
}

/** The page has been left: how many were done is all there is room for. */
function tell({ done, failed, notTried }: Outcome, decision: Decision, t: Translator) {
  const parts = [counted(t, decision, 'done', done.length)];
  if (failed.length) parts.push(t('adminAccounts.many.failedCount', { count: failed.length }));
  if (notTried.length)
    parts.push(t('adminAccounts.many.notTriedCount', { count: notTried.length }));
  const text = parts.join(' · ');
  if (parts.length > 1) toast.error(text);
  else toast.success(text);
}

/** While `asks`, the browser asks before it closes or reloads the tab. */
function useAskToClose(asks: boolean) {
  useEffect(() => {
    if (!asks) return undefined;
    const ask = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', ask);
    return () => window.removeEventListener('beforeunload', ask);
  }, [asks]);
}

/**
 * The end of the session takes the whole page away at once. While `held` it waits, so that the
 * reader still learns what was done before it.
 */
function useSessionEndHeld(held: boolean) {
  useEffect(() => {
    if (!held) return undefined;
    let ended = false;
    const hold = (event: Event) => {
      ended = true;
      event.stopImmediatePropagation();
    };
    window.addEventListener(AUTH_EXPIRED_EVENT, hold, { capture: true });
    return () => {
      window.removeEventListener(AUTH_EXPIRED_EVENT, hold, { capture: true });
      if (ended) window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
    };
  }, [held]);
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

/** What came of it, where not all of it was done. */
function Results({ outcome, decision }: { outcome: Outcome; decision: Decision }) {
  const t = useT();
  const { done, failed, notTried, refused } = outcome;
  return (
    <div className="space-y-4 text-sm">
      <div role="alert" className="space-y-4">
        {refused && <p className="text-status-error">{t(REFUSED[refused])}</p>}
        <People title={t('adminAccounts.many.failed')}>
          {failed.map(({ account, why }) => (
            <Person key={account.id} account={account}>
              <p className="break-words text-status-error">{why}</p>
            </Person>
          ))}
          {notTried.map((account) => (
            <Person key={account.id} account={account}>
              <p className="text-secondary">{t('adminAccounts.many.notTried')}</p>
            </Person>
          ))}
        </People>
      </div>
      {done.length > 0 && (
        <People title={t(WORDS[decision].did)}>
          {done.map((account) => (
            <Person key={account.id} account={account} />
          ))}
        </People>
      )}
    </div>
  );
}

const canDecide = (account: AccountEntry, decision: Decision) =>
  actionsFor(account).includes(decision);

/** Why an account cannot be decided: its state, its application's, or what is known of its email. */
function WhyLeftOut({ account }: { account: AccountEntry }) {
  const t = useT();
  if (account.status !== 'active') return <AccountState account={account} />;
  if (!isWaiting(account)) return <AccessState account={account} />;
  // Only a proven email is an administrator's by the setting.
  if (account.admin_by_setting) return <>{t('adminAccounts.fewer.listed')}</>;
  return <>{t('adminAccounts.emailUnverified')}</>;
}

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
  onDecided: (outcome: Outcome) => void;
}) {
  const t = useT();
  const mounted = useMountedRef();
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  useAskToClose(busy);
  useSessionEndHeld(busy || outcome !== null);
  const included = accounts.filter((account) => canDecide(account, decision));
  const leftOut = accounts.filter((account) => !canDecide(account, decision));

  async function apply() {
    setBusy(true);
    const result = await decideEach(included, decision, reason.trim(), t, () => !mounted.current);
    if (!mounted.current) return tell(result, decision, t);
    setBusy(false);
    onDecided(result);
    if (result.done.length < included.length) return setOutcome(result);
    toast.success(counted(t, decision, 'done', included.length));
    onClose();
  }

  if (outcome) {
    const leave = t(
      outcome.refused === 'session' ? 'adminAccounts.many.signIn' : 'adminAccounts.close',
    );
    return (
      <DialogFrame
        size="lg"
        title={counted(t, decision, 'done', outcome.done.length)}
        closeLabel={t('adminAccounts.close')}
        onClose={onClose}
        footer={<Button onClick={onClose}>{leave}</Button>}
      >
        <Results outcome={outcome} decision={decision} />
      </DialogFrame>
    );
  }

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
                {decidedBefore(account) && (
                  <div className="flex flex-wrap gap-x-1.5 text-secondary">
                    {t('adminAccounts.history.before')} <DecidedBy account={account} />
                  </div>
                )}
                {/* Following a link would leave the rest undecided. */}
                <SameNameNotice account={account} linked={!busy} />
              </Person>
            ))}
          </People>
        )}
        {leftOut.length > 0 && (
          <People title={t('adminAccounts.many.leftOut')}>
            {leftOut.map((account) => (
              <Person key={account.id} account={account}>
                <p className="text-status-warning">
                  <WhyLeftOut account={account} />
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
