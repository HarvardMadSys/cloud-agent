'use client';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountIdentity, AuthOptions, SignInProvider } from '@/lib/api/accounts';
import type { OwnerProof } from '@/lib/api/accountSelf';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { StatusLine } from '@/components/ui/ErrorText';
import { SettingsRow } from '@/components/features/settings/layout';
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

export interface RowProps {
  account: AccountIdentity;
  options: AuthOptions | null;
  onChanged: () => void;
}

function RowNotice({ error = false, children }: { error?: boolean; children: ReactNode }) {
  return (
    <StatusLine
      error={error}
      className="max-w-lg text-pretty text-[13px] leading-5"
      quietClassName="text-secondary"
    >
      {children}
    </StatusLine>
  );
}

/**
 * One labelled row. With `form`, its action opens that form under the row; the form's Cancel or
 * Esc closes it, and focus returns to the action.
 */
export function AccountRow({
  label,
  value,
  description,
  action,
  actionName,
  danger = false,
  initialNotice,
  form,
}: {
  /** Left out where the section's own heading already says it. */
  label?: string;
  value?: ReactNode;
  description?: ReactNode;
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
  const formOpen = Boolean(form && open);
  return (
    <SettingsRow
      title={label}
      description={description}
      details={
        notice || formOpen ? (
          <>
            {notice && <RowNotice>{notice}</RowNotice>}
            {form && open && (
              <div ref={panel} role="group" aria-label={actionName} className="max-w-md">
                {form({ onDone: close, onCancel: () => close(null) })}
              </div>
            )}
          </>
        ) : null
      }
    >
      {value ? (
        <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1 break-words text-[13px] leading-5 text-secondary">
          {value}
        </div>
      ) : null}
      {form && action && !open && (
        <button
          ref={button}
          type="button"
          aria-label={actionName}
          className={`ui-button min-h-8 shrink-0 ${danger ? 'ui-button-danger' : 'ui-button-secondary'}`}
          onClick={() => {
            setNotice(null);
            setOpen(true);
          }}
        >
          {action}
        </button>
      )}
    </SettingsRow>
  );
}

/**
 * While a request is out both buttons are aria-disabled, not disabled, so focus stays in the form.
 */
function FormActions({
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

/** The current password, or a code sent to the account's own verified phone. */
function OwnerProofFields({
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
      <FormField label={t('security.currentPassword')}>
        <PasswordInput
          id={`proof-${purpose}`}
          className="ui-input w-full"
          autoComplete="current-password"
          required
          maxLength={1024}
          value={proof.password ?? ''}
          onChange={(e) => onProof({ password: e.target.value })}
        />
      </FormField>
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

/** One request at a time: a second submit while one is out sends nothing. */
function useAction(describe: (cause: unknown) => string) {
  const [failed, setFailed] = useState<{ error: string | null; code: string | null }>({
    error: null,
    code: null,
  });
  const [busy, setBusy] = useState(false);
  // Set at once, where `busy` waits for the next render: two quick submits see it.
  const out = useRef(false);
  const setError = (error: string | null) => setFailed({ error, code: null });
  async function run(action: () => Promise<void>) {
    if (out.current) return;
    out.current = true;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (cause) {
      setFailed({ error: describe(cause), code: cause instanceof APIError ? cause.code : null });
    } finally {
      out.current = false;
      setBusy(false);
    }
  }
  return { error: failed.error, code: failed.code, setError, busy, run };
}

/** A form's error, with the way to sign in again when the server wants that as the proof. */
function ActionError({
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
      <RowNotice error>{error}</RowNotice>
      {code === 'proof_required' && provider && <ProviderSignInAgain name={provider.name} />}
    </>
  );
}

/** A form that changes how the account signs in, with the owner's proof the server asks for. */
export function OwnerForm({
  account,
  options,
  purpose,
  submit,
  disabled,
  danger,
  proofFirst = false,
  check,
  describe = getErrorMessage,
  send,
  onCancel,
  children,
}: {
  account: AccountIdentity;
  options: AuthOptions | null;
  purpose: ProofPurpose;
  submit: string;
  disabled?: boolean;
  danger?: boolean;
  proofFirst?: boolean;
  /** Why the form cannot be sent, asked before `send`. */
  check?: () => string | null;
  describe?: (cause: unknown) => string;
  send: (proof: OwnerProof) => Promise<void>;
  onCancel: () => void;
  children: (setError: (error: string | null) => void) => ReactNode;
}) {
  const { error, code, setError, busy, run } = useAction(describe);
  const [proof, setProof] = useState<OwnerProof>({});
  const fields = children(setError);
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        const problem = check?.();
        if (problem) setError(problem);
        else void run(() => send(proof));
      }}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || busy || isComposingText(event.nativeEvent)) return;
        event.stopPropagation();
        onCancel();
      }}
    >
      <ActionError
        error={error}
        code={code}
        provider={account.provider_linked ? options?.sign_in_provider : null}
      />
      {proofFirst ? null : fields}
      <OwnerProofFields
        account={account}
        purpose={purpose}
        proof={proof}
        onProof={setProof}
        onError={setError}
        siteKey={options?.turnstile_site_key}
      />
      {proofFirst ? fields : null}
      <FormActions
        submit={submit}
        busy={busy}
        disabled={disabled}
        danger={danger}
        onCancel={onCancel}
      />
    </form>
  );
}
