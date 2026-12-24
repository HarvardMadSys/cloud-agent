'use client';
// The six-digit code a verification mail shows beside its link. From a browser that neither signed
// the account up nor is signed in to it, the server also wants the password
// (`verification_needs_password`); a refusal leaves the code usable. `email_link_required` means
// only the mail's link proves this address.
import { useState, type FormEvent } from 'react';
import Link from 'next/link';
import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { verifyAccountEmailCode } from '@/lib/api/accounts';
import { useAction } from '@/lib/useAction';
import { APIError, worded } from '@/lib/utils/errors';
import { AccountNotice } from './AccountFrame';
import { PasswordInput } from './PasswordInput';

const CODE_LENGTH = 6;
const REFUSALS = {
  verification_needs_password: 'account.emailCodeNeedsPassword',
  invalid_code: 'account.emailCodeInvalid',
  email_link_required: 'account.emailCodeLinkOnly',
} as const;

/** The server asks for the account's password with the code or link. */
export const wantsPassword = (cause: unknown) =>
  cause instanceof APIError && cause.code === 'verification_needs_password';

/** `email` is the address when the page already knows it; otherwise it is asked for. */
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
  const [needsPassword, setNeedsPassword] = useState(false);
  const [done, setDone] = useState(false);
  const { busy, error, cause, run } = useAction();
  // It stays asked for, whatever the next answer is.
  if (wantsPassword(cause) && !needsPassword) setNeedsPassword(true);

  async function verify() {
    const address = (knownEmail ?? email).trim();
    const secret = needsPassword ? password : undefined;
    await verifyAccountEmailCode(address, code, secret).catch(worded(REFUSALS));
    setPassword('');
    setDone(true);
    onVerified?.();
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void run(verify);
  }

  if (done)
    return <AccountNotice>{t('account.verifyDone', { app_name: branding.appName })}</AccountNotice>;
  return (
    <form className="space-y-4" onSubmit={submit}>
      {error && <AccountNotice error>{error}</AccountNotice>}
      {knownEmail === undefined && (
        <FormField label={t('account.email')}>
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
        </FormField>
      )}
      <FormField label={t('account.emailCode')}>
        <input
          id="email-code"
          className="ui-input w-full"
          inputMode="numeric"
          autoComplete="one-time-code"
          pattern="[0-9]{6}"
          required
          value={code}
          // A pasted "123 456" keeps its digits.
          onChange={(event) => setCode(event.target.value.replace(/\D/g, '').slice(0, CODE_LENGTH))}
        />
      </FormField>
      {needsPassword && (
        <FormField
          label={t('account.password')}
          action={
            <Link
              className="ui-focus-ring rounded-sm text-[13px] font-medium ui-link"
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
        </FormField>
      )}
      <button
        className="ui-button ui-button-primary ui-button-held w-full"
        aria-disabled={busy}
        aria-busy={busy}
      >
        {busy ? t('account.saving') : t('account.verifyEmail')}
      </button>
    </form>
  );
}
