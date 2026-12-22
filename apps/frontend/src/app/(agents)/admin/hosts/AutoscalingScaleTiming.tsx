import type { CloudLabAutoscalingPolicy } from '@/lib/api/compute';

import { NumericField, Section } from './autoscaling-ui';

/** How long pressure or idleness must last before the pool grows or shrinks. */
export default function AutoscalingScaleTiming({
  policy,
  changePolicy,
}: {
  policy: CloudLabAutoscalingPolicy;
  changePolicy: (change: (policy: CloudLabAutoscalingPolicy) => CloudLabAutoscalingPolicy) => void;
}) {
  return (
    <Section title="Scale timing">
      <div className="grid gap-4 sm:grid-cols-3">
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
      </div>
      <label className="flex items-start gap-3 text-sm">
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
          <span className="mt-1 block text-xs text-secondary">
            Only controller-owned, idle members that pass the normal retirement checks are eligible.
            Manual servers are never selected.
          </span>
        </span>
      </label>
    </Section>
  );
}
