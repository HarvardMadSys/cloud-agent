import { StatusText } from '@/components/ui/StatusText';
import type { AdminAuditLogEntry } from '@/lib/api/admin';

import { Time } from '../shared';
import { auditOutcome, describeResult, describeStale, STALE_AFTER_HOURS } from './describe';

/** Whether an entry did what it says at once: the list then says nothing more about it. */
export function plainlyDone(entry: AdminAuditLogEntry): boolean {
  return auditOutcome(entry) === 'done' && describeResult(entry) === null;
}

/** What came of an entry. */
export function AuditResult({ entry }: { entry: AdminAuditLogEntry }) {
  const outcome = auditOutcome(entry);
  const result = describeResult(entry);
  const stale = describeStale(entry);
  if (outcome === 'refused' || outcome === 'failed')
    return <StatusText tone="error">{outcome === 'refused' ? 'Refused' : 'Failed'}</StatusText>;
  if (stale)
    return (
      <StatusText tone="warning">
        <span>
          <span
            title={`No update in more than ${STALE_AFTER_HOURS} hours`}
            className="font-semibold"
          >
            Stale
          </span>
          : still in progress, no update for <Time value={stale.since}>{stale.age}</Time>
        </span>
      </StatusText>
    );
  if (result === null) return <>{outcome === 'replayed' ? 'No change' : 'Done'}</>;
  if (entry.result === 'failed') return <StatusText tone="error">{result}</StatusText>;
  if (entry.result === null) return <StatusText tone="info">{result}</StatusText>;
  return <>{result}</>;
}
