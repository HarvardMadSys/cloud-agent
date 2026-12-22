// Who acted, wherever the console shows an audit record's actor (the Audit
// log, a saved SSH key's "Added by"): an account as every admin page names
// one, anything else in words. A separate module because `page.tsx` may not
// export anything else.

import type { AdminAuditActor } from '@/lib/api/admin';

import { AccountName } from '../accountNames';
import { describeActor } from './describe';

const TONE: Record<string, string> = {
  alert: 'font-medium text-red-600 dark:text-red-400',
  quiet: 'text-muted',
};

/**
 * An administrator or an account acting on itself, by `AccountName`, "You"
 * for the viewer; access that belongs to no account (marked), automation and
 * the rest as `describeActor` words them.
 */
export function AuditActor({
  actor,
  currentUserId,
  className = '',
}: {
  actor: AdminAuditActor;
  currentUserId: string | null | undefined;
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
  return (
    <span
      title={described.title}
      className={`truncate ${described.tone ? TONE[described.tone] : ''} ${className}`}
    >
      {described.label}
    </span>
  );
}
