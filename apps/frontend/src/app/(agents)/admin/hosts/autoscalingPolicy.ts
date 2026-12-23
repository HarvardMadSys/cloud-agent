// The auto-scaling form's policy rules, apart from its state and markup in
// CloudLabAutoscaling.tsx: the draft the form edits, what the pool's status
// adds up to, what blocks saving or enabling the draft, and the policy a save
// writes.

import type {
  CloudLabAutoscalingMember,
  CloudLabAutoscalingPolicy,
  CloudLabAutoscalingSnapshot,
  ComputeCatalog,
  ComputeConnection,
  RenewalPolicy,
} from '@/lib/api/compute';

import {
  defaultNodeTypes as providerNodeTypes,
  fieldDefault,
  type AutoscalingProviderId,
} from './autoscaling-ui';
import { CHAMELEON_OPTIONAL_KEYS } from './ChameleonLeaseSettings';
import { bindingsHaveValues, parseBindings } from './CloudLabExperimentSettings';
import { parseStringList } from './compute-ui';
import { oneSshKey, oneSshKeyBlocker } from './OneSshKey';

/** The policy as the form edits it, with node types and bindings as text. */
export interface Draft {
  policy: CloudLabAutoscalingPolicy;
  bindings: string;
  nodeTypes: string;
}

const READY_STATES = new Set(['active', 'online', 'ready']);
const PROVISIONING_STATES = new Set([
  'acquiring',
  'deploying',
  'enrolling',
  'pending',
  'provisioning',
]);
const RETIRING_STATES = new Set(['releasing', 'retiring']);

export type NodeTypeDefaults = Record<AutoscalingProviderId, string[]>;

/** Each provider's default node-type list, from the catalog. */
export function providerNodeTypeDefaults(catalog: ComputeCatalog): NodeTypeDefaults {
  return {
    cloudlab: providerNodeTypes(catalog, 'cloudlab'),
    chameleon: providerNodeTypes(catalog, 'chameleon'),
  };
}

/** The profile parameter that pins a CloudLab node type when the policy names none. */
export function defaultNodeTypeBinding(catalog: ComputeCatalog): string {
  const bindingDefault = fieldDefault(catalog, 'cloudlab', 'node_type_binding');
  return typeof bindingDefault === 'string' ? bindingDefault : 'phystype';
}

export function asDraft(policy: CloudLabAutoscalingPolicy, defaults: NodeTypeDefaults): Draft {
  return {
    policy,
    bindings: JSON.stringify(policy.configuration.bindings ?? {}, null, 2),
    nodeTypes: (policy.configuration.node_types ?? defaults[policy.provider_id]).join('\n'),
  };
}

export function signature(draft: Draft): string {
  return JSON.stringify(draft);
}

/** The catalog's deployment profiles, then each selected one the catalog no longer has. */
export function deploymentProfileChoices(
  profiles: ComputeCatalog['deployment_profiles'],
  selected: string[],
): ComputeCatalog['deployment_profiles'] {
  const configured = new Map(profiles.map((profile) => [profile.id, profile]));
  for (const id of selected) {
    if (!configured.has(id)) configured.set(id, { id, label: `${id} (not available)` });
  }
  return [...configured.values()];
}

export function memberSlots(
  member: CloudLabAutoscalingMember,
  snapshot: CloudLabAutoscalingSnapshot,
): string {
  const status = snapshot.runtime.slot_status.find(
    (candidate) => candidate.allocation_id === member.allocation_id,
  );
  const applied = status?.applied_slots ?? member.slots_total;
  const desired = status?.desired_slots ?? member.slots_desired;
  if (applied != null && desired != null) {
    return `${applied} applied / ${desired} desired`;
  }
  if (applied != null) return `${applied} applied`;
  if (desired != null) return `${desired} desired`;
  return 'Awaiting capacity report';
}

export function formatDecision(decision: Record<string, unknown>): string {
  const action = typeof decision.action === 'string' ? decision.action : '';
  const detail =
    typeof decision.reason === 'string'
      ? decision.reason
      : typeof decision.message === 'string'
        ? decision.message
        : '';
  if (action && detail) return `${action} · ${detail}`;
  if (action || detail) return action || detail;
  return Object.keys(decision).length ? JSON.stringify(decision) : 'No decision yet';
}

export function renewalPolicyError(policy: RenewalPolicy): string | null {
  if (
    !(
      policy.extend_to_horizon_seconds > policy.renew_before_seconds &&
      policy.renew_before_seconds > policy.stop_new_groups_before_seconds &&
      policy.stop_new_groups_before_seconds >= policy.stop_claims_before_seconds
    )
  ) {
    return 'Lease timing must satisfy horizon > renewal lead > stop new sandboxes, with stop new turns no longer than stop new sandboxes.';
  }
  if (policy.enabled && !policy.reason.trim()) {
    return 'Enter a reason before enabling automatic lease renewal.';
  }
  return null;
}

/** What an empty sandbox storage path means for a pool of this provider. */
export function storagePlaceholder(catalog: ComputeCatalog, providerId: string): string {
  const prepared = catalog.providers.find((item) => item.id === providerId)?.provision_storage_path;
  return prepared ? `${prepared}, prepared by each new node` : '';
}

/** Whether the draft only turns an enabled pool off and leaves everything else as saved. */
function draftIsPausing(
  snapshot: CloudLabAutoscalingSnapshot,
  draft: Draft,
  defaultNodeTypes: string[],
): boolean {
  const { policy, nodeTypes: nodeTypesDraft } = draft;
  const bindingsDraft = draft.bindings;
  return (
    snapshot.policy.enabled &&
    !policy.enabled &&
    JSON.stringify({ ...policy, enabled: true }) === JSON.stringify(snapshot.policy) &&
    bindingsDraft === JSON.stringify(snapshot.policy.configuration.bindings ?? {}, null, 2) &&
    nodeTypesDraft === (snapshot.policy.configuration.node_types ?? defaultNodeTypes).join('\n')
  );
}

/** Whether any of the pool's configuration has been filled in. */
function draftStartsConfiguration(draft: Draft, defaultNodeTypes: string[]): boolean {
  const { policy } = draft;
  const bindingsDraft = draft.bindings;
  return Boolean(
    policy.enabled ||
    policy.max_hosts ||
    policy.connection_id ||
    policy.deployment_profiles.length ||
    Object.entries(policy.configuration).some(
      ([key, value]) => key !== 'bindings' && value !== '' && value !== null && value !== undefined,
    ) ||
    draft.nodeTypes !== defaultNodeTypes.join('\n') ||
    bindingsHaveValues(bindingsDraft),
  );
}

/** What the blocker checks read besides the policy itself. */
interface DraftChecks {
  policy: CloudLabAutoscalingPolicy;
  providerLabel: string;
  catalog: ComputeCatalog;
  activeHost: string | null;
  /** The account connection the draft selects, if it exists. */
  account: ComputeConnection | undefined;
  sshBlocker: string | null;
  configurationStarted: boolean;
}

/** What in the policy blocks every save, with the renewal timing's error on its own. */
function listPolicyBlockers(policy: CloudLabAutoscalingPolicy) {
  const policyBlockers: string[] = [];
  if (policy.renewal_policy.rotation_enabled) {
    policyBlockers.push('Lease rotation is not available for auto-scaled members yet.');
  }
  const renewalError = renewalPolicyError(policy.renewal_policy);
  if (renewalError) {
    policyBlockers.push(renewalError);
  }
  return { renewalError, policyBlockers };
}

/** What in the configuration blocks a save, unless the save only pauses the pool. */
function listConfigurationBlockers({
  policy,
  providerLabel,
  catalog,
  account,
  sshBlocker,
  configurationStarted,
}: DraftChecks): string[] {
  const requiredProfiles = policy.max_hosts;
  const configuredProfiles = new Set(catalog.deployment_profiles.map((profile) => profile.id));
  const unavailableProfiles = policy.deployment_profiles.filter(
    (profile) => !configuredProfiles.has(profile),
  );
  const availableProfileCount = policy.deployment_profiles.length - unavailableProfiles.length;
  const configurationBlockers: string[] = [];
  if (unavailableProfiles.length) {
    configurationBlockers.push(
      `Remove unavailable deployment profiles: ${unavailableProfiles.join(', ')}.`,
    );
  }
  if (availableProfileCount < requiredProfiles) {
    configurationBlockers.push(
      `Select at least ${requiredProfiles} available deployment profiles for ${policy.max_hosts} Hosts.`,
    );
  }
  if (configurationStarted && account?.status !== 'verified') {
    configurationBlockers.push(`Select a verified ${providerLabel} account connection.`);
  }
  if (configurationStarted && sshBlocker) {
    configurationBlockers.push(sshBlocker);
  }
  return configurationBlockers;
}

/** What blocks turning the pool on: every save blocker, then what enabling adds. */
function listEnableBlockers(
  { policy, providerLabel, activeHost, account, sshBlocker, configurationStarted }: DraftChecks,
  policyBlockers: string[],
  configurationBlockers: string[],
): string[] {
  const enableBlockers = [...policyBlockers, ...configurationBlockers];
  if (policy.max_hosts < 1) enableBlockers.push('Set Maximum hosts to at least 1.');
  if (activeHost) {
    enableBlockers.push(
      'Placement is pinned to one Host. Select Automatic placement before enabling auto-scaling.',
    );
  }
  if (!configurationStarted && account?.status !== 'verified') {
    enableBlockers.push(`Select a verified ${providerLabel} account connection.`);
  }
  if (!configurationStarted && sshBlocker) {
    enableBlockers.push(sshBlocker);
  }
  return enableBlockers;
}

type SlotStatus = CloudLabAutoscalingSnapshot['runtime']['slot_status'][number];

function memberBlockerMessage(status: SlotStatus): string {
  const name = status.host ?? status.allocation_id;
  return status.readiness === 'silent'
    ? `${name} stopped reporting and no longer counts as a working server, but it still takes a place under the maximum. Restart it. If its machine is gone, delete what is left at the provider, then use Remove server and Force removal.`
    : `Slot update for ${name} is blocked (${status.blocker_code}).`;
}

/** The pool's members by state, its applied slots, and why it or a slot update is blocked. */
function poolStatus(snapshot: CloudLabAutoscalingSnapshot) {
  const counts = {
    ready: snapshot.members.filter((member) => READY_STATES.has(member.state)).length,
    provisioning: snapshot.members.filter((member) => PROVISIONING_STATES.has(member.state)).length,
    retiring: snapshot.members.filter((member) => RETIRING_STATES.has(member.state)).length,
  };
  const slots = snapshot.runtime.slot_status.reduce(
    (total, status) => total + (status.applied_slots ?? 0),
    0,
  );
  const blockedReasons = snapshot.runtime.slot_status
    .filter((status): status is SlotStatus & { blocker_code: string } =>
      Boolean(status.blocker_code),
    )
    .map((status) => ({
      code: status.blocker_code,
      message: memberBlockerMessage(status),
    }));
  if (snapshot.runtime.blocker_message) {
    blockedReasons.unshift({
      code: snapshot.runtime.blocker_code ?? 'autoscaling_blocked',
      message: snapshot.runtime.blocker_message,
    });
  }
  return { counts, slots, blockedReasons };
}

/** What the form's derived values are read from. */
interface ViewInput {
  snapshot: CloudLabAutoscalingSnapshot;
  draft: Draft;
  /** The draft's provider, and its name in messages. */
  providerId: AutoscalingProviderId;
  providerLabel: string;
  catalog: ComputeCatalog;
  connections: ComputeConnection[];
  /** The Host placement is pinned to, if any. */
  activeHost: string | null;
  nodeTypeDefaults: NodeTypeDefaults;
}

/**
 * What the form shows and checks for a draft: whether it only pauses the pool,
 * what blocks saving or enabling it, and the pool's status.
 */
export function autoscalingView({
  snapshot,
  draft,
  providerId,
  providerLabel,
  catalog,
  connections,
  activeHost,
  nodeTypeDefaults,
}: ViewInput) {
  const { policy } = draft;
  const account = connections.find((connection) => connection.id === policy.connection_id);
  // Autoscaled servers sign in with the one SSH key every server does.
  const ssh = oneSshKey(catalog, connections);
  const isPausing = draftIsPausing(snapshot, draft, nodeTypeDefaults[providerId]);
  const checks: DraftChecks = {
    policy,
    providerLabel,
    catalog,
    activeHost,
    account,
    sshBlocker: oneSshKeyBlocker(ssh),
    configurationStarted: draftStartsConfiguration(draft, nodeTypeDefaults[providerId]),
  };
  const { renewalError, policyBlockers } = listPolicyBlockers(policy);
  const configurationBlockers = listConfigurationBlockers(checks);
  return {
    ssh,
    isPausing,
    configurationStarted: checks.configurationStarted,
    requiredProfiles: policy.max_hosts,
    renewalError,
    saveBlockers: [...policyBlockers, ...(isPausing ? [] : configurationBlockers)],
    enableBlockers: listEnableBlockers(checks, policyBlockers, configurationBlockers),
    ...poolStatus(snapshot),
    // Released members stay listed; any other member keeps the provider it was created with.
    providerLocked: snapshot.members.some((member) => member.state !== 'released'),
    nodeTypeBinding: policy.configuration.node_type_binding ?? defaultNodeTypeBinding(catalog),
  };
}

/** Why a save is refused before it is sent, checked in this order, or null. */
export function saveError(
  policy: CloudLabAutoscalingPolicy,
  saveBlockers: string[],
  enableBlockers: string[],
): string | null {
  if (policy.min_hosts > policy.max_hosts) {
    return 'Minimum hosts cannot be greater than maximum hosts.';
  }
  if (saveBlockers.length) return saveBlockers[0];
  if (policy.enabled && enableBlockers.length) return enableBlockers[0];
  return null;
}

/** What a save writes, read from the draft and its view. */
interface WriteInput {
  policy: CloudLabAutoscalingPolicy;
  nodeTypesDraft: string;
  bindingsDraft: string;
  providerId: AutoscalingProviderId;
  configurationStarted: boolean;
  isPausing: boolean;
  nodeTypeBinding: string;
}

/** The request a save sends: the revision the draft was made from, and the policy without it. */
export interface AutoscalingRequest {
  expected_revision: number;
  policy: Omit<CloudLabAutoscalingPolicy, 'revision'>;
}

/**
 * What a save sends. A save that only pauses the pool sends the policy
 * unchanged. Any other save trims the storage path, keeps lease rotation off,
 * and sends no configuration until one is started; a started one loses its
 * blank optional fields and gains the node types, host-key registration and,
 * for CloudLab, the bindings.
 */
export function autoscalingWrite({
  policy,
  nodeTypesDraft,
  bindingsDraft,
  providerId,
  configurationStarted,
  isPausing,
  nodeTypeBinding,
}: WriteInput): AutoscalingRequest {
  const chameleon = providerId === 'chameleon';
  const parsed = chameleon ? {} : parseBindings(bindingsDraft);
  const { revision, ...writePolicy } = policy;
  let configuration: CloudLabAutoscalingPolicy['configuration'] = {};
  if (configurationStarted) {
    const cleanedConfiguration = { ...writePolicy.configuration };
    const optional = chameleon
      ? CHAMELEON_OPTIONAL_KEYS
      : (['project', 'group', 'profile_project', 'profile_name', 'ssh_username'] as const);
    for (const key of optional) {
      if (cleanedConfiguration[key] === '') delete cleanedConfiguration[key];
    }
    configuration = {
      ...cleanedConfiguration,
      node_types: parseStringList(nodeTypesDraft),
      host_key_source: 'registration',
      ...(chameleon ? {} : { bindings: parsed, node_type_binding: nodeTypeBinding }),
    };
  }
  let requestPolicy = writePolicy;
  if (!isPausing) {
    requestPolicy = {
      ...writePolicy,
      sandbox_storage_path: writePolicy.sandbox_storage_path?.trim() || null,
      renewal_policy: {
        ...writePolicy.renewal_policy,
        rotation_enabled: false,
      },
      configuration,
    };
  }
  return { expected_revision: revision, policy: requestPolicy };
}
