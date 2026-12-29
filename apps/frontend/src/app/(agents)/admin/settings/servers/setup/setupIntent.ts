import { config } from '@/config/env';
import type { AutomaticComputeSetupRequest, ComputeConnection } from '@/lib/api/compute';

import { coversHost } from '../../../hosts/SshKeyFacts';

export type AutomaticSetupParameters = Omit<AutomaticComputeSetupRequest, 'request_id'>;
type SavedAutomaticSetup = {
  deployment_sha: string;
  request_id: string;
  parameters: AutomaticSetupParameters;
};

function automaticSetupStorageKey() {
  return `cloud-agent:automatic-server-setup:${config.apiBase}:${window.location.pathname}`;
}

export function setupSignature(parameters: AutomaticSetupParameters) {
  const target = (machine: AutomaticSetupParameters['control']) => [
    machine.connection_id,
    machine.address,
    machine.port,
    machine.username,
  ];
  return JSON.stringify([
    target(parameters.control),
    parameters.chat_network_pool,
    parameters.dns_server,
    parameters.protected_cidrs,
    parameters.slots,
  ]);
}

function isSetupParameters(value: unknown): value is AutomaticSetupParameters {
  if (!value || typeof value !== 'object') return false;
  const parameters = value as Record<string, unknown>;
  const isMachine = (machine: unknown) => {
    if (!machine || typeof machine !== 'object') return false;
    const fields = machine as Record<string, unknown>;
    return (
      ['connection_id', 'address', 'username'].every(
        (field) => typeof fields[field] === 'string',
      ) && Number.isInteger(fields.port)
    );
  };
  return (
    isMachine(parameters.control) &&
    typeof parameters.chat_network_pool === 'string' &&
    typeof parameters.dns_server === 'string' &&
    Array.isArray(parameters.protected_cidrs) &&
    parameters.protected_cidrs.every((cidr) => typeof cidr === 'string') &&
    Number.isInteger(parameters.slots)
  );
}

export function readSavedSetup(deploymentSha: string | null): SavedAutomaticSetup | null {
  try {
    const stored: unknown = JSON.parse(
      sessionStorage.getItem(automaticSetupStorageKey()) ?? 'null',
    );
    if (!stored || typeof stored !== 'object') return null;
    const saved = stored as Record<string, unknown>;
    if (
      deploymentSha &&
      saved.deployment_sha === deploymentSha &&
      typeof saved.request_id === 'string' &&
      saved.request_id &&
      isSetupParameters(saved.parameters)
    ) {
      return saved as SavedAutomaticSetup;
    }
  } catch {
    // Server-side saved settings still support recovery when browser storage is unavailable.
  }
  return null;
}

export function saveSetupIntent(saved: SavedAutomaticSetup | null) {
  try {
    if (saved) sessionStorage.setItem(automaticSetupStorageKey(), JSON.stringify(saved));
    else sessionStorage.removeItem(automaticSetupStorageKey());
  } catch {
    // A storage restriction must not block an administrator's setup request.
  }
}

/** The addresses setup accepts (`SetupMachine.address`). */
const SETUP_ADDRESS = /^[a-zA-Z0-9][a-zA-Z0-9.:-]*$/;

/**
 * Why the key cannot reach the control plane's machine yet. A prepare run
 * checks the machine against the verified host keys saved on the key, and
 * refuses a key without them, so say so before it is sent. A key whose host
 * keys may cover the machine (hashed or wildcard names) gets no warning, nor
 * does an address or port setup refuses before it looks for a host key.
 */
export function hostKeyWarning(
  key: ComputeConnection | undefined,
  address: string,
  port: number,
): string | null {
  if (!key?.host_keys || !address) return null;
  const fix =
    'Preparing checks the control plane server against them: add its host keys to the key with Edit, under SSH keys.';
  if (!key.host_keys.length) {
    return key.unreadable_host_keys
      ? `None of the verified host keys on ${key.name} can be read. ${fix}`
      : `${key.name} has no verified host keys. ${fix}`;
  }
  if (!SETUP_ADDRESS.test(address) || !Number.isInteger(port) || port < 1 || port > 65535) {
    return null;
  }
  if (coversHost(key.host_keys, address, port) !== 'no') return null;
  const machine = port === 22 ? address : `${address} port ${port}`;
  return `None of the verified host keys on ${key.name} is for ${machine}. ${fix}`;
}
