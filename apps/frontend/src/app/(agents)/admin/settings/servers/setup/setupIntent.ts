import type {
  AutomaticComputeSetupRequest,
  AutomaticComputeSetupStatus,
  ComputeConnection,
} from '@/lib/api/compute';
import { clearSetupDraft, readSetupDraft } from '@/lib/serverSetupDraft';

import { coversHost } from '../../../hosts/SshKeyFacts';

export type AutomaticSetupParameters = Omit<AutomaticComputeSetupRequest, 'request_id'>;
/** What is saved in Settings: before the first run some of it may be absent. */
export type SavedSetupValues =
  | AutomaticSetupParameters
  | NonNullable<AutomaticComputeSetupStatus['machine_defaults']>;
export type SavedAutomaticSetup = {
  deployment_sha: string;
  request_id: string;
  parameters: AutomaticSetupParameters;
  /** The `setupSignature` of the saved settings that it was made from; null where none were. */
  made_from?: string | null;
};

export function setupSignature(parameters: SavedSetupValues) {
  const target = (machine: Partial<AutomaticSetupParameters['control']>) => [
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

/**
 * The run an administrator began in this tab: every page that prepares servers goes on with it. One
 * that the control plane says has finished lost only its answer, and is forgotten.
 */
export function readSavedSetup(
  account: string | undefined,
  { deployment_sha: deploymentSha, finished_request_ids: finished }: AutomaticComputeSetupStatus,
): SavedAutomaticSetup | null {
  const stored = readSetupDraft(account);
  if (!stored || typeof stored !== 'object') return null;
  const saved = stored as Record<string, unknown>;
  const sound =
    deploymentSha &&
    saved.deployment_sha === deploymentSha &&
    typeof saved.request_id === 'string' &&
    saved.request_id &&
    isSetupParameters(saved.parameters);
  if (!sound) return null;
  const run = saved as SavedAutomaticSetup;
  if (!finished?.includes(run.request_id)) return run;
  clearSetupDraft(account);
  return null;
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
