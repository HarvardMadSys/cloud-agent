import type { CloudLabAutoscalingPolicy } from '@/lib/api/compute';
import { Section } from '@/components/ui/Section';

import { NumericField } from './autoscaling-ui';
import { CHECK_ROW } from './compute-ui';

/** How long pressure or idleness must last before the pool grows or shrinks. */
export default function AutoscalingScaleTiming({
  policy,
  changePolicy,
}: {
  policy: CloudLabAutoscalingPolicy;
  changePolicy: (change: (policy: CloudLabAutoscalingPolicy) => CloudLabAutoscalingPolicy) => void;
}) {
  return (
    <Section level={3} title="Scale timing">
      <>
        <NumericField
          label="Scale-up sustain (seconds)"
          value={policy.scale_up_sustain_seconds}
          min={0}
          max={86400}
          onChange={(value) =>
            changePolicy((current) => ({ ...current, scale_up_sustain_seconds: value }))
          }
        />
        <NumericField
          label="Decision cooldown (seconds)"
          value={policy.cooldown_seconds}
          min={0}
          max={86400}
          onChange={(value) => changePolicy((current) => ({ ...current, cooldown_seconds: value }))}
        />
        <NumericField
          label="Scale-down idle (seconds)"
          value={policy.scale_down_idle_seconds}
          min={60}
          max={604800}
          onChange={(value) =>
            changePolicy((current) => ({ ...current, scale_down_idle_seconds: value }))
          }
        />
      </>
      <label className={CHECK_ROW}>
        <input
          className="mt-1 h-4 w-4"
          type="checkbox"
          checked={policy.scale_down_enabled}
          onChange={(event) =>
            changePolicy((current) => ({
              ...current,
              scale_down_enabled: event.target.checked,
            }))
          }
        />
        <span>
          <span className="block font-medium">Allow guarded scale-down</span>
          <span className="block text-xs leading-5 text-secondary">
            Only controller-owned, idle members that pass the normal retirement checks are eligible.
            Manual servers are never selected.
          </span>
        </span>
      </label>
    </Section>
  );
}
