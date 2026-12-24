import type { CloudLabAutoscalingPolicy } from '@/lib/api/compute';
import { Section } from '@/components/ui/Section';

import { CheckRow } from '../console';
import { useFieldsLocked } from '../settings/fieldsLocked';
import { NumericField } from './autoscaling-ui';
import { FORM_ROW } from './compute-ui';

/** Whether the pool scales, why it cannot be enabled yet, and its host range. */
export default function AutoscalingPoolSize({
  policy,
  providerLabel,
  enableBlockers,
  changePolicy,
}: {
  policy: CloudLabAutoscalingPolicy;
  providerLabel: string;
  enableBlockers: string[];
  changePolicy: (change: (policy: CloudLabAutoscalingPolicy) => CloudLabAutoscalingPolicy) => void;
}) {
  const locked = useFieldsLocked();
  return (
    <Section level={3} title="Pool size">
      <CheckRow
        label={`Enable ${providerLabel} auto-scaling`}
        checked={policy.enabled}
        disabled={locked || (!policy.enabled && enableBlockers.length > 0)}
        onChange={(event) =>
          changePolicy((current) => ({ ...current, enabled: event.target.checked }))
        }
      />
      {enableBlockers.length > 0 && (
        <ul className={`${FORM_ROW} space-y-1 text-sm leading-6 text-status-warning`}>
          {enableBlockers.map((blocker) => (
            <li key={blocker}>{blocker}</li>
          ))}
        </ul>
      )}
      <>
        <NumericField
          label="Minimum hosts"
          value={policy.min_hosts}
          min={0}
          max={8}
          onChange={(value) => changePolicy((current) => ({ ...current, min_hosts: value }))}
        />
        <NumericField
          label="Maximum hosts"
          value={policy.max_hosts}
          min={0}
          max={8}
          onChange={(value) => changePolicy((current) => ({ ...current, max_hosts: value }))}
        />
      </>
    </Section>
  );
}
