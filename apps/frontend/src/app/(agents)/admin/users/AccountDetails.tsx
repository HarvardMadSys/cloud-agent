'use client';
// What an administrator keeps about an account beside its decisions: a private
// note, the message a suspended account is shown at sign-in, and its recent
// sign-in attempts (which can be purged, once typed confirmation is given), as
// HybridInference's user detail.
import Link from 'next/link';
import { useId, useState, type ReactNode } from 'react';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import {
  listLoginEvents,
  purgeLoginEvents,
  saveAccountNotes,
  type LoginEvent,
} from '@/lib/api/accountAdmin';
import type { Locale } from '@/lib/i18n/locales';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { getErrorMessage } from '@/lib/utils/errors';
import { Section } from '@/components/ui/Section';
import { FORM_ACTIONS, FORM_STACK, STACK_LABEL, Notice } from '../console';
import { dateTime, timeTitle } from '../shared';
import { TypedConfirmation } from '../TypedConfirmation';
import { FLAT_CONFIRMATION } from './detail';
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

/**
 * One attempt: when, how, what came of it and why, and from where. The time is
 * in the administrator's language, as the words around it are, not the browser's.
 */
function attemptLine(t: Translator, locale: Locale, event: LoginEvent): string {
  let outcome = codeLabel(t, SIGN_IN_OUTCOMES, event.outcome);
  if (event.failure_reason) {
    const reason = codeLabel(t, SIGN_IN_FAILURES, event.failure_reason);
    outcome = t('adminAccounts.history.withReason', { outcome, reason });
  }
  const when = dateTime(event.created_at, { locale });
  return [when, codeLabel(t, SIGN_IN_METHODS, event.method), outcome, event.ip].join(' · ');
}

/**
 * A step that takes something from an account, asked once more with what it
 * will do, and `details` (what it reaches) below the question. A step that
 * loses data for good asks for typed confirmation instead.
 */
export function ConfirmBar({
  children,
  details,
  confirm,
  cancel,
  disabled,
  onConfirm,
  onCancel,
}: {
  children: ReactNode;
  details?: ReactNode;
  confirm: string;
  /** The way back; "Keep them" when left out. */
  cancel?: string;
  /** Held, as while what it reaches is still being counted. */
  disabled?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const t = useT();
  return (
    <div className="space-y-3" role="alertdialog">
      <p className="text-sm text-foreground">{children}</p>
      {details}
      <div className="flex flex-wrap items-center gap-2">
        <button className="ui-button ui-button-danger" disabled={disabled} onClick={onConfirm}>
          {confirm}
        </button>
        <button className="ui-button ui-button-secondary" onClick={onCancel}>
          {cancel ?? t('adminAccounts.confirm.keep')}
        </button>
      </div>
    </div>
  );
}

export function AccountNotes({ account, onSaved }: { account: AccountEntry; onSaved: () => void }) {
  const t = useT();
  const [note, setNote] = useState(account.admin_note ?? '');
  const [message, setMessage] = useState(account.suspension_message ?? '');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const id = useId();
  async function save() {
    setBusy(true);
    setError(null);
    try {
      await saveAccountNotes(account, { admin_note: note, suspension_message: message });
      onSaved();
    } catch (cause) {
      setError(getErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Section id={`${id}-notes`} title={t('adminAccounts.heading.notes')}>
      <div className={FORM_STACK}>
        <label className={STACK_LABEL} htmlFor="admin-note">
          {t('adminAccounts.notes.note')}
        </label>
        <textarea
          id="admin-note"
          className="ui-input w-full"
          rows={2}
          maxLength={2000}
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
      </div>
      <div className={FORM_STACK}>
        <label className={STACK_LABEL} htmlFor="suspension-message">
          {t('adminAccounts.notes.message')}
        </label>
        <textarea
          id="suspension-message"
          className="ui-input w-full"
          rows={2}
          maxLength={2000}
          value={message}
          onChange={(e) => setMessage(e.target.value)}
        />
      </div>
      {error && <Notice error>{error}</Notice>}
      <div className={FORM_ACTIONS}>
        <button
          className="ui-button ui-button-secondary"
          disabled={busy}
          onClick={() => void save()}
        >
          {t('adminAccounts.notes.save')}
        </button>
      </div>
    </Section>
  );
}

export function SignInHistory({ account }: { account: AccountEntry }) {
  const { locale, t } = useLocale();
  const accountId = account.id;
  const [events, setEvents] = useState<LoginEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const id = useId();
  async function load() {
    setError(null);
    try {
      setEvents((await listLoginEvents(accountId)).events);
    } catch (cause) {
      setError(getErrorMessage(cause));
    }
  }
  async function purge() {
    setError(null);
    setConfirming(false);
    try {
      await purgeLoginEvents({ accountId });
      setEvents([]);
    } catch (cause) {
      setError(getErrorMessage(cause));
    }
  }
  return (
    <Section id={`${id}-history`} title={t('adminAccounts.heading.history')}>
      <div className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <button className="ui-button ui-button-secondary" onClick={() => void load()}>
            {t('adminAccounts.history.show')}
          </button>
          <Link
            href={`/admin/audit?${new URLSearchParams({ user: accountId }).toString()}`}
            className="ui-button ui-button-secondary"
          >
            {t('adminAccounts.history.audit')}
          </Link>
          {events && events.length > 0 && !confirming && (
            <button className="ui-button ui-button-ghost" onClick={() => setConfirming(true)}>
              {t('adminAccounts.history.purge')}
            </button>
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
              onConfirm={() => void purge()}
              onCancel={() => setConfirming(false)}
            />
          </div>
        )}
        {error && <Notice error>{error}</Notice>}
        {events && (
          <ul className="text-xs leading-5">
            {events.length === 0 && (
              <li className="text-secondary">{t('adminAccounts.history.none')}</li>
            )}
            {events.map((event, index) => (
              <li
                key={index}
                className="break-all border-b border-border/60 py-1.5 tabular-nums last:border-b-0"
                title={timeTitle(event.created_at, locale)}
              >
                {attemptLine(t, locale, event)}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Section>
  );
}
