'use client';

import Link from 'next/link';

import { fullDay } from '@/components/features/admin/dates';
import { Button, buttonClass } from '@/components/ui/Button';
import { Drawer } from '@/components/ui/Drawer';
import { Fact, Facts } from '@/components/ui/Facts';
import { StatusText } from '@/components/ui/StatusText';
import type { AdminToken } from '@/lib/api/adminTokens';

import { adminUserHref } from '../adminLinks';
import { auditHref } from '../audit/filters';
import { ago, Time } from '../shared';
import { scopeLabel, scopeReach, stateBadge, stateNote } from './adminTokenText';

/** What the token did: the audit log names it by its id, which no other actor contains. */
export const tokenAuditHref = (token: AdminToken) => auditHref({ actor: `token:${token.id}` });

export function Owner({ token }: { token: AdminToken }) {
  return (
    <Link
      href={adminUserHref(token.owner.account_id)}
      prefetch={false}
      title={token.owner.account_id}
      className="ui-focus-ring rounded-sm underline decoration-border underline-offset-2 hover:decoration-current"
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
      <Time value={token.last_used_at}>{ago(token.last_used_at)}</Time>
      {token.last_used_ip && <span className="text-secondary"> from {token.last_used_ip}</span>}
    </>
  );
}

export function AdminTokenDrawer({
  token,
  onRevoke,
  onClose,
}: {
  token: AdminToken;
  onRevoke: () => void;
  onClose: () => void;
}) {
  const badge = stateBadge(token);
  const note = stateNote(token);
  return (
    <Drawer
      lang="en"
      title={token.name}
      description={token.purpose}
      onClose={onClose}
      footer={
        <>
          <Link href={tokenAuditHref(token)} prefetch={false} className={buttonClass('secondary')}>
            Show in audit log
          </Link>
          {token.state !== 'revoked' && (
            <Button className="text-status-error" onClick={onRevoke}>
              Revoke
            </Button>
          )}
        </>
      }
    >
      <p className="text-sm leading-5">
        <StatusText tone={badge.tone}>{badge.label}</StatusText>
      </p>
      {note && <p className="mt-1 text-sm leading-5 text-secondary">{note}</p>}
      <Facts label="About this token" className="mt-3">
        <Fact label="Can">
          {scopeLabel(token.scope)}
          <span className="block text-secondary">{scopeReach(token.scope)}</span>
        </Fact>
        <Fact label="Owner">
          <Owner token={token} />
        </Fact>
        <Fact label="Last used">
          <LastUsed token={token} />
        </Fact>
        <Fact label="Created">
          <Time value={token.created_at}>{fullDay(new Date(token.created_at))}</Time>
        </Fact>
        <Fact label={token.state === 'expired' ? 'Expired' : 'Expires'}>
          <Time value={token.expires_at}>{fullDay(new Date(token.expires_at))}</Time>
        </Fact>
      </Facts>
    </Drawer>
  );
}
