import { FormField } from '@/components/ui/FormField';
import type { CloudLabAutoscalingPolicy, RenewalPolicy } from '@/lib/api/compute';
import { Section } from '@/components/ui/Section';

import { NumericField, type AutoscalingProviderId } from './autoscaling-ui';
import { CHECK_ROW, FORM_ROW, inputClass } from './compute-ui';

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
  providerId,
  providerLabel,
  renewalError,
  changeRenewalPolicy,
  changeRenewalMinutes,
}: {
  policy: CloudLabAutoscalingPolicy;
  providerId: AutoscalingProviderId;
  providerLabel: string;
  renewalError: string | null;
  changeRenewalPolicy: (change: (renewal: RenewalPolicy) => RenewalPolicy) => void;
  changeRenewalMinutes: (field: RenewalLeadField, minutes: number) => void;
}) {
  return (
    <Section level={3} title="Lease renewal">
      <label className={CHECK_ROW}>
        <input
          className="mt-1 h-4 w-4"
          type="checkbox"
          checked={policy.renewal_policy.enabled}
          onChange={(event) =>
            changeRenewalPolicy((renewal) => ({
              ...renewal,
              enabled: event.target.checked,
            }))
          }
        />
        <span>
          <span className="block font-medium">Request renewal automatically</span>
          <span className="block text-xs leading-5 text-secondary">
            Extend controller-owned {providerLabel}{' '}
            {providerId === 'chameleon' ? 'leases' : 'experiments'} before they expire.
          </span>
        </span>
      </label>
      <FormField layout="setting" label="Renewal reason">
        <textarea
          className={inputClass}
          required={policy.renewal_policy.enabled}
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
      <p className={`${FORM_ROW} text-xs leading-5 text-secondary`}>
        The extension horizon must be greater than the renewal lead, which must be greater than the
        stop-new-sandboxes lead. The stop-new-turns lead may be equal to or smaller than the
        stop-new-sandboxes lead.
      </p>
      {renewalError && (
        <p role="alert" className="text-sm leading-6 text-status-warning">
          {renewalError}
        </p>
      )}
    </Section>
  );
}
