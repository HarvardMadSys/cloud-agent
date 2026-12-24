import { FormField } from '@/components/ui/FormField';
import type { CloudLabAutoscalingPolicy, RenewalPolicy } from '@/lib/api/compute';
import { Section } from '@/components/ui/Section';

import { CheckRow } from '../console';
import { useFieldsLocked } from '../settings/fieldsLocked';
import { NumericField } from './autoscaling-ui';
import { inputClass } from './compute-ui';

/** The renewal policy's leads, which the form shows and edits in minutes. */
export type RenewalLeadField =
  | 'renew_before_seconds'
  | 'extend_to_horizon_seconds'
  | 'stop_new_groups_before_seconds'
  | 'stop_claims_before_seconds'
  | 'move_out_before_seconds';

/** When the controller renews its experiments or leases, and when it stops placing work on them. */
export default function AutoscalingLeaseRenewal({
  policy,
  renewalError,
  changeRenewalPolicy,
  changeRenewalMinutes,
}: {
  policy: CloudLabAutoscalingPolicy;
  renewalError: string | null;
  changeRenewalPolicy: (change: (renewal: RenewalPolicy) => RenewalPolicy) => void;
  changeRenewalMinutes: (field: RenewalLeadField, minutes: number) => void;
}) {
  const locked = useFieldsLocked();
  return (
    <Section level={3} title="Lease renewal">
      <CheckRow
        label="Request renewal automatically"
        about="A server the pool added is not moved to a new node when its renewal is refused."
        checked={policy.renewal_policy.enabled}
        disabled={locked}
        onChange={(event) =>
          changeRenewalPolicy((renewal) => ({ ...renewal, enabled: event.target.checked }))
        }
      />
      <FormField layout="setting" label="Renewal reason">
        <textarea
          className={inputClass}
          required={policy.renewal_policy.enabled}
          disabled={locked}
          maxLength={2000}
          rows={2}
          value={policy.renewal_policy.reason}
          onChange={(event) =>
            changeRenewalPolicy((renewal) => ({
              ...renewal,
              reason: event.target.value,
            }))
          }
        />
      </FormField>
      <>
        <NumericField
          label="Request before expiry (minutes)"
          value={policy.renewal_policy.renew_before_seconds / 60}
          min={1}
          max={10080}
          step={1}
          onChange={(value) => changeRenewalMinutes('renew_before_seconds', value)}
        />
        <NumericField
          label="Extend ahead of now (minutes)"
          value={policy.renewal_policy.extend_to_horizon_seconds / 60}
          min={2}
          max={43200}
          step={1}
          onChange={(value) => changeRenewalMinutes('extend_to_horizon_seconds', value)}
        />
        <NumericField
          label="Stop new sandboxes before expiry (minutes)"
          value={policy.renewal_policy.stop_new_groups_before_seconds / 60}
          min={0}
          max={10080}
          step={1}
          onChange={(value) => changeRenewalMinutes('stop_new_groups_before_seconds', value)}
        />
        <NumericField
          label="Stop all new turns before expiry (minutes)"
          value={policy.renewal_policy.stop_claims_before_seconds / 60}
          min={0}
          max={10080}
          step={1}
          onChange={(value) => changeRenewalMinutes('stop_claims_before_seconds', value)}
        />
        <NumericField
          label="Move sandboxes to other servers before expiry (minutes, 0 = never)"
          value={policy.renewal_policy.move_out_before_seconds / 60}
          min={0}
          max={10080}
          step={1}
          onChange={(value) => changeRenewalMinutes('move_out_before_seconds', value)}
        />
      </>
      {renewalError && (
        <p role="alert" className="text-sm leading-6 text-status-warning">
          {renewalError}
        </p>
      )}
    </Section>
  );
}
