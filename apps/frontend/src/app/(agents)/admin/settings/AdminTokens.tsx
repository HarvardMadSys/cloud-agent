'use client';

// The named tokens automation calls the admin API with. Revoked and expired ones stay listed, so
// the Audit log's names can always be looked up here.

import { StatusText } from '@/components/ui/StatusText';
import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import {
  revokeAdminToken,
  type AdminToken,
  type AdminTokenList,
  type CreatedAdminToken,
} from '@/lib/api/adminTokens';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { SECTION_HEADING } from '@/components/ui/Section';
import { Fact, Facts } from '@/components/ui/Facts';

import { useAgainAfterChange } from '../adminKept';
import { adminUserHref } from '../adminLinks';
import { adminTokens } from '../reads/settings';
import { FINE_PRINT } from '../console';
import { ago, accessDenied, dateTime } from '../shared';
import {
  AdminTokenSecretDialog,
  CreateAdminTokenDialog,
  RevokeAdminTokenDialog,
} from './AdminTokenDialogs';
import { day, scopeLabel, stateBadge, stateNote } from './adminTokenText';
import { LearnMore } from './SettingHelp';
import { useVisited } from './useVisited';

/** Where settings search sends its reader: the section's heading. */
export const ADMIN_TOKENS_TARGET = 'admin-tokens-setting-list';

function useAdminTokens(onAccessDenied?: (cause: unknown) => void) {
  const account = useSignedInAccount();
  // What the last visit read, until it is read again.
  const [list, setList] = useState<AdminTokenList | null>(() => adminTokens.last(account));
  const [error, setError] = useState<string | null>(null);
  const mounted = useMountedRef();
  /** Raised by a change made here, which a read sent before it may not have. */
  const changes = useRef(0);
  const load = useCallback(async () => {
    const before = changes.current;
    const current = () => mounted.current && before === changes.current;
    try {
      const answer = await adminTokens.read(account);
      if (!current()) return;
      setList(answer);
      setError(null);
    } catch (cause) {
      if (!current()) return;
      if (accessDenied(cause)) onAccessDenied?.(cause);
      setError(getErrorMessage(cause));
    }
  }, [account, mounted, onAccessDenied]);
  useEffect(() => {
    void load();
  }, [load]);
  useAgainAfterChange(() => void load());
  const put = useCallback(
    (token: AdminToken) => {
      changes.current += 1;
      setList((current) => {
        if (!current) return current;
        const listed = current.tokens.some((item) => item.id === token.id);
        return {
          ...current,
          tokens: listed
            ? current.tokens.map((item) => (item.id === token.id ? token : item))
            : [token, ...current.tokens],
        };
      });
      // The list on screen may be one kept from before, and the read behind it no longer counts.
      void load();
    },
    [load],
  );
  return { list, error, load, put };
}

function Owner({ token }: { token: AdminToken }) {
  return (
    <Link
      href={adminUserHref(token.owner.account_id)}
      title={token.owner.account_id}
      className="underline decoration-border underline-offset-2 hover:decoration-current"
    >
      {token.owner.label || 'Unnamed user'}
      {token.owner.deleted ? ', since closed' : ''}
    </Link>
  );
}

function LastUsed({ token }: { token: AdminToken }) {
  if (!token.last_used_at) return <>Never</>;
  return (
    <>
      <time dateTime={token.last_used_at} title={dateTime(token.last_used_at)}>
        {ago(token.last_used_at)}
      </time>
      {token.last_used_ip && <span className="text-secondary"> from {token.last_used_ip}</span>}
    </>
  );
}

function TokenCard({ token, onRevoke }: { token: AdminToken; onRevoke: () => void }) {
  const badge = stateBadge(token);
  const note = stateNote(token);
  // A revoked, expired or rotated-out token is refused for good. Revoking the last two frees the
  // name for a new token.
  const live = !['revoked', 'expired', 'key_rotated'].includes(token.state ?? '');
  const revocable = token.state !== 'revoked';
  return (
    <li aria-label={token.name} className="py-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2">
            <span
              className={`break-all font-mono text-sm font-medium ${live ? 'text-foreground' : 'text-secondary'}`}
            >
              {token.name}
            </span>
            <span className="text-xs">
              <StatusText tone={badge.tone}>{badge.label}</StatusText>
            </span>
          </p>
          <p className="mt-1 break-words text-sm text-secondary">{token.purpose}</p>
        </div>
        {revocable && (
          <button
            type="button"
            className="ui-button ui-button-secondary shrink-0 text-status-error"
            aria-label={`Revoke ${token.name}`}
            onClick={onRevoke}
          >
            Revoke
          </button>
        )}
      </div>
      {note && <p className="mt-2 text-xs text-secondary">{note}</p>}
      <Facts look="tiles" className="mt-3">
        <Fact label="Owner">
          <Owner token={token} />
        </Fact>
        <Fact label="Scope">{scopeLabel(token.scope)}</Fact>
        <Fact label="Created">
          <time dateTime={token.created_at} title={dateTime(token.created_at)}>
            {day(token.created_at)}
          </time>
        </Fact>
        <Fact label={token.state === 'expired' ? 'Expired' : 'Expires'}>
          <time dateTime={token.expires_at} title={dateTime(token.expires_at)}>
            {day(token.expires_at)}
          </time>
        </Fact>
        <Fact label="Last used">
          <LastUsed token={token} />
        </Fact>
      </Facts>
    </li>
  );
}

function useRevoke(put: (token: AdminToken) => void) {
  const [target, setTarget] = useState<AdminToken | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const confirm = async () => {
    if (!target) return;
    setBusy(true);
    setError(null);
    try {
      put(await revokeAdminToken(target.id));
      setTarget(null);
    } catch (cause) {
      setError(getErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  };
  const open = (token: AdminToken | null) => {
    setError(null);
    setTarget(token);
  };
  return { target, busy, error, open, confirm };
}

export default function AdminTokensSettings({
  onAccessDenied,
}: {
  onAccessDenied?: (cause: unknown) => void;
}) {
  const { list, error, load, put } = useAdminTokens(onAccessDenied);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<CreatedAdminToken | null>(null);
  const revoke = useRevoke(put);
  const createButton = useRef<HTMLButtonElement>(null);
  return (
    <section aria-labelledby={ADMIN_TOKENS_TARGET}>
      <div className="flex items-center justify-between gap-3">
        <h2
          id={ADMIN_TOKENS_TARGET}
          tabIndex={-1}
          className={`${SECTION_HEADING} focus:outline-none`}
        >
          Tokens
        </h2>
        <button
          ref={createButton}
          type="button"
          className="ui-button ui-button-primary shrink-0"
          disabled={!list}
          onClick={() => setCreating(true)}
        >
          Create token
        </button>
      </div>
      <p className={`mt-1 ${FINE_PRINT}`}>
        A token stops working when it expires, when it is revoked, when its owner is no longer an
        administrator, or when the deployment’s session secret is rotated.{' '}
        <LearnMore guide="local-accounts.md#admin-tokens" about="admin tokens" />
      </p>
      {error && (
        <RetryNotice
          className="mt-4 text-sm"
          message={list ? `${error} The tokens below are from the previous read.` : error}
          label="Retry"
          onRetry={() => void load()}
        />
      )}
      {!list && !error && <LoadingLine className="mt-4 text-sm">Loading…</LoadingLine>}
      {list && list.tokens.length === 0 && (
        <EmptyState className="mt-4 text-sm">No admin tokens yet.</EmptyState>
      )}
      {list && list.tokens.length > 0 && (
        <ul className="mt-4 divide-y divide-border/60 border-t border-border">
          {list.tokens.map((token) => (
            <TokenCard key={token.id} token={token} onRevoke={() => revoke.open(token)} />
          ))}
        </ul>
      )}
      {creating && list && (
        <CreateAdminTokenDialog
          defaultDays={list.default_expiry_days}
          maxDays={list.max_expiry_days}
          returnFocus={createButton}
          onClose={() => setCreating(false)}
          onCreated={(answer) => {
            put(answer.token);
            setCreating(false);
            setCreated(answer);
          }}
        />
      )}
      {created && <AdminTokenSecretDialog created={created} onClose={() => setCreated(null)} />}
      {revoke.target && (
        <RevokeAdminTokenDialog
          token={revoke.target}
          busy={revoke.busy}
          error={revoke.error}
          onClose={() => revoke.open(null)}
          onConfirm={() => void revoke.confirm()}
        />
      )}
    </section>
  );
}

export function AdminTokensPanel({
  selected,
  onAccessDenied,
}: {
  selected: boolean;
  onAccessDenied?: (cause: unknown) => void;
}) {
  const visited = useVisited(selected);
  return (
    <div
      role="tabpanel"
      id="admin-settings-panel-admin-tokens"
      aria-labelledby="admin-settings-tab-admin-tokens"
      hidden={!selected}
      tabIndex={0}
    >
      {visited ? <AdminTokensSettings onAccessDenied={onAccessDenied} /> : null}
    </div>
  );
}
