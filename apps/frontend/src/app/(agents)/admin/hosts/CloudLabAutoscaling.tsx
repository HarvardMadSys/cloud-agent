'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import {
  getCloudLabAutoscaling,
  updateCloudLabAutoscaling,
  type CloudLabAutoscalingPolicy,
  type CloudLabAutoscalingSnapshot,
  type ComputeCatalog,
  type ComputeConnection,
  type RenewalPolicy,
} from '@/lib/api/compute';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import type { AutoscalingProviderId } from './autoscaling-ui';
import {
  asDraft,
  autoscalingView,
  autoscalingWrite,
  deploymentProfileChoices,
  providerNodeTypeDefaults,
  saveError,
  signature,
  type Draft,
} from './autoscalingPolicy';
import AutoscalingCredentials from './AutoscalingCredentials';
import AutoscalingLeaseRenewal, { type RenewalLeadField } from './AutoscalingLeaseRenewal';
import AutoscalingPoolSize from './AutoscalingPoolSize';
import AutoscalingSaveControls from './AutoscalingSaveControls';
import AutoscalingScaleTiming from './AutoscalingScaleTiming';
import AutoscalingSlotSizing from './AutoscalingSlotSizing';
import AutoscalingStatus from './AutoscalingStatus';
import ChameleonLeaseSettings from './ChameleonLeaseSettings';
import CloudLabExperimentSettings from './CloudLabExperimentSettings';
import { buttonClass, ErrorNotice } from './compute-ui';

export default function CloudLabAutoscaling({
  catalog,
  connections,
  activeHost,
}: {
  catalog: ComputeCatalog;
  connections: ComputeConnection[];
  activeHost: string | null;
}) {
  const nodeTypeDefaults = useMemo(() => providerNodeTypeDefaults(catalog), [catalog]);
  const [snapshot, setSnapshot] = useState<CloudLabAutoscalingSnapshot | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [conflict, setConflict] = useState(false);
  const mounted = useRef(true);
  const draftRef = useRef<Draft | null>(null);
  const baseline = useRef<string | null>(null);
  const loadGeneration = useRef(0);
  const savingRef = useRef(false);

  const updateDraft = useCallback((change: (current: Draft) => Draft) => {
    const current = draftRef.current;
    if (current === null) return;
    const next = change(current);
    draftRef.current = next;
    setDraft(next);
  }, []);

  const acceptSnapshot = useCallback(
    (next: CloudLabAutoscalingSnapshot, replaceDraft: boolean) => {
      setSnapshot(next);
      const current = draftRef.current;
      const unchanged = current !== null && signature(current) === baseline.current;
      if (replaceDraft || current === null || unchanged) {
        const nextDraft = asDraft(next.policy, nodeTypeDefaults);
        draftRef.current = nextDraft;
        baseline.current = signature(nextDraft);
        setDraft(nextDraft);
        setConflict(false);
      }
    },
    [nodeTypeDefaults],
  );

  const load = useCallback(
    async (replaceDraft: boolean, signal?: AbortSignal) => {
      const generation = ++loadGeneration.current;
      try {
        const next = await getCloudLabAutoscaling(signal);
        if (!mounted.current || generation !== loadGeneration.current) return;
        acceptSnapshot(next, replaceDraft);
        setError(null);
      } catch (nextError) {
        if (
          !mounted.current ||
          generation !== loadGeneration.current ||
          (nextError instanceof DOMException && nextError.name === 'AbortError')
        )
          return;
        setError(getErrorMessage(nextError));
      } finally {
        if (mounted.current && generation === loadGeneration.current) setLoading(false);
      }
    },
    [acceptSnapshot],
  );

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    void load(false, controller.signal);
    const timer = setInterval(() => {
      if (!savingRef.current && !document.hidden) void load(false);
    }, 10_000);
    return () => {
      mounted.current = false;
      controller.abort();
      clearInterval(timer);
    };
  }, [load]);

  const changePolicy = (
    change: (policy: CloudLabAutoscalingPolicy) => CloudLabAutoscalingPolicy,
  ) => {
    updateDraft((current) => ({ ...current, policy: change(current.policy) }));
    setSaved(false);
    setError(null);
  };
  const changeConfiguration = (
    change: (
      configuration: CloudLabAutoscalingPolicy['configuration'],
    ) => CloudLabAutoscalingPolicy['configuration'],
  ) =>
    changePolicy((policy) => ({
      ...policy,
      configuration: change(policy.configuration),
    }));
  const changeDraftText = (key: 'nodeTypes' | 'bindings', value: string) => {
    updateDraft((current) => ({ ...current, [key]: value }));
    setSaved(false);
    setError(null);
  };
  /** A pool changes provider only while empty; the old provider's settings do not carry over. */
  const changeProvider = (provider: AutoscalingProviderId) => {
    updateDraft((current) => ({
      ...current,
      policy: { ...current.policy, provider_id: provider, connection_id: null, configuration: {} },
      bindings: '{}',
      nodeTypes: nodeTypeDefaults[provider].join('\n'),
    }));
    setSaved(false);
    setError(null);
  };
  const changeRenewalPolicy = (change: (renewal: RenewalPolicy) => RenewalPolicy) =>
    changePolicy((policy) => ({
      ...policy,
      renewal_policy: {
        ...change(policy.renewal_policy),
        rotation_enabled: false,
      },
    }));

  const changeRenewalMinutes = (field: RenewalLeadField, minutes: number) =>
    changeRenewalPolicy((renewal) => ({ ...renewal, [field]: minutes * 60 }));

  const providerId = draft?.policy.provider_id ?? 'cloudlab';
  const providerLabel = providerId === 'chameleon' ? 'Chameleon' : 'CloudLab';
  const accountConnections = connections.filter(
    (connection) => connection.provider_id === providerId,
  );
  const profileChoices = useMemo(
    () =>
      deploymentProfileChoices(
        catalog.deployment_profiles,
        draft?.policy.deployment_profiles ?? [],
      ),
    [catalog.deployment_profiles, draft?.policy.deployment_profiles],
  );

  if (loading && !draft) {
    return <p role="status">Loading auto-scaling settings…</p>;
  }
  if (!draft || !snapshot) {
    return (
      <div>
        <ErrorNotice error={error ?? 'Auto-scaling settings are unavailable.'} />
        <button className={buttonClass} type="button" onClick={() => void load(true)}>
          Try again
        </button>
      </div>
    );
  }

  const { policy, nodeTypes: nodeTypesDraft } = draft;
  const bindingsDraft = draft.bindings;
  const {
    ssh,
    isPausing,
    configurationStarted,
    requiredProfiles,
    renewalError,
    saveBlockers,
    enableBlockers,
    counts,
    slots,
    blockedReasons,
    providerLocked,
    nodeTypeBinding,
  } = autoscalingView({
    snapshot,
    draft,
    providerId,
    providerLabel,
    catalog,
    connections,
    activeHost,
    nodeTypeDefaults,
  });
  const dirty = signature(draft) !== baseline.current;

  async function submit() {
    if (savingRef.current) return;
    savingRef.current = true;
    loadGeneration.current += 1;
    setSaving(true);
    setSaved(false);
    setError(null);
    setConflict(false);
    try {
      const refused = saveError(policy, saveBlockers, enableBlockers);
      if (refused !== null) throw new Error(refused);
      const next = await updateCloudLabAutoscaling(
        autoscalingWrite({
          policy,
          nodeTypesDraft,
          bindingsDraft,
          providerId,
          configurationStarted,
          isPausing,
          nodeTypeBinding,
        }),
      );
      if (!mounted.current) return;
      acceptSnapshot(next, true);
      setSaved(true);
    } catch (nextError) {
      if (nextError instanceof APIError && nextError.statusCode === 409) {
        setConflict(nextError.code === 'revision_conflict');
      }
      setError(getErrorMessage(nextError));
    } finally {
      savingRef.current = false;
      if (mounted.current) setSaving(false);
    }
  }

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <fieldset className="m-0 min-w-0 space-y-6 border-0 p-0" disabled={saving}>
        <div className="rounded-xl border border-border bg-surface p-4 text-sm leading-6">
          <p>
            Manual servers stay independent from this pool. Turning auto-scaling off only pauses new
            decisions; it does not release experiments or leases, or change manually allocated
            servers.
          </p>
          <p className="mt-2 text-muted">
            Auto-scaled CloudLab and Chameleon nodes use first-boot host-key registration. Each
            concurrent Host needs its own deployment profile. Lease rotation is not available for
            auto-scaled members in this version.
          </p>
        </div>

        <AutoscalingStatus
          snapshot={snapshot}
          counts={counts}
          slots={slots}
          blockedReasons={blockedReasons}
        />

        <AutoscalingPoolSize
          policy={policy}
          providerLabel={providerLabel}
          enableBlockers={enableBlockers}
          changePolicy={changePolicy}
        />

        <AutoscalingCredentials
          catalog={catalog}
          snapshot={snapshot}
          policy={policy}
          providerId={providerId}
          providerLabel={providerLabel}
          providerLocked={providerLocked}
          configurationStarted={configurationStarted}
          isPausing={isPausing}
          accountConnections={accountConnections}
          ssh={ssh}
          profileChoices={profileChoices}
          requiredProfiles={requiredProfiles}
          changePolicy={changePolicy}
          changeProvider={changeProvider}
        />

        {policy.provider_id === 'chameleon' ? (
          <ChameleonLeaseSettings
            catalog={catalog}
            configuration={policy.configuration}
            nodeTypes={nodeTypesDraft}
            onConfiguration={changeConfiguration}
            onNodeTypes={(value) => changeDraftText('nodeTypes', value)}
          />
        ) : (
          <CloudLabExperimentSettings
            configuration={policy.configuration}
            required={configurationStarted && !isPausing}
            nodeTypes={nodeTypesDraft}
            bindings={bindingsDraft}
            nodeTypeBinding={nodeTypeBinding}
            onConfiguration={changeConfiguration}
            onNodeTypes={(value) => changeDraftText('nodeTypes', value)}
            onBindings={(value) => changeDraftText('bindings', value)}
            onError={setError}
          />
        )}

        <AutoscalingLeaseRenewal
          policy={policy}
          providerId={providerId}
          providerLabel={providerLabel}
          renewalError={renewalError}
          changeRenewalPolicy={changeRenewalPolicy}
          changeRenewalMinutes={changeRenewalMinutes}
        />

        <AutoscalingScaleTiming policy={policy} changePolicy={changePolicy} />

        <AutoscalingSlotSizing policy={policy} />

        <AutoscalingSaveControls
          policy={policy}
          error={error}
          conflict={conflict}
          saved={saved}
          saving={saving}
          dirty={dirty}
          saveBlockers={saveBlockers}
          enableBlockers={enableBlockers}
          load={load}
        />
      </fieldset>
    </form>
  );
}
