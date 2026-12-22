import type { ReactNode } from 'react';

import type { BlockedReason, CloudLabAutoscalingSnapshot } from '@/lib/api/compute';

import { Time } from '../shared';
import { formatDecision, memberSlots } from './autoscalingPolicy';
import { Reasons } from './compute-ui';

function Count({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="rounded-xl border border-border bg-surface px-3 py-3">
      <dt className="text-xs text-secondary">{label}</dt>
      <dd className="mt-1 text-lg font-semibold">{value}</dd>
    </div>
  );
}

/** The pool as the control plane last observed it: counts, queue, last decision and members. */
export default function AutoscalingStatus({
  snapshot,
  counts,
  slots,
  blockedReasons,
}: {
  snapshot: CloudLabAutoscalingSnapshot;
  counts: { ready: number; provisioning: number; retiring: number };
  slots: number;
  blockedReasons: BlockedReason[];
}) {
  return (
    <section aria-label="Auto-scaling status" className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold">Current status</h3>
        <span className="text-xs text-muted">
          Observed <Time value={snapshot.runtime.observed_at} fallback="Not observed" />
        </span>
      </div>
      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Count label="Ready" value={counts.ready} />
        <Count label="Provisioning" value={counts.provisioning} />
        <Count label="Retiring" value={counts.retiring} />
        <Count label="Applied slots" value={slots} />
      </dl>
      <dl className="space-y-2 text-sm">
        <div className="flex justify-between gap-4">
          <dt className="text-secondary">Queue pressure</dt>
          <dd className="text-right">
            {snapshot.runtime.queue_pressure} waiting
            {snapshot.runtime.pressure_since && (
              <>
                {' · since '}
                <Time value={snapshot.runtime.pressure_since} />
              </>
            )}
          </dd>
        </div>
        <div className="flex justify-between gap-4">
          <dt className="text-secondary">Last decision</dt>
          <dd className="text-right">
            {formatDecision(snapshot.runtime.last_decision)}
            {snapshot.runtime.last_decision_at && (
              <>
                {' · '}
                <Time value={snapshot.runtime.last_decision_at} />
              </>
            )}
          </dd>
        </div>
        <div className="flex justify-between gap-4">
          <dt className="text-secondary">Cooldown</dt>
          <dd className="text-right">
            {snapshot.runtime.cooldown_until ? (
              <>
                Until <Time value={snapshot.runtime.cooldown_until} />
              </>
            ) : (
              'Inactive'
            )}
          </dd>
        </div>
      </dl>
      <Reasons reasons={blockedReasons} />
      {snapshot.members.length > 0 && (
        <ul
          className="divide-y divide-border rounded-xl border border-border"
          aria-label="Pool members"
        >
          {snapshot.members.map((member) => (
            <li key={member.allocation_id} className="px-3 py-3 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium">{member.host ?? member.allocation_id}</span>
                <span>{member.moving_out ? `${member.state}, moving out` : member.state}</span>
              </div>
              <p className="mt-1 text-xs text-secondary">
                {member.deployment_profile} · {memberSlots(member, snapshot)}
              </p>
              {member.latest_operation_message && (
                <p className="mt-1 text-xs text-secondary">{member.latest_operation_message}</p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
