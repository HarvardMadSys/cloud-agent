import { FormField } from '@/components/ui/FormField';
import type {
  CloudLabAutoscalingPolicy,
  CloudLabAutoscalingSnapshot,
  ComputeCatalog,
  ComputeConnection,
} from '@/lib/api/compute';
import { Select } from '@/components/ui/Select';
import { Section } from '@/components/ui/Section';

import {
  AUTOSCALING_PROVIDERS,
  connectionOptions,
  type AutoscalingProviderId,
} from './autoscaling-ui';
import { storagePlaceholder } from './autoscalingPolicy';
import { OneSshKeyNote } from './OneSshKey';
import { FORM_ROW, inputClass } from './compute-ui';

/** The pool's provider, account, SSH key, storage path and the deployment profiles it may use. */
export default function AutoscalingCredentials({
  catalog,
  snapshot,
  policy,
  providerId,
  providerLabel,
  providerLocked,
  configurationStarted,
  isPausing,
  accountConnections,
  ssh,
  profileChoices,
  requiredProfiles,
  changePolicy,
  changeProvider,
}: {
  catalog: ComputeCatalog;
  snapshot: CloudLabAutoscalingSnapshot;
  policy: CloudLabAutoscalingPolicy;
  providerId: AutoscalingProviderId;
  providerLabel: string;
  providerLocked: boolean;
  configurationStarted: boolean;
  isPausing: boolean;
  accountConnections: ComputeConnection[];
  ssh: ComputeConnection | undefined;
  profileChoices: ComputeCatalog['deployment_profiles'];
  requiredProfiles: number;
  changePolicy: (change: (policy: CloudLabAutoscalingPolicy) => CloudLabAutoscalingPolicy) => void;
  changeProvider: (provider: AutoscalingProviderId) => void;
}) {
  const profileSet = new Set(policy.deployment_profiles);
  return (
    <Section level={3} title="Credentials and deployment profiles">
      <FormField layout="setting" label="Provider">
        <Select
          className={inputClass}
          value={providerId}
          disabled={providerLocked}
          onValueChange={(next) => changeProvider(next as AutoscalingProviderId)}
          options={AUTOSCALING_PROVIDERS.map((id) => ({
            value: id,
            label: catalog.providers.find((entry) => entry.id === id)?.label ?? id,
            disabled: !catalog.providers.some((entry) => entry.id === id),
          }))}
        />
      </FormField>
      {providerLocked && (
        <p className={`${FORM_ROW} text-xs leading-5 text-secondary`}>
          Release every auto-scaled Host before the pool grows with another provider.
        </p>
      )}
      <FormField layout="setting" label={`Verified ${providerLabel} account`}>
        <Select
          className={inputClass}
          required={configurationStarted && !isPausing}
          value={policy.connection_id ?? ''}
          onValueChange={(next) =>
            changePolicy((current) => ({
              ...current,
              connection_id: next || null,
            }))
          }
          options={connectionOptions(accountConnections)}
        />
      </FormField>
      <OneSshKeyNote sshKey={ssh} who="Autoscaled servers" />
      <FormField layout="setting" label="Sandbox storage path (optional)">
        <input
          className={inputClass}
          maxLength={4096}
          autoComplete="off"
          value={policy.sandbox_storage_path ?? ''}
          placeholder={storagePlaceholder(catalog, providerId)}
          onChange={(event) =>
            changePolicy((current) => ({
              ...current,
              sandbox_storage_path: event.target.value || null,
            }))
          }
        />
      </FormField>
      <fieldset className={`${FORM_ROW} min-w-0 space-y-1`}>
        <legend className="float-left w-full text-sm font-medium text-foreground">
          Deployment profiles
        </legend>
        <p className="clear-both text-xs leading-5 text-secondary">
          {policy.deployment_profiles.length} selected; {requiredProfiles} required at this maximum.
        </p>
        <div className="grid gap-x-6 sm:grid-cols-2">
          {profileChoices.map((profile) => (
            <label
              key={profile.id}
              className="flex min-h-11 items-center gap-3 text-sm text-foreground"
            >
              <input
                type="checkbox"
                disabled={!profileSet.has(profile.id) && policy.deployment_profiles.length >= 8}
                checked={profileSet.has(profile.id)}
                onChange={(event) =>
                  changePolicy((current) => ({
                    ...current,
                    deployment_profiles: event.target.checked
                      ? [...current.deployment_profiles, profile.id]
                      : current.deployment_profiles.filter((id) => id !== profile.id),
                  }))
                }
              />
              <span>{profile.label}</span>
            </label>
          ))}
        </div>
      </fieldset>
      {snapshot.profile_reservations.length > 0 && (
        <p className={`${FORM_ROW} text-xs leading-5 text-secondary`}>
          Reserved now:{' '}
          {snapshot.profile_reservations
            .map((reservation) => reservation.deployment_profile)
            .join(', ')}
        </p>
      )}
    </Section>
  );
}
