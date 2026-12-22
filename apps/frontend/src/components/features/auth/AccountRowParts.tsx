'use client';
// The pieces every row of the Account page is built from: a row whose action
// opens its form in place, the form's buttons and request, and the owner's
// proof each change of how the account signs in asks for again (its password,
// or a code sent to its verified phone when it has none, or for an account
// that signs in only with the provider a recent sign-in with it).
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountIdentity, AuthOptions, SignInProvider } from '@/lib/api/accounts';
import type { OwnerProof } from '@/lib/api/accountSelf';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { AccountField, AccountNotice } from './AccountFrame';
import { PasswordInput } from './PasswordInput';
import { PhoneCodeFields } from './PhoneCodeFields';
import { ProviderSignInAgain } from './ProviderSignIn';

/** What an owner's proof confirms: a code to the account's own number is bound to it. */
type ProofPurpose =
  | 'set_password'
  | 'bind_email'
  | 'delete_account'
  | 'link_provider'
  | 'unlink_provider'
  | 'bind'
  | 'remove_phone';

/** What an open form is given: close with a notice for its row, or cancel. */
export interface FormProps {
  onDone: (notice: string | null) => void;
  onCancel: () => void;
}

/** What a row of the sign-in details is given. */
export interface RowProps {
  account: AccountIdentity;
  options: AuthOptions | null;
  onChanged: () => void;
}

export function Badge({ ok, children }: { ok: boolean; children: ReactNode }) {
  return (
    <span
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${ok ? 'bg-status-success/10 text-status-success' : 'bg-surface-muted text-muted'}`}
    >
      {children}
    </span>
  );
}

/**
 * One labelled row. With `form`, its action (short visible text, a full
 * accessible name) opens that form below the value; the form's Cancel or Esc
 * closes it, and focus returns to the action.
 */
export function AccountRow({
  label,
  value,
  action,
  actionName,
  danger = false,
  initialNotice,
  form,
}: {
  label: string;
  value: ReactNode;
  action?: string;
  actionName?: string;
  danger?: boolean;
  /** A notice to show when the row first appears, as if a form had just closed with it. */
  initialNotice?: string | null;
  form?: (props: FormProps) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState<string | null | undefined>(initialNotice);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const opened = useRef(false);
  useEffect(() => {
    if (open) panel.current?.querySelector<HTMLElement>('input, button')?.focus();
    else if (opened.current) button.current?.focus();
    opened.current = open;
  }, [open]);
  const close = useCallback((message: string | null) => {
    setNotice(message);
    setOpen(false);
  }, []);
  return (
    <div className="border-b border-border px-4 py-4 last:border-b-0 sm:px-5">
      <div className="flex items-center justify-between gap-4">
        <div className="grid min-h-8 min-w-0 flex-1 content-center gap-1 sm:grid-cols-[10rem_minmax(0,1fr)] sm:gap-4">
          <span className="text-sm font-medium text-foreground">{label}</span>
          <div className="flex min-w-0 flex-wrap items-center gap-2 break-words text-sm text-secondary">
            {value}
          </div>
        </div>
        {form && action && !open && (
          <button
            ref={button}
            type="button"
            aria-label={actionName}
            className={`ui-button ui-button-secondary shrink-0 ${danger ? 'text-red-700 dark:text-red-300' : ''}`}
            onClick={() => {
              setNotice(null);
              setOpen(true);
            }}
          >
            {action}
          </button>
        )}
      </div>
      {notice && (
        <div className="mt-3 sm:pl-[11rem]">
          <AccountNotice>{notice}</AccountNotice>
        </div>
      )}
      {form && open && (
        <div
          ref={panel}
          role="group"
          aria-label={actionName}
          className="mt-4 max-w-md sm:ml-[11rem]"
        >
          {form({ onDone: close, onCancel: () => close(null) })}
        </div>
      )}
    </div>
  );
}

/**
 * Submit and Cancel. While a request is out both wait, as does Esc: they are
 * marked aria-disabled, not disabled, and a press does nothing. A browser takes
 * focus from a disabled button, so the owner would lose their place in the form
 * the request leaves open when it fails.
 */
export function FormActions({
  submit,
  busy,
  disabled = false,
  danger = false,
  onCancel,
}: {
  submit: string;
  busy: boolean;
  disabled?: boolean;
  danger?: boolean;
  onCancel: () => void;
}) {
  const t = useT();
  return (
    <div className="flex flex-wrap items-center gap-2 pt-1">
      {/* Busy, a filled button keeps its colour: it is working, not unavailable. */}
      <button
        type="submit"
        className={`ui-button ${danger ? 'ui-button-danger' : 'ui-button-primary'} aria-disabled:cursor-not-allowed aria-disabled:opacity-80`}
        disabled={disabled}
        aria-disabled={busy}
        onClick={(event) => {
          if (busy) event.preventDefault();
        }}
      >
        {submit}
      </button>
      <button
        type="button"
        className="ui-button ui-button-ghost aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
        aria-disabled={busy}
        onClick={() => {
          if (!busy) onCancel();
        }}
      >
        {t('security.cancel')}
      </button>
    </div>
  );
}

export function escapeCancels(busy: boolean, onCancel: () => void) {
  return (event: KeyboardEvent<HTMLFormElement>) => {
    if (event.key !== 'Escape' || busy) return;
    event.stopPropagation();
    onCancel();
  };
}

/** The current password, or a code sent to the account's own verified phone. */
export function OwnerProofFields({
  account,
  purpose,
  proof,
  onProof,
  onError,
  siteKey,
}: {
  account: AccountIdentity;
  purpose: ProofPurpose;
  proof: OwnerProof;
  onProof: (proof: OwnerProof) => void;
  onError: (message: string | null) => void;
  siteKey?: string | null;
}) {
  const t = useT();
  if (account.has_password)
    return (
      <AccountField id={`proof-${purpose}`} label={t('security.currentPassword')}>
        <PasswordInput
          id={`proof-${purpose}`}
          className="ui-input w-full"
          autoComplete="current-password"
          required
          maxLength={1024}
          value={proof.password ?? ''}
          onChange={(e) => onProof({ password: e.target.value })}
        />
      </AccountField>
    );
  if (account.phone)
    return (
      <PhoneCodeFields
        purpose={purpose}
        phone={account.phone}
        fixedPhone={account.phone}
        code={proof.phone_code ?? ''}
        onPhone={() => undefined}
        onCode={(code) => onProof({ phone_code: code })}
        onError={onError}
        siteKey={siteKey}
      />
    );
  // Signed in only with the provider: having signed in recently is the proof.
  if (account.provider_linked) return null;
  return <p className="text-sm text-secondary">{t('security.noProof')}</p>;
}

/**
 * A form's request: busy while out, and its failure described by `describe`.
 * One at a time: a second submit while one is out sends nothing.
 */
export function useAction(describe: (cause: unknown) => string = getErrorMessage) {
  const [failed, setFailed] = useState<{ error: string | null; code: string | null }>({
    error: null,
    code: null,
  });
  const [busy, setBusy] = useState(false);
  // Set at once, where `busy` waits for the next render: two quick submits see it.
  const out = useRef(false);
  // An error the form finds itself has no refusal type.
  const setError = (error: string | null) => setFailed({ error, code: null });
  async function run(action: () => Promise<void>) {
    if (out.current) return;
    out.current = true;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (cause) {
      // The refusal's type, for a form that offers a way past it.
      setFailed({ error: describe(cause), code: cause instanceof APIError ? cause.code : null });
    } finally {
      out.current = false;
      setBusy(false);
    }
  }
  return { error: failed.error, code: failed.code, setError, busy, run };
}

/**
 * A form's error. When the server wants a recent sign-in as the proof (an
 * account that signs in only with its provider), the way to sign in again.
 */
export function ActionError({
  error,
  code,
  provider,
}: {
  error: string | null;
  code: string | null;
  provider: SignInProvider | null | undefined;
}) {
  if (!error) return null;
  return (
    <>
      <AccountNotice error>{error}</AccountNotice>
      {code === 'proof_required' && provider && <ProviderSignInAgain name={provider.name} />}
    </>
  );
}
