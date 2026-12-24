import type { CloudLabAutoscalingPolicy } from '@/lib/api/compute';
import { Section } from '@/components/ui/Section';

import { CheckRow } from '../console';
import { useFieldsLocked } from '../settings/fieldsLocked';
import { NumericField } from './autoscaling-ui';

/** How long pressure or idleness must last before the pool grows or shrinks. */
export default function AutoscalingScaleTiming({
  policy,
  changePolicy,
}: {
  policy: CloudLabAutoscalingPolicy;
  changePolicy: (change: (policy: CloudLabAutoscalingPolicy) => CloudLabAutoscalingPolicy) => void;
}) {
  const locked = useFieldsLocked();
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
      <CheckRow
        label="Allow guarded scale-down"
        about="Only idle servers the pool added are removed, after the checks every server removal makes."
        checked={policy.scale_down_enabled}
        disabled={locked}
        onChange={(event) =>
          changePolicy((current) => ({ ...current, scale_down_enabled: event.target.checked }))
        }
      />
    </Section>
  );
}
