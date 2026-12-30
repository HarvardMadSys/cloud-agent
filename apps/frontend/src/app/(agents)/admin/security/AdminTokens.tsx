'use client';

// The named tokens automation calls the admin API with. Revoked and expired ones stay listed, so
// the Audit log's names can always be looked up here.

import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { LearnMore } from '@/components/features/admin/LearnMore';
import { ListArea } from '@/components/features/admin/list/ListHead';
import {
  ListTable,
  RowLine,
  RowName,
  type ListColumn,
} from '@/components/features/admin/list/ListTable';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Button } from '@/components/ui/Button';
import { RowMenu, type RowMenuItem } from '@/components/ui/RowMenu';
import { Section } from '@/components/ui/Section';
import {
  revokeAdminToken,
  type AdminToken,
  type AdminTokenList,
  type CreatedAdminToken,
} from '@/lib/api/adminTokens';
import { useAction } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAgainAfterChange } from '../adminKept';
import { ReadNotice } from '../ReadNotice';
import { adminTokens } from '../reads/security';
import { accessDenied, ago, Time } from '../shared';
import {
  AdminTokenSecretDialog,
  CreateAdminTokenDialog,
  RevokeAdminTokenDialog,
} from './AdminTokenDialogs';
import { AdminTokenDrawer, Owner, tokenAuditHref } from './AdminTokenDrawer';
import { expiryWords, isOver, scopeLabel, stateBadge } from './adminTokenText';

/** Where the search in Settings sends its reader. */
export const ADMIN_TOKENS_ID = 'admin-tokens';

export function useAdminTokens(onAccessDenied: () => void) {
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
      if (accessDenied(cause)) {
        onAccessDenied();
        return;
      }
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

function useRevoke(put: (token: AdminToken) => void) {
  const [target, setTarget] = useState<AdminToken | null>(null);
  const { busy, error, run, clear } = useAction();
  const confirm = (token: AdminToken) =>
    run(async () => {
      put(await revokeAdminToken(token.id));
      setTarget(null);
    });
  const open = useCallback(
    (token: AdminToken | null) => {
      clear();
      setTarget(token);
    },
    [clear],
  );
  return { target, busy, error, open, confirm };
}

/** What a token's state says beyond when it ends. */
function stateLine(token: AdminToken): string | null {
  return token.state === 'owner_not_admin' || token.state === null ? stateBadge(token).label : null;
}

function columnsOf(
  onOpen: (id: string) => void,
  onRevoke: (token: AdminToken) => void,
  onAudit: (token: AdminToken) => void,
): ListColumn<AdminToken>[] {
  const audit = (token: AdminToken): RowMenuItem => ({
    label: 'Show in audit log',
    onSelect: () => onAudit(token),
  });
  const revoke = (token: AdminToken): RowMenuItem => ({
    label: 'Revoke',
    onSelect: () => onRevoke(token),
    destructive: true,
    separated: true,
  });
  return [
    {
      key: 'name',
      label: 'Name',
      cell: (token) => {
        const line = stateLine(token);
        return (
          <>
            <RowName onOpen={() => onOpen(token.id)}>{token.name}</RowName>
            {line && <RowLine className="!text-status-warning">{line}</RowLine>}
          </>
        );
      },
    },
    {
      key: 'can',
      label: 'Can',
      folds: 'phone',
      width: 'w-[14%]',
      cell: (token) => scopeLabel(token.scope),
    },
    {
      key: 'owner',
      label: 'Owner',
      folds: 'phone',
      width: 'w-[20%]',
      cell: (token) => <Owner token={token} />,
    },
    {
      key: 'used',
      label: 'Last used',
      folds: 'phone',
      width: 'w-[18%]',
      cell: ({ last_used_at: at }) =>
        at ? <Time value={at}>{ago(at)}</Time> : <span className="text-muted">Never</span>,
    },
    {
      key: 'expires',
      label: 'Expires',
      width: 'w-[16%] list-phone:w-[36%]',
      end: true,
      cell: (token) => (
        <span className={isOver(token) ? 'text-muted' : ''}>
          <Time value={token.expires_at}>{expiryWords(token)}</Time>
        </span>
      ),
    },
    {
      key: 'actions',
      label: 'Actions',
      labelHidden: true,
      width: 'w-14',
      end: true,
      cell: (token) => (
        // The button is taller than a line, and does not make the row so.
        <span className="-my-1.5 inline-flex align-middle [@media(pointer:coarse)]:-my-3">
          <RowMenu
            label={`Actions for ${token.name}`}
            items={token.state === 'revoked' ? [audit(token)] : [audit(token), revoke(token)]}
          />
        </span>
      ),
    },
  ];
}

const ABOUT = (
  <>
    <p>
      For automation that calls the admin API. A token belongs to an administrator, and the Audit
      log names both. It stops working when it expires or is revoked, when its owner is no longer an
      administrator, or when the deployment’s session secret is rotated.{' '}
      <LearnMore guide="local-accounts.md#admin-tokens" about="admin tokens" />
    </p>
    <p>
      <code>ADMIN_TOKEN</code> is the recovery access. It belongs to no person; each use of it is
      recorded and alerted.
    </p>
  </>
);

const tokenId = (token: AdminToken) => token.id;

export function AdminTokens({ list, error, load, put }: ReturnType<typeof useAdminTokens>) {
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<CreatedAdminToken | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const { open: askRevoke, ...revoke } = useRevoke(put);
  const createButton = useRef<HTMLButtonElement>(null);
  const router = useRouter();
  const columns = useMemo(
    () => columnsOf(setOpen, askRevoke, (token) => router.push(tokenAuditHref(token))),
    [askRevoke, router],
  );
  const shown = list?.tokens.find((token) => token.id === open);
  return (
    <Section
      frameId={ADMIN_TOKENS_ID}
      title="Admin tokens"
      about={ABOUT}
      actions={
        <Button
          ref={createButton}
          size="sm"
          className="[@media(pointer:fine)]:min-h-7"
          disabled={!list}
          onClick={() => setCreating(true)}
        >
          Create token
        </Button>
      }
    >
      <ReadNotice
        error={error}
        stale={list !== null}
        what="tokens"
        label="Retry the tokens"
        onRetry={() => void load()}
        className="py-2"
      />
      {(list || !error) && (
        <div className="-mt-2">
          <ListArea>
            <ListTable
              name="admin:tokens"
              label="Admin tokens"
              what="tokens"
              columns={columns}
              rows={list?.tokens ?? null}
              rowKey={tokenId}
              loading={!list}
              open={open}
              onWalk={setOpen}
              empty="No admin tokens yet."
            />
          </ListArea>
        </div>
      )}
      {shown && (
        <AdminTokenDrawer
          token={shown}
          onRevoke={() => askRevoke(shown)}
          onClose={() => setOpen(null)}
        />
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
          onClose={() => askRevoke(null)}
          onConfirm={(token) => void revoke.confirm(token)}
        />
      )}
    </Section>
  );
}
