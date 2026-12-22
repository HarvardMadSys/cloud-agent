import type {
  CloudLabAutoscalingPolicy,
  CloudLabAutoscalingSnapshot,
  ComputeCatalog,
  ComputeConnection,
} from '@/lib/api/compute';
import { Select } from '@/components/ui/Select';

import {
  AUTOSCALING_PROVIDERS,
  connectionOptions,
  Section,
  type AutoscalingProviderId,
} from './autoscaling-ui';
import { storagePlaceholder } from './autoscalingPolicy';
import { OneSshKeyNote } from './OneSshKey';
import { Field, inputClass } from './compute-ui';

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
    <Section title="Credentials and deployment profiles">
      <Field label="Provider">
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
      </Field>
      {providerLocked && (
        <p className="text-xs text-secondary">
          Release every auto-scaled Host before the pool grows with another provider.
        </p>
      )}
      <Field label={`Verified ${providerLabel} account`}>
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
      </Field>
      <OneSshKeyNote sshKey={ssh} who="Autoscaled servers" />
      <Field label="Sandbox storage path (optional)">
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
      </Field>
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium">Deployment profiles</legend>
        <p className="text-xs text-secondary">
          {policy.deployment_profiles.length} selected; {requiredProfiles} required at this maximum.
        </p>
        <div className="grid gap-2 sm:grid-cols-2">
          {profileChoices.map((profile) => (
            <label
              key={profile.id}
              className="flex min-h-11 items-center gap-3 rounded-xl border border-border px-3 py-2 text-sm"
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
        <p className="text-xs text-secondary">
          Reserved now:{' '}
          {snapshot.profile_reservations
            .map((reservation) => reservation.deployment_profile)
            .join(', ')}
        </p>
      )}
    </Section>
  );
}
