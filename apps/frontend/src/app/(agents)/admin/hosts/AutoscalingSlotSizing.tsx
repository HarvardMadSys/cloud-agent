import type { CloudLabAutoscalingPolicy } from '@/lib/api/compute';
import { Section } from '@/components/ui/Section';

/** The formula the controller sizes each member's slots with. */
export default function AutoscalingSlotSizing({ policy }: { policy: CloudLabAutoscalingPolicy }) {
  return (
    <Section level={3} title="Automatic slot sizing">
      <p className="pt-2.5 text-sm leading-6 text-secondary">
        Formula v{policy.slot_policy.formula_version}: slots = min(floor(
        {policy.slot_policy.cpu_reservation_fraction} × logical cores ÷{' '}
        {policy.slot_policy.cpu_per_slot}), floor((RAM GiB − {policy.slot_policy.memory_reserve_gib}
        ) ÷ {policy.slot_policy.memory_per_slot_gib}), {policy.slot_policy.max_slots}), with a
        minimum of {policy.slot_policy.min_slots}.
      </p>
      <p className="mt-1 text-xs leading-5 text-secondary">
        The controller calculates the result from each fresh Host capacity report; the member list
        above shows desired and applied values.
      </p>
    </Section>
  );
}
