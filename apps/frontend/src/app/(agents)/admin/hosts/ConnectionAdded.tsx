import type { ComputeConnection } from '@/lib/api/compute';
import { LiveText } from '@/lib/liveClock';

import { AuditActor } from '../audit/AuditActor';
import { ago, Time } from '../shared';

/** When an account or a key was saved and who saved it, as far as either was recorded. */
export function ConnectionAdded({ connection }: { connection: ComputeConnection }) {
  const { created_at: when, added_by: who } = connection;
  if (!when && !who) return null;
  return (
    <p className="text-xs text-muted">
      Added
      {when && (
        <>
          {' '}
          <Time value={when}>
            <LiveText read={() => ago(when)} />
          </Time>
        </>
      )}
      {who && (
        <>
          {' '}
          by <AuditActor actor={who} currentUserId={null} />
        </>
      )}
    </p>
  );
}
