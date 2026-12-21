'use client';
import { useRef, useState, type FormEvent } from 'react';
import Link from 'next/link';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { resetPassword, verifyAccountEmail } from '@/lib/api/accounts';
import { announceSession } from '@/lib/auth/sessionSync';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { AccountField, AccountFrame, AccountNotice, BackToLogin } from './AccountFrame';
import { EmailCodeForm } from './EmailCodeForm';
import { NewPasswordFields } from './NewPasswordFields';
import { PasswordInput } from './PasswordInput';
import { validNewPassword } from './passwordPolicy';
import { useAuthOptions } from './useAuthOptions';
import { useMailToken } from './useMailToken';

/**
 * What a verification link asks before it is redeemed. The server takes the
 * link from the browser that signed up or one signed in to the account; from
 * any other it wants the account's password, and says so with the refusal
 * `verification_needs_password`, which leaves the link usable.
 */
function VerifyFields({
  needsPassword,
  password,
  onPassword,
}: {
  needsPassword: boolean;
  password: string;
  onPassword: (password: string) => void;
}) {
  const t = useT();
  return (
    <>
      <p className="text-sm text-muted">{t('account.verifyDescription')}</p>
      {needsPassword && (
        <AccountField
          id="verify-password"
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
            id="verify-password"
            autoComplete="current-password"
            required
            maxLength={1024}
            value={password}
            onChange={(event) => onPassword(event.target.value)}
          />
        </AccountField>
      )}
    </>
  );
}

/**
 * A verification page opened without its link's token: where the mail shows a
 * code, the code verifies the address instead.
 */
function MissingToken({ purpose }: { purpose: 'reset' | 'verify' }) {
  const t = useT();
  const options = useAuthOptions();
  if (purpose === 'verify' && options?.email_code === true) {
    return (
      <>
        <AccountNotice>{t('account.missingTokenCode')}</AccountNotice>
        <EmailCodeForm />
      </>
    );
  }
  return <AccountNotice error>{t('account.missingToken')}</AccountNotice>;
}

export function MailTokenForm({ purpose }: { purpose: 'reset' | 'verify' }) {
  const t = useT();
  const { branding } = useSiteConfig();
  const token = useMailToken();
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reclaimed, setReclaimed] = useState(false);
  // Set once the server wants the account's password for a verification link.
  const [needsPassword, setNeedsPassword] = useState(false);
  const submitting = useRef(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting.current || !token) return;
    if (purpose === 'reset' && !validNewPassword(password)) {
      setError(t('account.passwordRules'));
      return;
    }
    if (purpose === 'reset' && password !== confirm) {
      setError(t('account.passwordMismatch'));
      return;
    }
    submitting.current = true;
    setBusy(true);
    setError(null);
    try {
      if (purpose === 'reset') {
        const answer = await resetPassword(token, password);
        setReclaimed(answer.reclaimed === true);
        announceSession(null);
      } else if (needsPassword) await verifyAccountEmail(token, password);
      else await verifyAccountEmail(token);
      setPassword('');
      setConfirm('');
      setDone(true);
    } catch (cause) {
      const refused = cause instanceof APIError && cause.code === 'verification_needs_password';
      if (refused) setNeedsPassword(true);
      setError(refused ? t('account.verifyNeedsPassword') : getErrorMessage(cause));
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }
  return (
    <AccountFrame
      title={purpose === 'reset' ? t('account.resetPassword') : t('account.verifyEmail')}
    >
      {done ? (
        <>
          <AccountNotice>
            {purpose === 'reset'
              ? t('account.resetDone')
              : t('account.verifyDone', { app_name: branding.appName })}
          </AccountNotice>
          {reclaimed && <AccountNotice>{t('account.resetReclaimed')}</AccountNotice>}
        </>
      ) : (
        <>
          {token === null ? (
            <p role="status">{t('common.loading')}</p>
          ) : !token ? (
            <MissingToken purpose={purpose} />
          ) : (
            <form className="space-y-4" onSubmit={submit}>
              {error && <AccountNotice error>{error}</AccountNotice>}
              {purpose === 'reset' ? (
                <NewPasswordFields
                  password={password}
                  confirm={confirm}
                  onPassword={setPassword}
                  onConfirm={setConfirm}
                />
              ) : (
                <VerifyFields
                  needsPassword={needsPassword}
                  password={password}
                  onPassword={setPassword}
                />
              )}
              <button
                className="ui-button ui-button-primary w-full"
                disabled={busy}
                aria-busy={busy}
              >
                {busy
                  ? t('account.saving')
                  : purpose === 'reset'
                    ? t('account.resetPassword')
                    : t('account.verifyEmail')}
              </button>
            </form>
          )}
          <Link
            href={purpose === 'reset' ? '/forgot-password' : '/resend-verification'}
            className="block text-sm text-accent underline"
          >
            {t('account.newLink')}
          </Link>
        </>
      )}
      <BackToLogin />
    </AccountFrame>
  );
}
