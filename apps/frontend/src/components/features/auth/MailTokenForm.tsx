'use client';
import { useState, type FormEvent } from 'react';
import Link from 'next/link';
import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { resetPassword, verifyAccountEmail } from '@/lib/api/accounts';
import { announceSession } from '@/lib/auth/sessionSync';
import { useAction } from '@/lib/useAction';
import { worded } from '@/lib/utils/errors';
import { AccountFrame, AccountNotice, BackToLogin } from './AccountFrame';
import { EmailCodeForm, wantsPassword } from './EmailCodeForm';
import { NewPasswordFields } from './NewPasswordFields';
import { PasswordInput } from './PasswordInput';
import { checkNewPassword } from './passwordPolicy';
import { useAuthOptions } from './useAuthOptions';
import { useMailToken } from './useMailToken';
import '@/lib/i18n/dictionaries/accountParity';

/**
 * The server takes a verification link from the browser that signed up or one signed in to the
 * account; any other must give the password (`verification_needs_password`), and the link stays
 * usable.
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
            id="verify-password"
            autoComplete="current-password"
            required
            maxLength={1024}
            value={password}
            onChange={(event) => onPassword(event.target.value)}
          />
        </FormField>
      )}
    </>
  );
}

/** A verification page opened without its link's token: the mailed code can verify the address. */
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
  const [done, setDone] = useState(false);
  const [reclaimed, setReclaimed] = useState(false);
  const [needsPassword, setNeedsPassword] = useState(false);
  const { busy, error, cause, run } = useAction();
  // It stays asked for, whatever the next answer is.
  if (wantsPassword(cause) && !needsPassword) setNeedsPassword(true);

  async function send(mailed: string) {
    if (purpose === 'reset') {
      checkNewPassword(password, confirm);
      const answer = await resetPassword(mailed, password);
      setReclaimed(answer.reclaimed === true);
      announceSession(null);
    } else {
      await verifyAccountEmail(mailed, needsPassword ? password : undefined).catch(
        worded({ verification_needs_password: 'account.verifyNeedsPassword' }),
      );
    }
    setPassword('');
    setConfirm('');
    setDone(true);
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    if (token) void run(() => send(token));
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
                className="ui-button ui-button-primary ui-button-held w-full"
                aria-disabled={busy}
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
            className="block text-sm ui-link"
          >
            {t('account.newLink')}
          </Link>
        </>
      )}
      <BackToLogin />
    </AccountFrame>
  );
}
