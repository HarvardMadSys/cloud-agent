'use client';
// An account's recent sign-in attempts, which can be purged once typed confirmation is given, as
// in HybridInference's user detail.
import { useRef, useState } from 'react';
import { Button } from '@/components/ui/Button';
import { useLocale } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { listLoginEvents, purgeLoginEvents, type LoginEvent } from '@/lib/api/accountAdmin';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { Notice } from '../console';
import { Time } from '../shared';
import { TypedConfirmation } from '../TypedConfirmation';
import { FLAT_CONFIRMATION, HISTORY_ROW } from './detail';
import { accountLabel, signInLabel } from './naming';

// What the control plane records of a sign-in attempt, as codes.
const SIGN_IN_METHODS: Record<string, TranslationKey> = {
  password: 'adminAccounts.history.method.password',
  phone: 'adminAccounts.history.method.phone',
  provider: 'adminAccounts.history.method.provider',
  setup: 'adminAccounts.history.method.setup',
};
const SIGN_IN_OUTCOMES: Record<string, TranslationKey> = {
  success: 'adminAccounts.history.outcome.success',
  failure: 'adminAccounts.history.outcome.failure',
};
const SIGN_IN_FAILURES: Record<string, TranslationKey> = {
  invalid_password: 'adminAccounts.history.failure.invalidPassword',
  invalid_code: 'adminAccounts.history.failure.invalidCode',
  user_not_found: 'adminAccounts.history.failure.userNotFound',
  rate_limited: 'adminAccounts.history.failure.rateLimited',
  account_deleted: 'adminAccounts.history.failure.accountDeleted',
  account_inactive: 'adminAccounts.history.failure.accountInactive',
  email_unverified: 'adminAccounts.history.failure.emailUnverified',
  browser_account_limit: 'adminAccounts.history.failure.browserAccountLimit',
  signup_disabled: 'adminAccounts.history.failure.signupDisabled',
};

/** A recorded code in the administrator's language; one this page does not know, as recorded. */
function codeLabel(t: Translator, labels: Record<string, TranslationKey>, code: string): string {
  return Object.hasOwn(labels, code) ? t(labels[code]) : code;
}

/** What came of an attempt and why, how it was made and from where. */
function attemptLine(t: Translator, event: LoginEvent): string {
  let outcome = codeLabel(t, SIGN_IN_OUTCOMES, event.outcome);
  if (event.failure_reason) {
    const reason = codeLabel(t, SIGN_IN_FAILURES, event.failure_reason);
    outcome = t('adminAccounts.history.withReason', { outcome, reason });
  }
  return [outcome, codeLabel(t, SIGN_IN_METHODS, event.method), event.ip].join(' · ');
}

export function SignInHistory({ account }: { account: AccountEntry }) {
  const { locale, t } = useLocale();
  const accountId = account.id;
  const [events, setEvents] = useState<LoginEvent[] | null>(null);
  const reading = useAction();
  const purging = useAction();
  const purges = useRef(0);
  const [confirming, setConfirming] = useState(false);
  async function load() {
    purging.clear();
    const before = purges.current;
    const read = await listLoginEvents(accountId);
    // Records read before a purge are gone.
    if (before === purges.current) setEvents(read.events);
  }
  async function purge() {
    setConfirming(false);
    reading.clear();
    await purgeLoginEvents({ accountId });
    purges.current += 1;
    setEvents([]);
  }
  const error = purging.error ?? reading.error;
  return (
    <div className="space-y-3 pt-3">
      <div className="flex flex-wrap gap-2">
        <Button busy={reading.busy !== false} onClick={() => void reading.run(load)}>
          {t('adminAccounts.history.show')}
        </Button>
        {events && events.length > 0 && !confirming && (
          <Button look="ghost" onClick={() => setConfirming(true)}>
            {t('adminAccounts.history.purge')}
          </Button>
        )}
      </div>
      {confirming && (
        // Deleted records are gone for good: how the account signs in, typed
        // out, enables the red button.
        <div className={FLAT_CONFIRMATION}>
          <TypedConfirmation
            label={t('adminAccounts.history.purge')}
            consequence={t('adminAccounts.history.confirm')}
            warning={t('adminAccounts.history.unrecoverable')}
            prompt={t('adminAccounts.typed.prompt')}
            phrase={signInLabel(account)}
            confirm={t('adminAccounts.history.deleteOf', { label: accountLabel(account, t) })}
            cancel={t('adminAccounts.confirm.keep')}
            autoFocus
            busy={purging.busy}
            onConfirm={() => void purging.run(purge)}
            onCancel={() => setConfirming(false)}
          />
        </div>
      )}
      {error && <Notice error>{error}</Notice>}
      {events && (
        <ul aria-label={t('adminAccounts.history.signIns')} className="border-t border-border/60">
          {events.length === 0 && (
            <li className="py-2.5 text-sm text-secondary">{t('adminAccounts.history.none')}</li>
          )}
          {events.map((event, index) => (
            <li key={index} className={HISTORY_ROW}>
              <span className="min-w-0 flex-[1_1_14rem] [overflow-wrap:anywhere]">
                {attemptLine(t, event)}
              </span>
              <Time
                value={event.created_at}
                locale={locale}
                className="shrink-0 tabular-nums text-muted"
              />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
