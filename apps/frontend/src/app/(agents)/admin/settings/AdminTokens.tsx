'use client';

// The named tokens automation calls the admin API with. Revoked and expired ones stay listed, so
// the Audit log's names can always be looked up here.

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

import {
  listAdminTokens,
  revokeAdminToken,
  type AdminToken,
  type AdminTokenList,
  type CreatedAdminToken,
} from '@/lib/api/adminTokens';
import { getErrorMessage } from '@/lib/utils/errors';

import { adminUserHref } from '../adminLinks';
import { FINE_PRINT, SECTION_HEADING, Status } from '../console';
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
  const [list, setList] = useState<AdminTokenList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const answer = await listAdminTokens(signal);
        if (signal?.aborted) return;
        setList(answer);
        setError(null);
      } catch (cause) {
        if (signal?.aborted) return;
        if (accessDenied(cause)) onAccessDenied?.(cause);
        setError(getErrorMessage(cause));
      }
    },
    [onAccessDenied],
  );
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);
  const put = useCallback((token: AdminToken) => {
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
  }, []);
  return { list, error, load, put };
}

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-secondary">{term}</dt>
      <dd className="mt-0.5 break-words text-sm text-foreground">{children}</dd>
    </div>
  );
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
              <Status tone={badge.tone}>{badge.label}</Status>
            </span>
          </p>
          <p className="mt-1 break-words text-sm text-secondary">{token.purpose}</p>
        </div>
        {revocable && (
          <button
            type="button"
            className="ui-button ui-button-secondary min-h-11 shrink-0 text-status-error"
            aria-label={`Revoke ${token.name}`}
            onClick={onRevoke}
          >
            Revoke
          </button>
        )}
      </div>
      {note && <p className="mt-2 text-xs text-secondary">{note}</p>}
      <dl className="mt-3 grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-x-4 gap-y-2">
        <Fact term="Owner">
          <Owner token={token} />
        </Fact>
        <Fact term="Scope">{scopeLabel(token.scope)}</Fact>
        <Fact term="Created">
          <time dateTime={token.created_at} title={dateTime(token.created_at)}>
            {day(token.created_at)}
          </time>
        </Fact>
        <Fact term={token.state === 'expired' ? 'Expired' : 'Expires'}>
          <time dateTime={token.expires_at} title={dateTime(token.expires_at)}>
            {day(token.expires_at)}
          </time>
        </Fact>
        <Fact term="Last used">
          <LastUsed token={token} />
        </Fact>
      </dl>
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
          className="ui-button ui-button-primary min-h-11 shrink-0"
          disabled={!list}
          onClick={() => setCreating(true)}
        >
          Create token
        </button>
      </div>
      <p className={`mt-1 ${FINE_PRINT}`}>
        A token stops working when it expires, when it is revoked, when its owner is no longer an
        administrator, or when the deployment&apos;s session secret is rotated.{' '}
        <LearnMore guide="local-accounts.md#admin-tokens" about="admin tokens" />
      </p>
      {error && (
        <div role="alert" className="mt-4 flex flex-wrap items-center gap-3 text-sm">
          <span className="text-status-error">{error}</span>
          {!list && (
            <button
              type="button"
              className="ui-button ui-button-secondary min-h-11"
              onClick={() => void load()}
            >
              Retry
            </button>
          )}
        </div>
      )}
      {!list && !error && (
        <p role="status" className="mt-4 text-sm text-muted">
          Loading…
        </p>
      )}
      {list && list.tokens.length === 0 && (
        <p className="mt-4 text-sm text-secondary">No admin tokens yet.</p>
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
