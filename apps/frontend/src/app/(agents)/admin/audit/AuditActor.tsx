import type { AdminAuditActor } from '@/lib/api/admin';

import { AccountName } from '../accountNames';
import { describeActor } from './actors';

const TONE: Record<string, string> = {
  alert: 'font-medium text-status-error',
  quiet: 'text-muted',
};

export function TokenOwner({
  actor,
  currentUserId,
  reach,
}: {
  actor: AdminAuditActor;
  currentUserId: string | null | undefined;
  reach?: string;
}) {
  const described = describeActor(actor, currentUserId);
  const id = described.owner?.id;
  if (!id) return <>{described.owner?.name ?? 'an account'}</>;
  return (
    <AccountName
      id={id}
      recorded={actor.actor_label}
      deleted={actor.actor_deleted}
      erased={actor.actor_erased}
      label={currentUserId && id === currentUserId ? 'you' : undefined}
      reach={reach}
    />
  );
}

/**
 * With `lines`, a second line says whose a named admin token is, and that no person is attached to
 * the shared recovery token.
 */
export function AuditActor({
  actor,
  currentUserId,
  lines = false,
  withContact,
  stacked = false,
  reach,
  className = '',
}: {
  actor: AdminAuditActor;
  currentUserId: string | null | undefined;
  lines?: boolean;
  /** This, `stacked` and `reach`: see `AccountName`. */
  withContact?: boolean;
  stacked?: boolean;
  reach?: string;
  className?: string;
}) {
  const id = actor.actor_account_id;
  if ((actor.actor_type === 'admin' || actor.actor_type === 'user') && id) {
    return (
      <AccountName
        id={id}
        recorded={actor.actor_label}
        deleted={actor.actor_deleted}
        erased={actor.actor_erased}
        label={currentUserId && id === currentUserId ? 'You' : undefined}
        withContact={withContact}
        stacked={stacked}
        reach={reach}
        className={className}
      />
    );
  }
  const described = describeActor(actor, currentUserId);
  const tone = described.tone ? TONE[described.tone] : '';
  if (!lines || (described.token === undefined && described.warning === undefined)) {
    return (
      <span title={described.title} className={`truncate ${tone} ${className}`}>
        {described.label}
      </span>
    );
  }
  return (
    <span title={described.title} className={`min-w-0 break-words ${tone} ${className}`}>
      <span className="block">{described.token ?? described.label}</span>
      {described.token !== undefined && (
        <span className="mt-0.5 block text-xs leading-4 text-muted">
          <span className="sr-only"> · </span>
          Admin token, owned by{' '}
          <TokenOwner actor={actor} currentUserId={currentUserId} reach={reach} />
        </span>
      )}
      {described.warning && (
        <span className="mt-0.5 block text-xs font-normal leading-4">
          <span className="sr-only"> · </span>
          {described.warning}
        </span>
      )}
    </span>
  );
}
