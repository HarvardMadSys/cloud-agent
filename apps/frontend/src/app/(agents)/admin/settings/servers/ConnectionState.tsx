import { ErrorText } from '@/components/ui/ErrorText';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { ComputeConnection } from '@/lib/api/compute';

import { ago, Time } from '../../shared';
import type { Connections } from './useConnections';

const STATES: Record<string, [string, StatusTone]> = {
  verified: ['Checked', 'success'],
  rejected: ['Refused', 'error'],
  needs_token: ['Token needed', 'error'],
};
/** The states that a check gave. */
const CHECKED = new Set(['verified', 'rejected']);

/** Whether an account or a key passed its last check, and why not. */
export function ConnectionState({
  connection,
  checking,
  refusals,
}: { connection: ComputeConnection } & Pick<Connections, 'checking' | 'refusals'>) {
  const [word, tone] = STATES[connection.status] ?? ['Not checked', 'neutral'];
  const refusal = refusals[connection.id];
  const reasons = connection.blocked_reasons.filter(({ code }) => code !== 'connection_unverified');
  return (
    <>
      {checking.has(connection.id) ? (
        <span role="status">
          <StatusText tone="info">Checking…</StatusText>
        </span>
      ) : (
        <StatusText tone={tone}>
          <span>
            {word}
            {!CHECKED.has(connection.status) || !connection.observed_at ? null : (
              <>
                {' '}
                <Time value={connection.observed_at}>{ago(connection.observed_at)}</Time>
              </>
            )}
          </span>
        </StatusText>
      )}
      {refusal ? (
        <ErrorText role="alert" className="mt-0.5 text-xs leading-5">
          {refusal}
        </ErrorText>
      ) : (
        reasons.map(({ code, message }) => (
          <span key={code} className="mt-0.5 block text-xs leading-5 text-status-warning">
            {message}
          </span>
        ))
      )}
    </>
  );
}
