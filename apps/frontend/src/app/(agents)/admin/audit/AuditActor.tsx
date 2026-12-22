// Who acted, wherever the console shows an audit record's actor (the Audit
// log, a saved SSH key's "Added by"): an account as every admin page names
// one, a named admin token with its owner named the same way, anything else in
// words. A separate module because `page.tsx` may not export anything else.

import type { AdminAuditActor } from '@/lib/api/admin';

import { AccountName } from '../accountNames';
import { describeActor } from './describe';

const TONE: Record<string, string> = {
  alert: 'font-medium text-red-600 dark:text-red-400',
  quiet: 'text-muted',
};

/** A named admin token's owner, by `AccountName`, "you" for the viewer. */
export function TokenOwner({
  actor,
  currentUserId,
}: {
  actor: AdminAuditActor;
  currentUserId: string | null | undefined;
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
    />
  );
}

/**
 * An administrator or an account acting on itself, by `AccountName`, "You"
 * for the viewer; access that belongs to no account (marked), automation and
 * the rest as `describeActor` words them. In the Audit log's own column
 * (`lines`), a named admin token takes a line each for what it is, its name
 * and its owner, and the shared recovery token carries its warning.
 */
export function AuditActor({
  actor,
  currentUserId,
  lines = false,
  className = '',
}: {
  actor: AdminAuditActor;
  currentUserId: string | null | undefined;
  lines?: boolean;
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
      {described.token === undefined ? (
        described.label
      ) : (
        <>
          Admin token<span className="sr-only"> · </span>
          <span className="block break-all font-medium text-foreground">{described.token}</span>
          <span className="block text-xs font-normal text-secondary">
            <span className="sr-only"> · </span>
            owned by <TokenOwner actor={actor} currentUserId={currentUserId} />
          </span>
        </>
      )}
      {described.warning && (
        <span className="mt-1 block w-fit rounded bg-red-50 px-1.5 py-0.5 text-xs font-medium text-red-700 dark:bg-red-500/10 dark:text-red-300">
          <span className="sr-only"> · </span>
          {described.warning}
        </span>
      )}
    </span>
  );
}
