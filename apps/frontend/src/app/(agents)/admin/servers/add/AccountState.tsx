import { Button } from '@/components/ui/Button';
import type { ComputeConnection } from '@/lib/api/compute';

import { ConnectionState } from '../../settings/servers/ConnectionState';
import type { ServerConnections } from './useServerChoices';

/** Why the chosen account cannot be used yet, where that is so, with what to do about it. */
export function AccountState({
  account,
  connections: { checking, refusals, check },
  onEdit,
}: {
  account: ComputeConnection;
  connections: ServerConnections;
  onEdit: (account: ComputeConnection) => void;
}) {
  const waits = checking.has(account.id);
  const refused = account.status === 'rejected' || refusals[account.id] !== undefined;
  if (account.status === 'verified' && !waits && !refused && !account.blocked_reasons.length)
    return null;
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 pb-3.5 text-sm">
      <div className="min-w-0 flex-[1_1_12rem]">
        <ConnectionState connection={account} checking={checking} refusals={refusals} />
      </div>
      <span className="flex items-center gap-2">
        <Button size="sm" look="ghost" held={waits} onClick={() => onEdit(account)}>
          Edit
        </Button>
        <Button size="sm" busy={waits} onClick={() => check(account)}>
          {refused ? 'Check again' : 'Check'}
        </Button>
      </span>
    </div>
  );
}
