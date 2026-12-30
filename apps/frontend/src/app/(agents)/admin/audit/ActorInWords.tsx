import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { AdminAuditActor } from '@/lib/api/admin';

import { useShownName } from '../accountNames';
import { describeActorByName } from './actors';
import { ComingName } from './ComingName';

const TONE: Record<string, string> = { alert: 'font-medium text-status-error', quiet: '' };

/**
 * Who did something, in words alone, where `AuditActor` has no room: the same name, and under the
 * pointer how the account signs in as well.
 */
export function ActorInWords({
  by,
  inLine = false,
  room = '',
  className = '',
}: {
  by: AdminAuditActor;
  /** Within a sentence: "by you". */
  inLine?: boolean;
  /** The width it has from the start where the name is read late, so that nothing moves for it. */
  room?: string;
  className?: string;
}) {
  const person = by.actor_type === 'admin' || by.actor_type === 'user';
  const { names, coming } = useShownName(person ? by.actor_account_id : null);
  const { label, title, tone, own } = describeActorByName(by, useSignedInAccount(), names);
  const kept = person && !own ? room : '';
  return (
    <span title={title} className={`${tone ? TONE[tone] : ''} ${kept} ${className}`}>
      <ComingName coming={coming && !own} className="w-16">
        {own && inLine ? 'you' : label}
      </ComingName>
    </span>
  );
}
