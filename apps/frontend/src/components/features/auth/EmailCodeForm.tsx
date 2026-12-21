'use client';
// The six-digit code a verification mail shows beside its link, typed in
// place of opening the link: read on a phone, entered on the laptop that signed
// up. The server takes a code from the same browsers as the link, the one that
// signed the account up or one signed in to it, and anywhere else refuses it
// with `verification_needs_password` until the account's password comes with
// it; a refusal leaves the code usable. `email_link_required` says no code
// proves this address, only the mail's link: a listed administrator address,
// or an account that has entered too many wrong codes.
import { useRef, useState, type FormEvent } from 'react';
import Link from 'next/link';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { verifyAccountEmailCode } from '@/lib/api/accounts';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { AccountField, AccountNotice } from './AccountFrame';
import { PasswordInput } from './PasswordInput';

const CODE_LENGTH = 6;

/**
 * Verify an address with its mail's code. `email` is the address when the page
 * already knows it, as after signing up or signing in; otherwise it is asked
 * for. `onVerified` runs once the address is verified, and the form then says so.
 */
export function EmailCodeForm({
  email: knownEmail,
  onVerified,
}: {
  email?: string;
  onVerified?: () => void;
}) {
  const t = useT();
  const { branding } = useSiteConfig();
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  // Set once the server wants the account's password with the code.
  const [needsPassword, setNeedsPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const submitting = useRef(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError(null);
    const address = (knownEmail ?? email).trim();
    try {
      if (needsPassword) await verifyAccountEmailCode(address, code, password);
      else await verifyAccountEmailCode(address, code);
      setPassword('');
      setDone(true);
      onVerified?.();
    } catch (cause) {
      const kind = cause instanceof APIError ? cause.code : '';
      if (kind === 'verification_needs_password') {
        setNeedsPassword(true);
        setError(t('account.emailCodeNeedsPassword'));
      } else if (kind === 'invalid_code') {
        setError(t('account.emailCodeInvalid'));
      } else if (kind === 'email_link_required') {
        setError(t('account.emailCodeLinkOnly'));
      } else {
        setError(getErrorMessage(cause));
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  if (done)
    return <AccountNotice>{t('account.verifyDone', { app_name: branding.appName })}</AccountNotice>;
  return (
    <form className="space-y-4" onSubmit={submit}>
      {error && <AccountNotice error>{error}</AccountNotice>}
      {knownEmail === undefined && (
        <AccountField id="email-code-address" label={t('account.email')}>
          <input
            id="email-code-address"
            className="ui-input w-full"
            type="email"
            autoComplete="email"
            autoCapitalize="none"
            spellCheck={false}
            required
            maxLength={320}
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </AccountField>
      )}
      <AccountField id="email-code" label={t('account.emailCode')}>
        <input
          id="email-code"
          className="ui-input w-full"
          inputMode="numeric"
          autoComplete="one-time-code"
          pattern="[0-9]{6}"
          required
          value={code}
          // A pasted "123 456" keeps its digits; anything past six is not a code.
          onChange={(event) => setCode(event.target.value.replace(/\D/g, '').slice(0, CODE_LENGTH))}
        />
      </AccountField>
      {needsPassword && (
        <AccountField
          id="email-code-password"
          label={t('account.password')}
          action={
            <Link
              className="ui-focus-ring rounded-sm text-[13px] font-medium text-accent hover:underline"
              href="/forgot-password"
            >
              {t('account.forgot')}
            </Link>
          }
        >
          <PasswordInput
            className="ui-input w-full"
            id="email-code-password"
            autoComplete="current-password"
            required
            maxLength={1024}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </AccountField>
      )}
      <button className="ui-button ui-button-primary w-full" disabled={busy} aria-busy={busy}>
        {busy ? t('account.saving') : t('account.verifyEmail')}
      </button>
    </form>
  );
}
