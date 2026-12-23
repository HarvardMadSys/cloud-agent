'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from 'react';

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
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SECTION_HEADING } from '@/components/ui/Section';

import { FINE_PRINT } from '../console';
import { ReviewChangesDialog, type ReviewOutcome } from '../settings/ReviewChangesDialog';
import { SETTINGS_VIEW } from '../settings/settingRows';
import { EditButton, EditingBadge, useReview } from '../settings/ReviewedEditing';
import type { AutoscalingProviderId } from './autoscaling-ui';
import {
  asDraft,
  autoscalingView,
  autoscalingWrite,
  deploymentProfileChoices,
  providerNodeTypeDefaults,
  saveError,
  signature,
  type AutoscalingRequest,
  type Draft,
} from './autoscalingPolicy';
import { autoscalingReviewRows } from './autoscalingReview';
import AutoscalingCredentials from './AutoscalingCredentials';
import AutoscalingLeaseRenewal, { type RenewalLeadField } from './AutoscalingLeaseRenewal';
import AutoscalingPoolSize from './AutoscalingPoolSize';
import AutoscalingSaveControls from './AutoscalingSaveControls';
import AutoscalingScaleTiming from './AutoscalingScaleTiming';
import AutoscalingSlotSizing from './AutoscalingSlotSizing';
import AutoscalingStatus from './AutoscalingStatus';
import ChameleonLeaseSettings from './ChameleonLeaseSettings';
import CloudLabExperimentSettings from './CloudLabExperimentSettings';

/** The card's title and Edit; the form stays read-only until Edit. */
function AutoscalingHeader({
  editing,
  canEdit,
  editButton,
  onEdit,
}: {
  editing: boolean;
  canEdit: boolean;
  editButton: RefObject<HTMLButtonElement>;
  onEdit: () => void;
}) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-border pb-3">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2 className={SECTION_HEADING}>Auto-scaling</h2>
          {editing && <EditingBadge />}
        </div>
        <p className={FINE_PRINT}>
          Grow and shrink a pool of cloud servers with demand, using a verified account from
          Accounts & SSH keys and the SSH key above.
        </p>
      </div>
      {canEdit && (
        <EditButton
          buttonRef={editButton}
          label="Edit Auto-scaling"
          disabled={editing}
          hidden={editing}
          onClick={onEdit}
        />
      )}
    </div>
  );
}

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
  const [editing, setEditing] = useState(false);
  const mounted = useRef(true);
  const draftRef = useRef<Draft | null>(null);
  /** The saved policy the draft was made from, and its signature. */
  const savedDraft = useRef<Draft | null>(null);
  const baseline = useRef<string | null>(null);
  const form = useRef<HTMLFormElement>(null);
  const editButton = useRef<HTMLButtonElement>(null);
  const review = useReview<AutoscalingRequest>();
  const loadGeneration = useRef(0);
  /** The load in flight. */
  const reading = useRef<AbortController | null>(null);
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
        savedDraft.current = nextDraft;
        baseline.current = signature(nextDraft);
        setDraft(nextDraft);
        setConflict(false);
      }
    },
    [nodeTypeDefaults],
  );

  const load = useCallback(
    async (replaceDraft: boolean) => {
      const generation = ++loadGeneration.current;
      reading.current?.abort();
      const controller = new AbortController();
      reading.current = controller;
      try {
        const next = await getCloudLabAutoscaling(controller.signal);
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
        if (reading.current === controller) reading.current = null;
        if (mounted.current && generation === loadGeneration.current) setLoading(false);
      }
    },
    [acceptSnapshot],
  );

  useEffect(() => {
    mounted.current = true;
    void load(false);
    const timer = setInterval(() => {
      // A tick that replaced a slower read would keep any answer from showing.
      if (!savingRef.current && !document.hidden && reading.current === null) void load(false);
    }, 10_000);
    return () => {
      mounted.current = false;
      reading.current?.abort();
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

  const header = (canEdit: boolean) => (
    <AutoscalingHeader
      editing={editing}
      canEdit={canEdit}
      editButton={editButton}
      onEdit={() => {
        setEditing(true);
        setSaved(false);
        // The fieldset enables its fields once this render commits.
        requestAnimationFrame(() =>
          form.current
            ?.querySelector<HTMLElement>('input:enabled, textarea:enabled, button:enabled')
            ?.focus(),
        );
      }}
    />
  );
  if (loading && !draft) {
    return (
      <>
        {header(false)}
        <LoadingLine>Loading auto-scaling settings…</LoadingLine>
      </>
    );
  }
  if (!draft || !snapshot) {
    return (
      <>
        {header(false)}
        <RetryNotice
          className="text-sm"
          message={error ?? 'Auto-scaling settings are unavailable.'}
          label="Retry"
          onRetry={() => void load(true)}
        />
      </>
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
  const names = { catalog, connections };
  const changes = autoscalingReviewRows(savedDraft.current, draft, names);

  /** Checks the draft, then opens its review with the request Apply sends. */
  function prepare() {
    setSaved(false);
    setConflict(false);
    const refused = saveError(policy, saveBlockers, enableBlockers);
    let request: AutoscalingRequest;
    try {
      if (refused !== null) throw new Error(refused);
      request = autoscalingWrite({
        policy,
        nodeTypesDraft,
        bindingsDraft,
        providerId,
        configurationStarted,
        isPausing,
        nodeTypeBinding,
      });
    } catch (nextError) {
      setError(getErrorMessage(nextError));
      return;
    }
    setError(null);
    review.open(changes, request);
  }

  async function apply(request: AutoscalingRequest): Promise<ReviewOutcome> {
    if (savingRef.current) return { saved: false };
    savingRef.current = true;
    loadGeneration.current += 1;
    reading.current?.abort();
    setSaving(true);
    setError(null);
    try {
      const next = await updateCloudLabAutoscaling(request);
      if (!mounted.current) return { saved: false };
      acceptSnapshot(next, true);
      setSaved(true);
      return { saved: true };
    } catch (nextError) {
      if (nextError instanceof APIError && nextError.statusCode === 409) {
        setConflict(nextError.code === 'revision_conflict');
      }
      const message = getErrorMessage(nextError);
      setError(message);
      return { saved: false, refusal: message };
    } finally {
      savingRef.current = false;
      if (mounted.current) setSaving(false);
    }
  }

  /** Discards the draft for the policy the server has now. */
  function cancel() {
    if (snapshot) acceptSnapshot(snapshot, true);
    setError(null);
    setEditing(false);
    requestAnimationFrame(() => editButton.current?.focus());
  }

  return (
    <>
      {header(true)}
      <form
        ref={form}
        onSubmit={(event) => {
          event.preventDefault();
          prepare();
        }}
      >
        {/* Read-only until Edit: the fields show the saved policy. */}
        <fieldset
          className={`m-0 flex min-w-0 flex-col gap-8 border-0 p-0 ${editing ? '' : SETTINGS_VIEW}`}
          disabled={saving || !editing}
        >
          <div className="text-xs leading-5 text-secondary">
            <p>
              Manual servers stay independent from this pool. Turning auto-scaling off only pauses
              new decisions; it does not release experiments or leases, or change manually allocated
              servers.
            </p>
            <p className="mt-2">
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
            revision={policy.revision}
            error={error}
            conflict={conflict}
            saved={saved}
            editing={editing}
            changed={changes.length}
            busy={saving}
            enabled={policy.enabled}
            saveBlockers={saveBlockers}
            enableBlockers={enableBlockers}
            onCancel={cancel}
            onReview={(button) => {
              review.returnFocus.current = button;
            }}
            load={load}
          />
        </fieldset>
      </form>
      {review.review && (
        <ReviewChangesDialog
          rows={review.review.rows}
          busy={saving || review.applying}
          refusal={review.refusal}
          description="The pool follows the new settings from its next decision. Servers it already added keep running. Check the values before applying."
          onClose={review.close}
          onConfirm={() =>
            void review.apply(apply, {
              onSaved: () => setEditing(false),
              focusAfter: editButton.current,
            })
          }
          returnFocus={review.returnFocus}
        />
      )}
    </>
  );
}
