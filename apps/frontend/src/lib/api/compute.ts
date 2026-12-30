import { fetchWithAuth } from './client';
import type { ApiSchemas } from './generated';
import { getJson, jsonOrThrowKeeping, jsonRequest, requestJson, withQuery } from './request';

const ROOT = '/admin/agent';

export type BlockedReason = ApiSchemas['ComputeBlockedReason'];

/** A field sends only the options it sets. */
export type ComputeField = ApiSchemas['ComputeField'];

export type ComputeProvider = ApiSchemas['ComputeProvider'];

export type ComputeCatalog = ApiSchemas['ComputeCatalog'];

/** The read sends every field, and a save sends them all back. */
export type CloudLabDefaults = Required<ApiSchemas['CloudLabDefaults']>;

/** The read sends every field, and a save sends them all back. */
export type ChameleonDefaults = Required<ApiSchemas['ChameleonDefaults']>;

/** A provider's defaults, and the revision a save of them says it started from. */
export interface SavedDefaults<Defaults> {
  revision: number;
  defaults: Defaults;
}

export type ComputeHostKey = ApiSchemas['ComputeHostKey'];

/** Only an SSH key sends its fingerprint and host keys. */
export type ComputeConnection = ApiSchemas['ComputeConnection'];

/** A server's and the pool's policy are read with every field, and saved whole. */
export type RenewalPolicy = Required<ApiSchemas['RenewalPolicy']>;

export type ComputeRotation = ApiSchemas['ComputeRotation'];

/** Its renewal policy is sent with every field. */
export type ComputeAllocation = Omit<ApiSchemas['ComputeAllocation'], 'policy'> & {
  policy: RenewalPolicy;
};

/** Why a move stopped with a replacement that may hold the last copy of its Host's files. */
export type LastCopyReason = NonNullable<
  ApiSchemas['CancelComputeOperation']['acknowledged_reason']
>;

export type ComputeOperation = ApiSchemas['ComputeOperation'];

/** The provider id is the catalog's string, and the form always sends a configuration. */
export type ServerRequest = Omit<
  ApiSchemas['AddServerRequest'],
  'provider_id' | 'configuration'
> & {
  provider_id: string;
  configuration: Record<string, unknown>;
};

type DeploymentProfileRequest = ApiSchemas['AddDeploymentProfile'];

export type AutomaticComputeSetupRequest = ApiSchemas['AutomaticDeploymentSetup'];

/** What a prepare run is given. */
export type AutomaticSetupParameters = Omit<
  AutomaticComputeSetupRequest,
  'request_id' | 'reviewed_revision'
>;

/** The values saved for the next run. One that nobody saved, or that was cleared, is absent. */
export type SavedSetupValues = Partial<Omit<AutomaticSetupParameters, 'control'>> & {
  control: Partial<AutomaticSetupParameters['control']>;
};

export type AutomaticComputeSetupStatus = Omit<
  ApiSchemas['ComputeAutomaticSetupStatus'],
  'defaults'
> & {
  defaults?: SavedSetupValues | null;
};

/** A setting that somebody else changed since it was reviewed. */
export type ChangedSetting = ApiSchemas['ChangedSetting'];

export type RetirementImpact = ApiSchemas['ComputeRetirementImpact'];

function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  return getJson<T>(`${ROOT}${path}`, signal);
}

async function write<T>(
  path: string,
  body: unknown,
  method = 'POST',
  signal?: AbortSignal,
): Promise<T> {
  return requestJson(`${ROOT}${path}`, jsonRequest(method, body, signal));
}

export const getComputeProviders = (signal?: AbortSignal) =>
  get<ComputeCatalog>('/compute-providers', signal);
export const getComputeConnections = (signal?: AbortSignal) =>
  get<{ connections: ComputeConnection[] }>('/compute-connections', signal);
export const saveComputeDeploymentProfile = (body: DeploymentProfileRequest) =>
  write<ApiSchemas['ComputeDeploymentProfileResponse']>('/compute-deployment-profiles', body);
/** A saved server setup, and what keeps it. */
export interface ComputeSetup {
  id: string;
  label: string;
  revision: number;
  /** Made by a prepare run, not by hand. */
  automatic: boolean;
  ready: boolean;
  /** The run that makes it is not finished. */
  pending: boolean;
  created_at: string | null;
  /** Left out by a control plane that does not send it yet. */
  deployment_sha?: string;
  servers: { id: string; name: string }[];
  autoscaling: boolean;
  removable: boolean;
  /** What a prepare run made for it on the control plane's machine, which stays there. */
  control_plane: { accounts: string[]; ssh_policy_files: string[] } | null;
}
export const getComputeSetups = (signal?: AbortSignal) =>
  get<{ setups: ComputeSetup[] }>('/compute-deployment-profiles', signal);
export const removeComputeSetup = (id: string, expectedRevision: number) =>
  write<Pick<ComputeSetup, 'control_plane'>>(
    `/compute-deployment-profiles/${encodeURIComponent(id)}`,
    { expected_revision: expectedRevision },
    'DELETE',
  );
export const getComputeAutomaticSetup = (signal?: AbortSignal) =>
  get<AutomaticComputeSetupStatus>('/compute-automatic-setup', signal);
/** Where somebody else changed a saved value, the error's `details.settings` says which. */
export async function createAutomaticComputeSetup(body: AutomaticComputeSetupRequest) {
  const path = `${ROOT}/compute-deployment-profiles/automatic`;
  return jsonOrThrowKeeping<
    ApiSchemas['ComputeAutomaticSetupResponse'],
    { detail?: { error?: { settings?: unknown } } }
  >(await fetchWithAuth(path, jsonRequest('POST', body)), (answer) => {
    const settings = answer?.detail?.error?.settings;
    return Array.isArray(settings) ? { settings } : undefined;
  });
}
export const setComputeSshKey = (sshConnectionId: string) =>
  write<ApiSchemas['ComputeSignInKey']>(
    '/compute-ssh-key',
    { ssh_connection_id: sshConnectionId },
    'PUT',
  );
export const getCloudLabDefaults = (signal?: AbortSignal) =>
  get<SavedDefaults<CloudLabDefaults>>('/compute-defaults/cloudlab', signal);
export const saveCloudLabDefaults = (defaults: CloudLabDefaults, expectedRevision: number) =>
  write<SavedDefaults<CloudLabDefaults>>(
    '/compute-defaults/cloudlab',
    { ...defaults, expected_revision: expectedRevision },
    'PUT',
  );
export const getChameleonDefaults = (signal?: AbortSignal) =>
  get<SavedDefaults<ChameleonDefaults>>('/compute-defaults/chameleon', signal);
export const saveChameleonDefaults = (defaults: ChameleonDefaults, expectedRevision: number) =>
  write<SavedDefaults<ChameleonDefaults>>(
    '/compute-defaults/chameleon',
    { ...defaults, expected_revision: expectedRevision },
    'PUT',
  );

export type ComputeServerSnapshot = Omit<ApiSchemas['ComputeServerSnapshot'], 'allocations'> & {
  allocations: ComputeAllocation[];
};

export const getComputeServers = (signal?: AbortSignal) =>
  get<ComputeServerSnapshot>('/servers', signal);
/**
 * `force` takes the administrator's word that the machine is gone, when its provider cannot confirm
 * it.
 */
export const removeComputeServer = (
  id: string,
  expectedRevision: number,
  { force = false }: { force?: boolean } = {},
) =>
  write<ApiSchemas['ComputeRemoved']>(
    `/servers/${encodeURIComponent(id)}${force ? '?force=true' : ''}`,
    { expected_revision: expectedRevision },
    'DELETE',
  );
export const getComputeOperations = (requestId?: string, signal?: AbortSignal) =>
  get<{ operations: ComputeOperation[] }>(
    withQuery('/compute-operations', { request_id: requestId }),
    signal,
  );
export const getRetirementImpact = (id: string) =>
  get<RetirementImpact>(`/compute-allocations/${encodeURIComponent(id)}/retirement-impact`);

export const saveComputeConnection = (
  body: {
    name: string;
    provider_id: string;
    configuration?: Record<string, unknown>;
    secret?: string;
    expected_revision?: number;
  },
  id?: string,
) =>
  write<{ connection: ComputeConnection }>(
    `/compute-connections${id ? `/${encodeURIComponent(id)}` : ''}`,
    id ? (({ provider_id: _provider, ...update }) => update)(body) : body,
    id ? 'PATCH' : 'POST',
  );

export const createComputeServer = (body: ServerRequest) =>
  write<{ operation: ComputeOperation }>('/servers', body);

export type ServerCheck = ApiSchemas['ComputeServerCheck'];
export const checkComputeServer = (
  body: Pick<
    ServerRequest,
    'provider_id' | 'configuration' | 'deployment_profile' | 'sandbox_storage_path'
  >,
  signal?: AbortSignal,
) => write<{ check: ServerCheck }>('/servers/check', body, 'POST', signal);
export const importComputeResource = (body: ServerRequest) =>
  write<{ operation: ComputeOperation }>('/compute-allocations/import', {
    request_id: body.request_id,
    name: body.name,
    provider_id: body.provider_id,
    connection_id: body.connection_id,
    configuration: body.configuration,
  });
export const setComputePolicy = (
  id: string,
  policy: RenewalPolicy,
  revision: number,
  managementMode?: 'observe' | 'manage',
) =>
  write<{ allocation: ComputeAllocation }>(
    `/compute-allocations/${encodeURIComponent(id)}/policy`,
    {
      policy,
      expected_revision: revision,
      ...(managementMode ? { management_mode: managementMode } : {}),
    },
    'PATCH',
  );
export const extendComputeAllocation = (id: string, body: ApiSchemas['ExtendComputeRequest']) =>
  write<{ operation: ComputeOperation }>(
    `/compute-allocations/${encodeURIComponent(id)}/extend`,
    body,
  );
export const retireComputeAllocation = (id: string, body: ApiSchemas['RetireComputeRequest']) =>
  write<{ operation: ComputeOperation }>(
    `/compute-allocations/${encodeURIComponent(id)}/retire`,
    body,
  );
export const rotateComputeAllocation = (id: string, body: ApiSchemas['RotateComputeRequest']) =>
  write<{ operation: ComputeOperation }>(
    `/compute-allocations/${encodeURIComponent(id)}/rotate`,
    body,
  );
export const actOnComputeOperation = (id: string, action: 'retry' | 'cancel') =>
  write<{ operation: ComputeOperation }>(
    `/compute-operations/${encodeURIComponent(id)}/${action}`,
    {},
  );
/** Cancel a move and delete the copy its replacement holds, for the reason the page showed. */
export const cancelMoveAndDeleteCopy = (id: string, reason: LastCopyReason) =>
  write<{ operation: ComputeOperation }>(`/compute-operations/${encodeURIComponent(id)}/cancel`, {
    acknowledged_reason: reason,
  });

/** Only the public half comes back. */
export const generateComputeSshKey = (name: string) =>
  write<{ connection: ComputeConnection }>('/compute-connections/ssh-key', { name });
export const validateComputeConnection = (id: string) =>
  write<{ connection: ComputeConnection }>(
    `/compute-connections/${encodeURIComponent(id)}/validate`,
    {},
  );
/** Refused while a server's records or the auto-scaling policy name it. */
export const removeComputeConnection = (id: string, expectedRevision: number) =>
  write<ApiSchemas['ComputeRemoved']>(
    `/compute-connections/${encodeURIComponent(id)}`,
    { expected_revision: expectedRevision },
    'DELETE',
  );

export const resolveComputeOperation = (id: string, externalId: string) =>
  write<{ operation: ComputeOperation }>(`/compute-operations/${encodeURIComponent(id)}/resolve`, {
    external_id: externalId,
  });

export const confirmComputeOperationAbsent = (id: string) =>
  write<{ operation: ComputeOperation }>(
    `/compute-operations/${encodeURIComponent(id)}/confirm-absent`,
    {},
  );

export interface CloudLabAutoscalingConfiguration {
  project?: string;
  group?: string;
  profile_project?: string;
  profile_name?: string;
  duration?: number;
  bindings?: Record<string, unknown>;
  ssh_username?: string;
  node_types?: string[];
  node_type_binding?: string;
  /** Chameleon only: OpenStack names resolved at the lease's site. */
  image?: string;
  flavor?: string;
  network?: string;
  public_network?: string;
  host_key_source?: 'registration';
}

export interface CloudLabAutoscalingPolicy {
  revision: number;
  enabled: boolean;
  /** Changes only while the pool is empty. */
  provider_id: 'cloudlab' | 'chameleon';
  min_hosts: number;
  max_hosts: number;
  connection_id: string | null;
  configuration: CloudLabAutoscalingConfiguration;
  deployment_profiles: string[];
  sandbox_storage_path: string | null;
  renewal_policy: RenewalPolicy;
  scale_up_sustain_seconds: number;
  scale_down_idle_seconds: number;
  cooldown_seconds: number;
  scale_down_enabled: boolean;
}

interface CloudLabAutoscalingRuntime {
  generation: number;
  pressure_since: string | null;
  idle_since: string | null;
  cooldown_until: string | null;
  last_decision: Record<string, unknown>;
  last_decision_at: string | null;
  blocker_code: string | null;
  blocker_message: string | null;
  updated_at: string | null;
  observed_at: string | null;
  queue_pressure: number;
  slot_status: CloudLabAutoscalingSlotStatus[];
}

interface CloudLabAutoscalingSlotStatus {
  allocation_id: string;
  host: string | null;
  desired_slots: number | null;
  applied_slots: number | null;
  blocker_code: string | null;
  /** `silent`: the Host stopped reporting long enough ago that the pool no longer counts it. */
  readiness?: 'ready' | 'settling' | 'unsized' | 'silent';
}

export interface CloudLabAutoscalingMember {
  allocation_id: string;
  deployment_profile: string;
  state: 'provisioning' | 'active' | 'retiring' | 'released' | 'blocked';
  created_at: string;
  updated_at: string;
  host: string | null;
  slots_total: number | null;
  slots_desired: number | null;
  latest_operation_id: string | null;
  latest_operation_kind: string | null;
  latest_operation_state:
    | 'queued'
    | 'running'
    | 'retry_wait'
    | 'blocked'
    | 'unknown'
    | 'failed'
    | 'succeeded'
    | 'cancelled'
    | null;
  latest_operation_message: string | null;
  latest_acquire_operation_id: string | null;
  latest_acquire_state: CloudLabAutoscalingMember['latest_operation_state'];
  latest_acquire_message: string | null;
  /** Why its provider or its setup failed. */
  latest_acquire_failure?: string | null;
  /** The pool stopped setting it up, and deletes it. */
  given_up?: boolean;
  /** Its sandboxes are moving to other servers as its lease ends. */
  moving_out?: boolean;
}

interface CloudLabProfileReservation {
  deployment_profile: string;
  allocation_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface CloudLabAutoscalingSnapshot {
  policy: CloudLabAutoscalingPolicy;
  runtime: CloudLabAutoscalingRuntime;
  members: CloudLabAutoscalingMember[];
  profile_reservations: CloudLabProfileReservation[];
  /** When this was read, by the clock that `runtime.observed_at` is from. */
  observed_at: string;
}

export type CloudLabPreferredNodesSnapshot = ApiSchemas['CloudLabPreferredNodes'];

type CloudLabAutoscalingPolicyWrite = Omit<CloudLabAutoscalingPolicy, 'revision'>;

/**
 * `policy` is every field of the policy the page read, typed as the page reads it: the schema has
 * each optional and leaves `configuration` free-form.
 */
type UpdateCloudLabAutoscalingRequest = Omit<ApiSchemas['UpdateCloudLabAutoscaling'], 'policy'> & {
  policy: CloudLabAutoscalingPolicyWrite;
};
export const getCloudLabAutoscaling = (signal?: AbortSignal) =>
  get<CloudLabAutoscalingSnapshot>('/compute-autoscaling/cloudlab', signal);
/** Lets the pool add servers again after so many failed that it stopped. */
export const retryAutoscaling = () =>
  requestJson<CloudLabAutoscalingSnapshot>(`${ROOT}/compute-autoscaling/retry`, { method: 'POST' });
export const getCloudLabPreferredNodes = (signal?: AbortSignal) =>
  get<CloudLabPreferredNodesSnapshot>('/compute-availability/cloudlab', signal);
export const updateCloudLabAutoscaling = (body: UpdateCloudLabAutoscalingRequest) =>
  write<CloudLabAutoscalingSnapshot>('/compute-autoscaling/cloudlab', body, 'PUT');
