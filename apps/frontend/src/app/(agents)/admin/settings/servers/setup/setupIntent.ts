import { config } from '@/config/env';
import type { AutomaticComputeSetupRequest, ComputeConnection } from '@/lib/api/compute';

import { coversHost } from '../../../hosts/SshKeyFacts';

export type AutomaticSetupParameters = Omit<AutomaticComputeSetupRequest, 'request_id'>;
type SavedAutomaticSetup = {
  deployment_sha: string;
  request_id: string;
  parameters: AutomaticSetupParameters;
};

/** One for the deployment: every page that prepares servers goes on with the same run. */
const STORAGE_KEY = `cloud-agent:automatic-server-setup:${config.apiBase}`;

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
    const stored: unknown = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? 'null');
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
    if (saved) sessionStorage.setItem(STORAGE_KEY, JSON.stringify(saved));
    else sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // A storage restriction must not block an administrator's setup request.
  }
}

/** The addresses setup accepts (`SetupMachine.address`). */
const SETUP_ADDRESS = /^[a-zA-Z0-9][a-zA-Z0-9.:-]*$/;

/** A machine as a known_hosts line names it. */
export function knownHostsName({ address, port }: { address: string; port: number }): string {
  if (!address) return 'server.example.org';
  return !port || port === 22 ? address : `[${address}]:${port}`;
}

/**
 * Why the key cannot reach the control plane's machine yet. A prepare run checks the machine
 * against the verified host keys saved on the key, and refuses a key without them. A key whose
 * host keys may cover the machine (hashed or wildcard names) has no problem, nor does an address
 * or port that the run refuses before it looks for a host key.
 */
export function hostKeyProblem(
  key: ComputeConnection | undefined,
  address: string,
  port: number,
): string | null {
  if (!key?.host_keys) return null;
  const why = 'Preparing checks this server against them.';
  if (!key.host_keys.length)
    return key.unreadable_host_keys
      ? `None of the verified host keys on ${key.name} can be read. ${why}`
      : `${key.name} has no verified host keys. ${why}`;
  if (!SETUP_ADDRESS.test(address) || !Number.isInteger(port) || port < 1 || port > 65535)
    return null;
  if (coversHost(key.host_keys, address, port) !== 'no') return null;
  const machine = port === 22 ? address : `${address} port ${port}`;
  return `None of the verified host keys on ${key.name} is for ${machine}. ${why}`;
}
