import type { CloudLabAutoscalingPolicy } from '@/lib/api/compute';

import { NumericField, Section } from './autoscaling-ui';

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
  return (
    <Section title="Pool size">
      <label className="flex items-start gap-3 text-sm">
        <input
          className="mt-1 h-4 w-4"
          type="checkbox"
          checked={policy.enabled}
          disabled={!policy.enabled && enableBlockers.length > 0}
          onChange={(event) =>
            changePolicy((current) => ({ ...current, enabled: event.target.checked }))
          }
        />
        <span>
          <span className="block font-medium">Enable {providerLabel} auto-scaling</span>
          <span className="mt-1 block text-xs text-secondary">
            The control plane adds pool Hosts only after sustained queue pressure.
          </span>
        </span>
      </label>
      {enableBlockers.length > 0 && (
        <ul className="space-y-1 rounded-xl border border-status-warning/20 bg-status-warning/5 p-4 text-sm text-status-warning">
          {enableBlockers.map((blocker) => (
            <li key={blocker}>{blocker}</li>
          ))}
        </ul>
      )}
      <div className="grid grid-cols-2 gap-4">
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
      </div>
    </Section>
  );
}
