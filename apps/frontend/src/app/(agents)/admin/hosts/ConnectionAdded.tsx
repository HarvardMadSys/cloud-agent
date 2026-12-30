import type { ComputeConnection } from '@/lib/api/compute';
import { LiveText } from '@/lib/liveClock';

import { AuditActor } from '../audit/AuditActor';
import { ago, Time } from '../shared';

/** The initial and the name of the person are 44px high under a finger. */
const REACH = '[@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:items-center';

/** When an account or a key was saved and who saved it, as far as either was recorded. */
export function ConnectionAdded({ connection }: { connection: ComputeConnection }) {
  const { created_at: when, added_by: who } = connection;
  if (!when && !who) return null;
  return (
    <p className="text-xs text-muted [@media(pointer:coarse)]:flex [@media(pointer:coarse)]:flex-wrap [@media(pointer:coarse)]:items-center [@media(pointer:coarse)]:gap-x-2">
      <span>
        Added
        {when && (
          <>
            {' '}
            <Time value={when}>
              <LiveText read={() => ago(when)} />
            </Time>
          </>
        )}
        {who && ' by'}
      </span>
      {who && (
        <>
          {' '}
          <AuditActor actor={who} currentUserId={null} reach={REACH} />
        </>
      )}
    </p>
  );
}
