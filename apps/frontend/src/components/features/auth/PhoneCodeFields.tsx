'use client';
// A number and the six-digit code sent to it; the button waits out the cooldown the API returns.
// With Turnstile configured, every code needs a fresh token, from this form's own challenge unless
// the page shares one.
import { useCallback, useEffect, useState } from 'react';
import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers/LocaleProvider';
import { sendPhoneCode, type PhonePurpose } from '@/lib/api/accounts';
import { useAction } from '@/lib/useAction';
import { TurnstileWidget } from './TurnstileWidget';

export function PhoneCodeFields({
  purpose,
  phone,
  code,
  onPhone,
  onCode,
  onError,
  defaultCountryCode,
  siteKey,
  captchaToken,
  onCaptchaUsed,
  fixedPhone,
}: {
  purpose: PhonePurpose;
  phone: string;
  code: string;
  onPhone: (value: string) => void;
  onCode: (value: string) => void;
  /** Why the code was not sent; null as another is asked for. */
  onError: (cause: unknown) => void;
  defaultCountryCode?: string;
  /** The deployment's Turnstile site key: a code is then sent only with a token. */
  siteKey?: string | null;
  /** A token from a challenge the page shows itself; this form then shows none. */
  captchaToken?: string | null;
  /** Called after each request with the page's token, which is spent. */
  onCaptchaUsed?: () => void;
  /** The account's own verified number: shown, not typed. */
  fixedPhone?: string;
}) {
  const t = useT();
  const [wait, setWait] = useState(0);
  const { busy: sending, run } = useAction();
  const [sent, setSent] = useState(false);
  const shared = captchaToken !== undefined;
  const [ownToken, setOwnToken] = useState<string | null>(null);
  const [resetKey, setResetKey] = useState(0);
  const onToken = useCallback((token: string | null) => setOwnToken(token), []);
  const token = shared ? captchaToken : ownToken;
  const needsToken = Boolean(siteKey);
  useEffect(() => {
    if (wait <= 0) return;
    const timer = window.setTimeout(() => setWait((value) => value - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [wait]);
  const waiting = sending || wait > 0;
  async function send() {
    onError(null);
    try {
      const answer = await sendPhoneCode(fixedPhone ?? phone, purpose, token ?? undefined);
      setSent(true);
      setWait(answer.retry_after);
    } catch (cause) {
      onError(cause);
    }
    // The token went with this request, answered or not: never send it again.
    if (needsToken) {
      if (shared) onCaptchaUsed?.();
      else setResetKey((value) => value + 1);
    }
  }
  return (
    <>
      {fixedPhone ? (
        <p className="text-sm text-secondary">{t('phone.codeTo', { phone: fixedPhone })}</p>
      ) : (
        <FormField label={t('phone.number')}>
          <input
            id={`phone-${purpose}`}
            className="ui-input w-full"
            type="tel"
            autoComplete="tel"
            inputMode="tel"
            placeholder={defaultCountryCode ? `+${defaultCountryCode} …` : '+1 202 555 0123'}
            maxLength={32}
            required
            value={phone}
            onChange={(e) => onPhone(e.target.value)}
          />
        </FormField>
      )}
      {needsToken && !shared && siteKey && (
        <TurnstileWidget siteKey={siteKey} onToken={onToken} resetKey={resetKey} />
      )}
      <div className="flex items-end gap-2">
        <div className="min-w-0 flex-1">
          <FormField label={t('phone.code')}>
            <input
              id={`code-${purpose}`}
              className="ui-input w-full"
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="[0-9]{6}"
              required
              value={code}
              // Not maxLength: it would cut a pasted "123 456" before the space is dropped.
              onChange={(e) => onCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
            />
          </FormField>
        </div>
        <button
          type="button"
          className="ui-button ui-button-secondary ui-button-held shrink-0"
          disabled={!waiting && (!(fixedPhone ?? phone).trim() || (needsToken && !token))}
          aria-disabled={waiting}
          onClick={() => {
            if (!waiting) void run(send);
          }}
        >
          {wait > 0
            ? t('phone.resendIn', { seconds: wait })
            : sent
              ? t('phone.resend')
              : t('phone.send')}
        </button>
      </div>
      {sent && <p className="text-xs text-secondary">{t('phone.sentHint')}</p>}
    </>
  );
}
