import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { StatusText } from '@/components/ui/StatusText';
import type {
  BlockedReason,
  CloudLabAutoscalingPolicy,
  CloudLabAutoscalingSnapshot,
} from '@/lib/api/compute';
import { SECTION_HEADING } from '@/components/ui/Section';
import { Fact, Facts } from '@/components/ui/Facts';

import { Time } from '../shared';
import { formatDecision, memberSlots } from './autoscalingPolicy';
import { FINE_PRINT, HeadingAbout } from '../console';
import { Reasons } from './compute-ui';

const MEMBER_TONES = {
  active: 'success',
  provisioning: 'info',
  retiring: 'warning',
  blocked: 'error',
  released: 'neutral',
} as const;

/** The formula the controller sizes each member's slots with. */
function slotFormula(policy: CloudLabAutoscalingPolicy['slot_policy']): string {
  const cpu = `floor(${policy.cpu_reservation_fraction} × logical cores ÷ ${policy.cpu_per_slot})`;
  const memory = `floor((RAM GiB − ${policy.memory_reserve_gib}) ÷ ${policy.memory_per_slot_gib})`;
  return `A server’s slots come from its latest capacity report. Formula v${policy.formula_version}: min(${cpu}, ${memory}, ${policy.max_slots}), and at least ${policy.min_slots}.`;
}

/** The pool as the control plane last observed it: counts, queue, last decision and members. */
export default function AutoscalingStatus({
  snapshot,
  slotPolicy,
  counts,
  slots,
  blockedReasons,
}: {
  snapshot: CloudLabAutoscalingSnapshot;
  slotPolicy: CloudLabAutoscalingPolicy['slot_policy'];
  counts: { ready: number; provisioning: number; retiring: number };
  slots: number;
  blockedReasons: BlockedReason[];
}) {
  return (
    <section aria-label="Auto-scaling status" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-2">
        <HeadingAbout name="Current status" about={slotFormula(slotPolicy)}>
          <h3 className={SECTION_HEADING}>Current status</h3>
        </HeadingAbout>
        <span className="text-xs text-muted">
          Observed <Time value={snapshot.runtime.observed_at} fallback="Not observed" />
        </span>
      </div>
      <StatStrip label="Pool counts">
        <Stat label="Ready" value={counts.ready} />
        <Stat label="Provisioning" value={counts.provisioning} />
        <Stat label="Retiring" value={counts.retiring} />
        <Stat label="Applied slots" value={slots} />
      </StatStrip>
      <Facts>
        <Fact label="Queue pressure">
          <>
            {snapshot.runtime.queue_pressure} waiting
            {snapshot.runtime.pressure_since && (
              <>
                {' · since '}
                <Time value={snapshot.runtime.pressure_since} />
              </>
            )}
          </>
        </Fact>
        <Fact label="Last decision">
          <>
            {formatDecision(snapshot.runtime.last_decision)}
            {snapshot.runtime.last_decision_at && (
              <>
                {' · '}
                <Time value={snapshot.runtime.last_decision_at} />
              </>
            )}
          </>
        </Fact>
        <Fact label="Cooldown">
          <>
            {snapshot.runtime.cooldown_until ? (
              <>
                Until <Time value={snapshot.runtime.cooldown_until} />
              </>
            ) : (
              'Inactive'
            )}
          </>
        </Fact>
      </Facts>
      <Reasons reasons={blockedReasons} />
      {snapshot.members.length > 0 && (
        <ul className="divide-y divide-border/60" aria-label="Pool members">
          {snapshot.members.map((member) => (
            <li key={member.allocation_id} className="py-2.5 text-sm leading-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-foreground">
                  {member.host ?? member.allocation_id}
                </span>
                <StatusText tone={MEMBER_TONES[member.state] ?? 'neutral'}>
                  {member.moving_out ? `${member.state}, moving out` : member.state}
                </StatusText>
              </div>
              <p className={`mt-0.5 ${FINE_PRINT}`}>
                {member.deployment_profile} · {memberSlots(member, snapshot)}
              </p>
              {member.latest_operation_message && (
                <p className={FINE_PRINT}>{member.latest_operation_message}</p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
