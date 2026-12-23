'use client';

// Each dialog is drawn outside the page's English root, so it says it is English itself.

import { useState, type FormEvent, type RefObject } from 'react';

import { About } from '@/components/ui/About';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { CopyButton } from '@/components/ui/CopyButton';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { FormField } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';
import {
  createAdminToken,
  type AdminToken,
  type AdminTokenScope,
  type CreatedAdminToken,
} from '@/lib/api/adminTokens';
import { getErrorMessage } from '@/lib/utils/errors';

import {
  daysLabel,
  day,
  expiryChoices,
  NAME_HINT,
  NAME_RULE,
  OUT_OF_REACH,
  SCOPES,
} from './adminTokenText';
import { ErrorText } from '@/components/ui/ErrorText';
import { Callout } from '@/components/ui/Callout';

const INPUT = 'ui-input w-full';
const SECONDARY = 'ui-button ui-button-secondary';

function expiresOn(days: number, now: number = Date.now()): string {
  return day(new Date(now + days * 86_400_000).toISOString());
}

function ScopeChoice({
  value,
  onChange,
}: {
  value: AdminTokenScope;
  onChange: (scope: AdminTokenScope) => void;
}) {
  return (
    <fieldset className="mt-4">
      <legend className="float-left mr-1 text-sm font-medium text-foreground">Scope</legend>
      <About name="Scope">{OUT_OF_REACH}</About>
      <div className="clear-both space-y-2 pt-2">
        {SCOPES.map((scope) => (
          <label
            key={scope.value}
            className="flex cursor-pointer gap-3 rounded-xl border border-border p-3 has-[:checked]:border-accent"
          >
            <input
              type="radio"
              name="admin-token-scope"
              value={scope.value}
              checked={value === scope.value}
              onChange={() => onChange(scope.value)}
              className="mt-1"
            />
            <span className="min-w-0 text-sm">
              <span className="font-medium text-foreground">{scope.label}</span>
              <span className="mt-0.5 block leading-5 text-secondary">{scope.description}</span>
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function CreateAdminTokenDialog({
  defaultDays,
  maxDays,
  returnFocus,
  onClose,
  onCreated,
}: {
  defaultDays: number;
  maxDays: number;
  returnFocus: RefObject<HTMLElement>;
  onClose: () => void;
  onCreated: (created: CreatedAdminToken) => void;
}) {
  const [name, setName] = useState('');
  const [purpose, setPurpose] = useState('');
  const [scope, setScope] = useState<AdminTokenScope>('read');
  const [days, setDays] = useState(defaultDays);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const nameInvalid = name !== '' && !NAME_RULE.test(name);
  const ready = NAME_RULE.test(name) && purpose.trim() !== '';

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!ready || busy) return;
    setBusy(true);
    setError(null);
    try {
      onCreated(
        await createAdminToken({ name, purpose: purpose.trim(), scope, expires_in_days: days }),
      );
    } catch (cause) {
      setError(getErrorMessage(cause));
      setBusy(false);
    }
  }

  return (
    <DialogFrame
      size="lg"
      lang="en"
      closeLabel="Close"
      title="Create admin token"
      busy={busy}
      initialFocus="#admin-token-name"
      returnFocus={returnFocus}
      onClose={onClose}
      onSubmit={(event) => void submit(event)}
      noValidate
      // The scope and the expiry are choices too, and a press outside would drop them.
      closeOnScrim={false}
      footer={
        <>
          <button type="button" className={SECONDARY} disabled={busy} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="ui-button ui-button-primary" disabled={!ready || busy}>
            {busy ? 'Creating…' : 'Create token'}
          </button>
        </>
      }
    >
      <FormField
        label="Name"
        hint={nameInvalid ? undefined : NAME_HINT}
        error={nameInvalid ? NAME_HINT : undefined}
      >
        <input
          id="admin-token-name"
          className={`${INPUT} font-mono`}
          value={name}
          maxLength={64}
          autoComplete="off"
          spellCheck={false}
          onChange={(event) => setName(event.target.value)}
        />
      </FormField>
      <FormField label="Purpose" className="mt-4">
        <textarea
          id="admin-token-purpose"
          className={`${INPUT} min-h-20`}
          value={purpose}
          maxLength={500}
          rows={2}
          placeholder="What will use it, and why"
          onChange={(event) => setPurpose(event.target.value)}
        />
      </FormField>
      <ScopeChoice value={scope} onChange={setScope} />
      <FormField label="Expires after" hint={`On ${expiresOn(days)}.`} className="mt-4">
        <Select
          id="admin-token-expiry"
          className={INPUT}
          value={String(days)}
          onValueChange={(value) => setDays(Number(value))}
          options={expiryChoices(defaultDays, maxDays).map((choice) => ({
            value: String(choice),
            label: daysLabel(choice),
          }))}
        />
      </FormField>
      {error && (
        <ErrorText role="alert" className="mt-4 text-sm">
          {error}
        </ErrorText>
      )}
    </DialogFrame>
  );
}

export function AdminTokenSecretDialog({
  created,
  onClose,
}: {
  created: CreatedAdminToken;
  onClose: () => void;
}) {
  const [failed, setFailed] = useState(false);
  return (
    <DialogFrame
      size="lg"
      lang="en"
      closeLabel="Close"
      // It is shown once, so a stray press must not take it away.
      closeOnScrim={false}
      title={`Copy ${created.token.name} now`}
      description={
        <>
          Anyone who has this token can call the admin API with the {created.token.scope} scope
          until {day(created.token.expires_at)}.
        </>
      }
      initialFocus="[data-copy]"
      onClose={onClose}
      footer={
        <button type="button" className="ui-button ui-button-primary" onClick={onClose}>
          Done
        </button>
      }
    >
      <Callout as="p" role="note" className="text-sm leading-6">
        This is the only time it is shown. If it is lost, revoke it and create another.
      </Callout>
      <div className="mt-4 flex min-w-0 items-start gap-2">
        <code
          aria-label={`Admin token ${created.token.name}`}
          className="min-w-0 flex-1 select-all break-all rounded-lg bg-surface-muted px-3 py-2 font-mono text-xs text-foreground"
        >
          {created.secret}
        </code>
        <CopyButton
          text={created.secret}
          label="Copy"
          copiedLabel="Copied"
          onCopy={(copied) => setFailed(!copied)}
          data-copy=""
        />
      </div>
      {failed && (
        <ErrorText role="alert" className="mt-2 text-xs">
          Could not copy. Select the token and copy it.
        </ErrorText>
      )}
    </DialogFrame>
  );
}

function revokeDescription(token: AdminToken): string {
  return token.state === 'expired' || token.state === 'key_rotated'
    ? 'Its requests are refused already. Revoking it frees its name for a new token.'
    : 'Its next request is refused, and it cannot be used again.';
}

export function RevokeAdminTokenDialog({
  token,
  busy,
  error,
  onClose,
  onConfirm,
}: {
  token: AdminToken;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onConfirm: () => void;
}) {
  return (
    <ConfirmDialog
      danger
      lang="en"
      title={`Revoke ${token.name}?`}
      cancelLabel="Cancel"
      confirmLabel={busy ? 'Revoking…' : 'Revoke token'}
      busy={busy}
      error={error}
      onCancel={onClose}
      onConfirm={onConfirm}
    >
      {revokeDescription(token)}
    </ConfirmDialog>
  );
}
