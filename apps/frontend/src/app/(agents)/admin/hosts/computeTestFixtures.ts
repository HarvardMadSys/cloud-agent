// Fixtures shared by the tests of the servers' inventory and of a managed server's page: two
// providers, their connections, and an operation.

import type { ComputeCatalog, ComputeConnection, ComputeOperation } from '@/lib/api/compute';
import { connectionFields, operationFields, providerFields } from '@/test/compute';

export const catalog: ComputeCatalog = {
  revision: 0,
  secret_store_configured: true,
  ssh_connection_id: 'ssh-account',
  deployment_profiles: [{ id: 'secure-kata', label: 'Kata isolation' }],
  providers: [
    {
      ...providerFields,
      id: 'existing_ssh',
      label: 'Existing SSH server',
      modes: ['attach'],
      capabilities: {},
      fields: [{ key: 'address', label: 'Host address', type: 'text', required: true }],
      connection_fields: [{ key: 'known_hosts', label: 'Verified host keys', type: 'textarea' }],
      secret_label: 'SSH private key',
    },
    {
      ...providerFields,
      id: 'cloudlab',
      label: 'CloudLab',
      modes: ['provision', 'attach'],
      capabilities: { extend: true, import: true },
      requires_ssh_connection: true,
      fields: [
        { key: 'project', label: 'Project', type: 'text', modes: ['provision'], required: true },
        { key: 'profile', label: 'Profile', type: 'text', modes: ['provision'], required: true },
        {
          key: 'experiment_id',
          label: 'Experiment ID',
          type: 'text',
          modes: ['attach'],
          required: true,
        },
        {
          key: 'host_key_source',
          label: 'SSH host-key checking',
          type: 'select',
          default: 'registration',
          advanced: true,
          deployment_only: true,
          modes: ['provision'],
          options: [
            { value: 'registration', label: 'Registered by the node at first boot' },
            { value: 'known_hosts', label: 'Verified keys saved on the SSH key' },
          ],
        },
      ],
      connection_fields: [],
      secret_label: 'Portal API token',
    },
  ],
};
export const connections: ComputeConnection[] = [
  {
    ...connectionFields,
    id: 'ssh-account',
    name: 'Lab key',
    provider_id: 'existing_ssh',
    configuration: { known_hosts: 'verified-public-key' },
    status: 'verified',
    masked_summary: 'SSH credential configured',
    revision: 1,
    blocked_reasons: [],
  },
  {
    ...connectionFields,
    id: 'cloudlab-account',
    name: 'FAST25',
    provider_id: 'cloudlab',
    configuration: {},
    status: 'verified',
    masked_summary: 'CloudLab credential configured',
    revision: 1,
    blocked_reasons: [],
  },
];
/** A key with no host keys saved, which a CloudLab server does without. */
export const cloudLabSshKey: ComputeConnection = {
  ...connections[0],
  configuration: {},
  status: 'unverified',
  blocked_reasons: [
    { code: 'connection_unverified', message: 'Validate this connection before deployment.' },
  ],
};

export function operation(over: Partial<ComputeOperation> = {}): ComputeOperation {
  return {
    ...operationFields,
    id: 'op-a',
    request_id: 'req-a',
    kind: 'acquire',
    allocation_id: 'resource-a',
    state: 'running',
    step: 'waiting_nodes',
    message: 'Waiting for nodes',
    created_at: '2026-10-04T08:00:00Z',
    updated_at: '2026-10-04T08:01:00Z',
    allowed_actions: [],
    blocked_reasons: [],
    ...over,
  };
}
