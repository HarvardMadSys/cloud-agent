import { fireEvent, within } from '@testing-library/react';

import type {
  ComputeAllocation,
  ComputeConnection,
  ComputeOperation,
  ComputeProvider,
  ComputeServerSnapshot,
  RenewalPolicy,
  ServerCheck,
} from '@/lib/api/compute';

/** What a server sends that a test leaves as a new, unmanaged server has it. */
export const allocationFields = {
  connection_id: null,
  ssh_connection_id: null,
  sandbox_storage_path: null,
  ssh_host_key_policy: null,
  expiration_known: false,
  check_interval_seconds: null,
  created_at: null,
  predecessor_id: null,
  creation: null,
  rotation: { enabled: false, decide_at: null, replace_after: null, last: null },
  policy_revision: 0,
  management_mode: 'observe',
  desired_state: 'present',
} satisfies Partial<ComputeAllocation>;

/** A machine's SSH address, which a test of something else leaves unknown. */
export const nodeAddress = { address: null, port: null, username: null };

/** What a Host sends that a test leaves as an idle Host has it. */
export const hostFields = {
  drain_fence_active: false,
  removal_pending: false,
  slots_used: 0,
  slots_total: null,
  slots_desired: null,
  last_heartbeat_at: null,
  physical_host: null,
  sandbox_manager_url: null,
  running_sandboxes: 0,
  stopped_sandboxes: 0,
  allows_new_groups: true,
  allows_claims: true,
} satisfies Partial<ComputeServerSnapshot['hosts'][number]>;

/** A Host the inventory lists, on no server unless `over` names one. */
export function serverHost(
  host: string,
  status: string,
  over: Partial<ComputeServerSnapshot['hosts'][number]> = {},
): ComputeServerSnapshot['hosts'][number] {
  return {
    ...hostFields,
    host,
    status,
    retained_groups: 0,
    allocation_id: null,
    compute_node_id: null,
    ...over,
  };
}

/** What an account or SSH key sends that a test leaves unrecorded. */
export const connectionFields = {
  observed_at: null,
  created_at: null,
  updated_at: null,
  added_by: null,
} satisfies Partial<ComputeConnection>;

/** What an operation sends that a test leaves empty. */
export const operationFields = {
  result: {},
  cancel_acknowledgement: null,
} satisfies Partial<ComputeOperation>;

/** What a provider sends that a test leaves at an API-token provider's. */
export const providerFields = {
  secret_label: 'API token',
  requires_ssh_connection: false,
  provision_storage_path: null,
} satisfies Partial<ComputeProvider>;

export function renewalPolicy(overrides: Partial<RenewalPolicy> = {}): RenewalPolicy {
  return {
    enabled: false,
    renew_before_seconds: 3600,
    extend_to_horizon_seconds: 14400,
    stop_new_groups_before_seconds: 1800,
    stop_claims_before_seconds: 300,
    move_out_before_seconds: 7200,
    reason: '',
    rotation_enabled: false,
    max_node_age_seconds: 604800,
    node_types: [],
    node_type_binding: 'phystype',
    ...overrides,
  };
}

export function passingCheck(overrides: Partial<ServerCheck> = {}): ServerCheck {
  return {
    ready: true,
    reachable: true,
    operating_system: 'ubuntu:24.04',
    architecture: 'x86_64',
    blocked_reasons: [],
    ...overrides,
  };
}

/** Types the `name` that a dialog asks for before it takes a server away. */
export function typeServerName(scope: HTMLElement, name: string) {
  fireEvent.change(within(scope).getByLabelText(`Type ${name} to confirm`), {
    target: { value: name },
  });
}

/** An inventory in which each of these hosts is the machine of a server with the name given. */
export function serversNamed(names: Record<string, string>): ComputeServerSnapshot {
  const hosts = Object.entries(names);
  return {
    allocations: hosts.map(([host, name]) => ({ id: `of-${host}`, name }) as ComputeAllocation),
    hosts: hosts.map(([host]) =>
      serverHost(host, 'online', { allocation_id: `of-${host}`, physical_host: `machine-${host}` }),
    ),
    active_host: null,
    observed_at: '2026-12-21T12:00:00Z',
  };
}
