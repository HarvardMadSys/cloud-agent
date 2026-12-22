'use client';
import { useRef, useState, type FormEvent } from 'react';
import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers/LocaleProvider';
import { forgotPassword, resendVerification } from '@/lib/api/accounts';
import { getErrorMessage } from '@/lib/utils/errors';
import { AccountFrame, AccountNotice, BackToLogin } from './AccountFrame';
import { useAuthOptions } from './useAuthOptions';

export function EmailRequestForm({ purpose }: { purpose: 'reset' | 'verify' }) {
  const t = useT();
  // Both requests answer 503 without a mail transport: say why rather than offer a form that can
  // only fail. Unread options leave the form as it is.
  const cannotMail = useAuthOptions()?.email_delivery === false;
  const [email, setEmail] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError(null);
    try {
      await (purpose === 'reset' ? forgotPassword(email.trim()) : resendVerification(email.trim()));
      setDone(true);
    } catch (cause) {
      setError(getErrorMessage(cause));
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }
  return (
    <AccountFrame title={purpose === 'reset' ? t('account.forgot') : t('account.resend')}>
      {cannotMail ? (
        <AccountNotice>{t('account.mailUnavailable')}</AccountNotice>
      ) : done ? (
        <AccountNotice>{t('account.mailSent')}</AccountNotice>
      ) : (
        <form className="space-y-4" onSubmit={submit}>
          {error && <AccountNotice error>{error}</AccountNotice>}
          <FormField label={t('account.email')}>
            <input
              id="email"
              className="ui-input w-full"
              type="email"
              autoComplete="email"
              autoCapitalize="none"
              required
              maxLength={255}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </FormField>
          <button className="ui-button ui-button-primary w-full" disabled={busy} aria-busy={busy}>
            {busy ? t('account.saving') : t('account.sendLink')}
          </button>
        </form>
      )}
      <BackToLogin />
    </AccountFrame>
  );
}
