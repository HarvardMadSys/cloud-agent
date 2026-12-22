'use client';

// The three dialogs of Admin → Settings → Admin tokens: create a token, show
// its secret the one time it can be shown, and confirm revoking one. Each is
// portaled outside the page's English root, so each says it is English.

import { useId, useRef, useState, type FormEvent, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';

import { Select } from '@/components/ui/Select';
import { useModalDialog } from '@/components/ui/useModalDialog';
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
import { ExitGhost } from '@/lib/exitGhost';

const INPUT = 'ui-input mt-1 block min-h-11 w-full rounded-lg';
const SECONDARY = 'ui-button ui-button-secondary min-h-11';

function Dialog({
  title,
  description,
  busy = false,
  initialFocus,
  returnFocus,
  onClose,
  children,
}: {
  title: string;
  description: ReactNode;
  busy?: boolean;
  initialFocus: string;
  returnFocus?: RefObject<HTMLElement>;
  onClose: () => void;
  children: ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  useModalDialog(panel, { busy, onClose, initialFocus, returnFocus });
  return createPortal(
    <div
      lang="en"
      className="ui-scrim fixed inset-0 z-[100] flex items-center justify-center bg-black/35 p-4 backdrop-blur-[2px]"
    >
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-description`}
        className="ui-dialog-panel ui-card max-h-[calc(100dvh-2rem)] w-full max-w-lg overflow-y-auto rounded-2xl p-5 shadow-2xl sm:p-6"
      >
        <h2 id={`${id}-title`} className="text-lg font-semibold tracking-tight text-foreground">
          {title}
        </h2>
        <div id={`${id}-description`} className="mt-2 text-sm leading-6 text-secondary">
          {description}
        </div>
        {children}
      </div>
      <ExitGhost />
    </div>,
    document.body,
  );
}

/** The day a token made now with `days` of life expires, in UTC. */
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
      <legend className="text-sm font-medium text-foreground">Scope</legend>
      <div className="mt-2 space-y-2">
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
              className="ui-focus-ring mt-1 h-4 w-4 accent-accent"
            />
            <span className="min-w-0 text-sm">
              <span className="font-medium text-foreground">{scope.label}</span>
              <span className="mt-0.5 block leading-5 text-secondary">{scope.description}</span>
            </span>
          </label>
        ))}
      </div>
      <p className="mt-2 text-xs leading-5 text-secondary">{OUT_OF_REACH}</p>
    </fieldset>
  );
}

/**
 * A new token: its name, what it is for, its scope and how long it lives. The
 * administrator signed in owns it. On success the caller shows its secret.
 */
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
    <Dialog
      title="Create admin token"
      description="For automation that calls the admin API. You will own it, and the Audit log names it with you."
      busy={busy}
      initialFocus="#admin-token-name"
      returnFocus={returnFocus}
      onClose={onClose}
    >
      <form onSubmit={(event) => void submit(event)} noValidate>
        <label
          htmlFor="admin-token-name"
          className="mt-4 block text-sm font-medium text-foreground"
        >
          Name
        </label>
        <input
          id="admin-token-name"
          className={`${INPUT} font-mono`}
          value={name}
          maxLength={64}
          autoComplete="off"
          spellCheck={false}
          aria-invalid={nameInvalid}
          aria-describedby="admin-token-name-hint"
          onChange={(event) => setName(event.target.value)}
        />
        <p
          id="admin-token-name-hint"
          className={`mt-1 text-xs leading-5 ${nameInvalid ? 'text-status-error' : 'text-secondary'}`}
        >
          {NAME_HINT}
        </p>
        <label
          htmlFor="admin-token-purpose"
          className="mt-4 block text-sm font-medium text-foreground"
        >
          Purpose
        </label>
        <textarea
          id="admin-token-purpose"
          className={`${INPUT} min-h-20 py-2`}
          value={purpose}
          maxLength={500}
          rows={2}
          placeholder="What will use it, and why"
          onChange={(event) => setPurpose(event.target.value)}
        />
        <ScopeChoice value={scope} onChange={setScope} />
        <label
          htmlFor="admin-token-expiry"
          className="mt-4 block text-sm font-medium text-foreground"
        >
          Expires after
        </label>
        <Select
          id="admin-token-expiry"
          className={INPUT}
          value={String(days)}
          aria-describedby="admin-token-expiry-hint"
          onValueChange={(value) => setDays(Number(value))}
          options={expiryChoices(defaultDays, maxDays).map((choice) => ({
            value: String(choice),
            label: daysLabel(choice),
          }))}
        />
        <p id="admin-token-expiry-hint" className="mt-1 text-xs text-secondary">
          On {expiresOn(days)}. The longest is {daysLabel(maxDays)}.
        </p>
        {error && (
          <p role="alert" className="mt-4 text-sm text-status-error">
            {error}
          </p>
        )}
        <div className="mt-6 flex flex-wrap justify-end gap-2">
          <button type="button" className={SECONDARY} disabled={busy} onClick={onClose}>
            Cancel
          </button>
          <button
            type="submit"
            className="ui-button ui-button-primary min-h-11"
            disabled={!ready || busy}
          >
            {busy ? 'Creating…' : 'Create token'}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

/** The new token's secret, shown this once, with a way to copy it. */
export function AdminTokenSecretDialog({
  created,
  onClose,
}: {
  created: CreatedAdminToken;
  onClose: () => void;
}) {
  const [copied, setCopied] = useState<boolean | 'failed'>(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(created.secret);
      setCopied(true);
    } catch {
      // No clipboard on a page served over plain HTTP, or the browser refused.
      setCopied('failed');
    }
  };
  return (
    <Dialog
      title={`Copy ${created.token.name} now`}
      description={
        <>
          Anyone who has this token can call the admin API with the {created.token.scope} scope
          until it expires on {day(created.token.expires_at)} or is revoked. Store it where your
          automation reads secrets.
        </>
      }
      initialFocus="[data-copy]"
      onClose={onClose}
    >
      <p
        role="note"
        className="mt-4 rounded-xl border border-status-warning/40 bg-status-warning/10 px-3 py-2 text-sm leading-6 text-foreground"
      >
        This is the only time it is shown. The server keeps only a hash of it, so it cannot be shown
        again: if it is lost, revoke it and create another.
      </p>
      <div className="mt-4 flex min-w-0 items-start gap-2">
        <code
          aria-label={`Admin token ${created.token.name}`}
          className="min-w-0 flex-1 select-all break-all rounded-lg bg-surface-muted px-3 py-2 font-mono text-xs text-foreground"
        >
          {created.secret}
        </code>
        <button type="button" data-copy className={SECONDARY} onClick={() => void copy()}>
          {copied === true ? 'Copied' : 'Copy'}
        </button>
      </div>
      {copied === 'failed' && (
        <p role="alert" className="mt-2 text-xs text-status-error">
          Could not copy. Select the token and copy it.
        </p>
      )}
      <div className="mt-6 flex justify-end">
        <button type="button" className="ui-button ui-button-primary min-h-11" onClick={onClose}>
          Done
        </button>
      </div>
    </Dialog>
  );
}

/** What revoking `token` does, said in its confirmation. */
function revokeDescription(token: AdminToken): string {
  const listed = 'The token stays listed as revoked.';
  if (token.state === 'expired') {
    return `It has expired, so its requests are refused already. Revoking it frees its name for a new token. ${listed}`;
  }
  if (token.state === 'key_rotated') {
    return `It ended when the session secret was rotated, so its requests are refused already. Revoking it frees its name for a new token. ${listed}`;
  }
  return `Its next request is refused, and it cannot be used again. To give the automation access again, create a new token. ${listed}`;
}

/** Revoke `token`, once the administrator confirms. */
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
    <Dialog
      title={`Revoke ${token.name}?`}
      description={revokeDescription(token)}
      busy={busy}
      initialFocus="[data-cancel]"
      onClose={onClose}
    >
      {error && (
        <p role="alert" className="mt-4 text-sm text-status-error">
          {error}
        </p>
      )}
      <div className="mt-6 flex flex-wrap justify-end gap-2">
        <button type="button" data-cancel className={SECONDARY} disabled={busy} onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className="ui-button min-h-11 bg-status-error text-white hover:opacity-90"
          disabled={busy}
          onClick={onConfirm}
        >
          {busy ? 'Revoking…' : 'Revoke token'}
        </button>
      </div>
    </Dialog>
  );
}
