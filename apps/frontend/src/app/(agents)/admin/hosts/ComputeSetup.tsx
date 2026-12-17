'use client';

import { useEffect, useRef, useState } from 'react';

import { Select } from '@/components/ui/Select';
import { config } from '@/config/env';
import {
  createAutomaticComputeSetup,
  getComputeAutomaticSetup,
  saveComputeDeploymentProfile,
  validateComputeConnection,
  type AutomaticComputeSetupRequest,
  type AutomaticComputeSetupStatus,
  type ComputeCatalog,
  type ComputeConnection,
  type ComputeProvider,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';

import {
  buttonClass,
  ErrorNotice,
  inputClass,
  primaryClass,
  revealInvalidControl,
} from './compute-ui';

import {
  CredentialFields,
  initialCredential,
  NEW_CREDENTIAL,
  saveNewCredential,
} from './ComputeCredentials';
import { coversHost } from './SshKeyFacts';

const CREDENTIALS = [
  ['mcp.key', 'MCP tunnel private key'],
  ['mcp.known_hosts', 'MCP tunnel verified hosts'],
  ['control.key', 'Control tunnel private key'],
  ['control.known_hosts', 'Control tunnel verified hosts'],
] as const;

type AutomaticSetupParameters = Omit<AutomaticComputeSetupRequest, 'request_id'>;
type SavedAutomaticSetup = {
  deployment_sha: string;
  request_id: string;
  parameters: AutomaticSetupParameters;
};

function AutomaticSetupIntro({
  hasConnections,
  canAddKey,
}: {
  hasConnections: boolean;
  canAddKey: boolean;
}) {
  const machines = 'control-plane machine';
  return (
    <>
      <p className="text-sm text-gray-600 dark:text-gray-300">
        Select your {machines} and confirm the sandbox network. Cloud Agent uses its deployed
        release, creates the Host environment and dedicated tunnel credentials, and configures the
        connections automatically.
      </p>
      {!hasConnections && canAddKey && (
        <p className="text-sm text-gray-600 dark:text-gray-300">
          Add an SSH key for the {machines} below.
        </p>
      )}
      <p className="text-sm text-gray-600 dark:text-gray-300">
        Use SSH accounts with passwordless sudo on the stable machines.{' '}
        {
          'The control plane runs the main API and MCP listener. Owners provide their own inference connections.'
        }
      </p>
    </>
  );
}

function automaticSetupStorageKey() {
  return `cloud-agent:automatic-server-setup:${config.apiBase}:${window.location.pathname}`;
}

function setupSignature(parameters: AutomaticSetupParameters) {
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

function readSavedSetup(deploymentSha: string | null): SavedAutomaticSetup | null {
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

function saveSetupIntent(saved: SavedAutomaticSetup | null) {
  try {
    if (saved) sessionStorage.setItem(automaticSetupStorageKey(), JSON.stringify(saved));
    else sessionStorage.removeItem(automaticSetupStorageKey());
  } catch {
    // A storage restriction must not block an administrator's setup request.
  }
}

const NEW_KEY_NAME = 'Control-plane key';

// Automatic setup reaches the control-plane machine with a saved SSH key. Like
// Add server, it adds one in the form when none is saved, and asks for its
// verified host keys too: setup refuses a key without them.
function setupKeyProvider(catalog?: ComputeCatalog | null): ComputeProvider | undefined {
  const provider = catalog?.secret_store_configured
    ? catalog.providers.find((item) => item.id === 'existing_ssh')
    : undefined;
  return (
    provider && {
      ...provider,
      connection_fields: provider.connection_fields.map((field) => ({ ...field, required: true })),
    }
  );
}

/** The key chosen, or a new one while none is saved and the form can add it. */
function keyChoice(
  selection: string,
  saved: ComputeConnection[],
  provider: ComputeProvider | undefined,
): string {
  return selection || (provider && saved.length === 0 ? NEW_CREDENTIAL : '');
}

/** The addresses setup accepts (`SetupMachine.address`). */
const SETUP_ADDRESS = /^[a-zA-Z0-9][a-zA-Z0-9.:-]*$/;

/**
 * Why the saved key chosen cannot reach the control-plane machine yet. Setup
 * checks the machine against the verified host keys saved on the key, and
 * refuses a key without them, so say so before it is sent. A key whose host
 * keys may cover the machine (hashed or wildcard names) gets no warning, nor
 * does an address or port setup refuses before it looks for a host key.
 */
function hostKeyWarning(
  key: ComputeConnection | undefined,
  address: string,
  port: number,
): string | null {
  if (!key?.host_keys || !address) return null;
  const fix =
    'Setup checks the control-plane machine against them: add its host keys to the key under Accounts & SSH keys below.';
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

/** Whether the key chosen is to be saved or verified first: setup refuses one
 * that is not verified, and a key starts unverified. */
function keyNeedsSetup(choice: string, saved: ComputeConnection[]): boolean {
  const key = saved.find((connection) => connection.id === choice);
  return choice === NEW_CREDENTIAL || (key !== undefined && key.status !== 'verified');
}

async function encode(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  const size = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += size) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + size));
  }
  return btoa(binary);
}

export default function ComputeSetup({
  catalog,
  connections,
  onConnectionSaved,
  onSaved,
}: {
  /** Lets automatic setup add the SSH key it needs. */
  catalog?: ComputeCatalog | null;
  connections: ComputeConnection[];
  onConnectionSaved?: (connection: ComputeConnection) => void;
  onSaved: () => void;
}) {
  const [manual, setManual] = useState(false);
  const [busy, setBusy] = useState(false);

  return (
    <div className="space-y-5">
      <div className="flex gap-2" aria-label="Server setup method">
        <button
          className={manual ? buttonClass : primaryClass}
          type="button"
          disabled={busy}
          aria-pressed={!manual}
          onClick={() => setManual(false)}
        >
          Automatic setup
        </button>
        <button
          className={manual ? primaryClass : buttonClass}
          type="button"
          disabled={busy}
          aria-pressed={manual}
          onClick={() => setManual(true)}
        >
          Manual setup
        </button>
      </div>
      <div hidden={manual}>
        <AutomaticComputeSetup
          connections={connections}
          sshProvider={setupKeyProvider(catalog)}
          onConnectionSaved={onConnectionSaved}
          onSaved={onSaved}
          onBusy={setBusy}
        />
      </div>
      {manual && <ManualComputeSetup onSaved={onSaved} />}
    </div>
  );
}

function AutomaticComputeSetup({
  connections,
  sshProvider,
  onConnectionSaved,
  onSaved,
  onBusy,
}: {
  connections: ComputeConnection[];
  sshProvider?: ComputeProvider;
  onConnectionSaved?: (connection: ComputeConnection) => void;
  onSaved: () => void;
  onBusy: (busy: boolean) => void;
}) {
  const sshConnections = connections.filter(
    (connection) => connection.provider_id === 'existing_ssh',
  );
  const [newKey, setNewKey] = useState(() => initialCredential(sshProvider, []));
  const [status, setStatus] = useState<AutomaticComputeSetupStatus | null>(null);
  const [control, setControl] = useState({
    connection_id: '',
    address: '',
    port: '22',
    username: '',
  });
  const [networkPool, setNetworkPool] = useState('');
  const [dnsServer, setDnsServer] = useState('');
  const [protectedCidrs, setProtectedCidrs] = useState('');
  const [slots, setSlots] = useState('2');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const intent = useRef<{ signature: string; requestId: string } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void getComputeAutomaticSetup(controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        const saved = readSavedSetup(result.deployment_sha);
        const parameters =
          result.pending_request_id && result.defaults
            ? result.defaults
            : (saved?.parameters ?? result.defaults);
        const requestId =
          result.pending_request_id && result.defaults
            ? result.pending_request_id
            : saved?.request_id;
        if (parameters) {
          setControl({ ...parameters.control, port: String(parameters.control.port) });
          setNetworkPool(parameters.chat_network_pool);
          setDnsServer(parameters.dns_server);
          setProtectedCidrs(parameters.protected_cidrs.join('\n'));
          setSlots(String(parameters.slots));
          if (requestId) {
            intent.current = { signature: setupSignature(parameters), requestId };
            setPending(true);
          }
        } else if (result.machine_defaults) {
          const machines = result.machine_defaults;
          setControl((current) => ({ ...current, address: machines.control.address }));
        }
        setStatus(result);
      })
      .catch((reason) => {
        if (!controller.signal.aborted) setError(getErrorMessage(reason));
      });
    return () => controller.abort();
  }, []);

  const choice = keyChoice(control.connection_id, sshConnections, sshProvider);
  const keyWarning = hostKeyWarning(
    sshConnections.find((connection) => connection.id === choice),
    control.address.trim(),
    Number(control.port),
  );
  const keyOptions = sshConnections.map((connection) => ({
    value: connection.id,
    label: connection.name,
  }));
  if (sshProvider) keyOptions.push({ value: NEW_CREDENTIAL, label: 'Add a new SSH key…' });

  // A new key is saved before the setup is sent, and then chosen in its place,
  // so a retry sends the same key and no private key stays in the form.
  async function setupKey(): Promise<string> {
    let key = sshConnections.find((connection) => connection.id === choice);
    if (choice === NEW_CREDENTIAL && sshProvider) {
      const saved = await saveNewCredential(sshProvider, newKey, NEW_KEY_NAME);
      key = saved;
      setControl((current) => ({ ...current, connection_id: saved.id }));
      setNewKey(initialCredential(sshProvider, []));
      onConnectionSaved?.(saved);
    }
    if (key && key.status !== 'verified') {
      key = (await validateComputeConnection(key.id)).connection;
      onConnectionSaved?.(key);
    }
    return key?.id ?? choice;
  }

  async function submit() {
    if (busy || !status?.available) return;
    setBusy(true);
    onBusy(true);
    setError(null);
    try {
      const connectionId = keyNeedsSetup(choice, sshConnections) ? await setupKey() : choice;
      const parameters = {
        control: {
          connection_id: connectionId,
          address: control.address.trim(),
          port: Number(control.port),
          username: control.username.trim(),
        },
        chat_network_pool: networkPool.trim(),
        dns_server: dnsServer.trim(),
        protected_cidrs: protectedCidrs.split(/[\s,]+/).filter(Boolean),
        slots: Number(slots),
      };
      const signature = setupSignature(parameters);
      if (intent.current?.signature !== signature) {
        intent.current = { signature, requestId: crypto.randomUUID() };
      }
      if (status.deployment_sha) {
        saveSetupIntent({
          deployment_sha: status.deployment_sha,
          request_id: intent.current.requestId,
          parameters,
        });
      }
      setPending(true);
      await createAutomaticComputeSetup({ ...parameters, request_id: intent.current.requestId });
      saveSetupIntent(null);
      intent.current = null;
      setPending(false);
      onSaved();
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }

  return (
    <form
      className="space-y-5"
      onInvalid={revealInvalidControl}
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <AutomaticSetupIntro
        hasConnections={sshConnections.length > 0}
        canAddKey={Boolean(sshProvider)}
      />
      {!status && !error && <p role="status">Checking automatic setup availability…</p>}
      {status && !status.available && (
        <div role="alert" className="space-y-2 text-sm text-amber-700 dark:text-amber-300">
          <p>Automatic setup is unavailable for this control-plane deployment.</p>
          {status.blocked_reasons.map((reason) => (
            <p key={reason.code}>{reason.message}</p>
          ))}
        </div>
      )}
      <fieldset className="space-y-4" disabled={busy || !status?.available}>
        <div className="grid gap-4 sm:grid-cols-2">
          {([['Control-plane', control, setControl]] as const).map(([name, value, update]) => (
            <fieldset className="space-y-3" key={name}>
              <legend className="mb-2 text-sm font-semibold">{name} machine</legend>
              <label className="block text-sm">
                <span className="mb-1 block font-medium">{name} host address</span>
                <input
                  className={inputClass}
                  required
                  value={value.address}
                  onChange={(event) => update({ ...value, address: event.target.value })}
                />
              </label>
              <label className="block text-sm">
                <span className="mb-1 block font-medium">{name} SSH username</span>
                <input
                  className={inputClass}
                  required
                  value={value.username}
                  onChange={(event) => update({ ...value, username: event.target.value })}
                />
              </label>
              <label className="block text-sm">
                <span className="mb-1 block font-medium">{name} SSH key</span>
                <Select
                  className={inputClass}
                  required
                  value={choice}
                  onValueChange={(next) => update({ ...value, connection_id: next })}
                  options={[
                    { value: '', label: 'Select the SSH key that signs in to this machine' },
                    ...keyOptions,
                  ]}
                />
              </label>
              {choice === NEW_CREDENTIAL && sshProvider && (
                <CredentialFields
                  provider={sshProvider}
                  value={newKey}
                  onChange={setNewKey}
                  suggestedName={NEW_KEY_NAME}
                />
              )}
              {keyWarning && (
                <p className="text-sm text-amber-700 dark:text-amber-300">{keyWarning}</p>
              )}
              <details>
                <summary className="cursor-pointer text-sm">Custom SSH port</summary>
                <label className="mt-3 block text-sm">
                  <span className="mb-1 block font-medium">{name} SSH port</span>
                  <input
                    className={inputClass}
                    type="number"
                    min={1}
                    max={65535}
                    required
                    value={value.port}
                    onChange={(event) => update({ ...value, port: event.target.value })}
                  />
                </label>
              </details>
            </fieldset>
          ))}
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="text-sm">
            <span className="mb-1 block font-medium">Server setup capacity</span>
            <input
              className={inputClass}
              aria-label="Server setup capacity"
              type="number"
              min={1}
              max={8}
              required
              value={slots}
              onChange={(event) => setSlots(event.target.value)}
            />
            <span className="mt-1 block text-gray-600 dark:text-gray-300">
              Two setups support one server plus a spare for replacement.
            </span>
          </label>
          <label className="text-sm">
            <span className="mb-1 block font-medium">Sandbox network pool</span>
            <input
              className={inputClass}
              aria-label="Sandbox network pool"
              required
              value={networkPool}
              placeholder="IPv4 CIDR approved for sandbox bridges"
              onChange={(event) => setNetworkPool(event.target.value)}
            />
            <span className="mt-1 block text-gray-600 dark:text-gray-300">
              Choose a range that does not overlap your host or site networks.
            </span>
          </label>
          <label className="text-sm">
            <span className="mb-1 block font-medium">Sandbox DNS server</span>
            <input
              className={inputClass}
              required
              value={dnsServer}
              placeholder="Approved IPv4 resolver"
              onChange={(event) => setDnsServer(event.target.value)}
            />
          </label>
        </div>
        <label className="block text-sm">
          <span className="mb-1 block font-medium">Protected infrastructure networks</span>
          <textarea
            className={inputClass}
            aria-label="Protected infrastructure networks"
            rows={3}
            required
            value={protectedCidrs}
            placeholder="IPv4 CIDRs, separated by commas or newlines"
            onChange={(event) => setProtectedCidrs(event.target.value)}
          />
          <span className="mt-1 block text-gray-600 dark:text-gray-300">
            Include infrastructure networks that sandboxes must not reach.
          </span>
        </label>
      </fieldset>
      {error && <ErrorNotice error={error} />}
      {pending && (
        <div className="space-y-2 text-sm text-gray-600 dark:text-gray-300">
          <p>Resume the previous setup with these settings, or start a new setup.</p>
          <button
            className={buttonClass}
            disabled={busy}
            type="button"
            onClick={() => {
              intent.current = null;
              setPending(false);
              setError(null);
              saveSetupIntent(null);
            }}
          >
            Start new setup
          </button>
          <p>Any unfinished setup remains encrypted and unavailable for servers.</p>
        </div>
      )}
      <div className="flex justify-end border-t border-gray-200 pt-4 dark:border-white/10">
        <button
          className={primaryClass}
          disabled={busy || !status?.available || keyOptions.length === 0}
          type="submit"
        >
          {busy
            ? 'Configuring server setup…'
            : pending
              ? 'Retry automatic setup'
              : 'Configure automatically'}
        </button>
      </div>
    </form>
  );
}

function ManualComputeSetup({ onSaved }: { onSaved: () => void }) {
  const [id, setId] = useState('');
  const [label, setLabel] = useState('');
  const [sha, setSha] = useState('');
  const [root, setRoot] = useState('/opt/cloud-agent');
  const [environment, setEnvironment] = useState('');
  const [bundle, setBundle] = useState<File | null>(null);
  const [files, setFiles] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!bundle || busy) return;
    setBusy(true);
    setError(null);
    try {
      await saveComputeDeploymentProfile({
        id,
        label,
        deployment_sha: sha,
        deploy_root: root,
        environment,
        files: Object.fromEntries(
          CREDENTIALS.map(([name]) => [`.compute-secrets/${name}`, files[name] ?? '']),
        ),
        source_bundle_base64: await encode(bundle),
        install_prerequisites: true,
        timeout_seconds: 3600,
      });
      onSaved();
    } catch (reason) {
      setError(getErrorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="space-y-5"
      onInvalid={revealInvalidControl}
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <p className="text-sm text-gray-600 dark:text-gray-300">
        Register the reviewed release and the credentials used to install an isolated Host. Secrets
        are encrypted before storage and are never returned by the API.
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="text-sm">
          <span className="mb-1 block font-medium">Profile ID</span>
          <input
            className={inputClass}
            value={id}
            pattern="[a-z][a-z0-9_-]{0,63}"
            required
            placeholder="primary-kata"
            onChange={(event) => setId(event.target.value)}
          />
        </label>
        <label className="text-sm">
          <span className="mb-1 block font-medium">Display name</span>
          <input
            className={inputClass}
            value={label}
            required
            placeholder="Primary Kata host"
            onChange={(event) => setLabel(event.target.value)}
          />
        </label>
        <label className="text-sm sm:col-span-2">
          <span className="mb-1 block font-medium">Reviewed release revision</span>
          <input
            className={inputClass}
            value={sha}
            pattern="[a-f0-9]{40}"
            required
            placeholder="40-character Git commit"
            onChange={(event) => setSha(event.target.value)}
          />
        </label>
        <label className="text-sm">
          <span className="mb-1 block font-medium">Remote install directory</span>
          <input
            className={inputClass}
            value={root}
            required
            onChange={(event) => setRoot(event.target.value)}
          />
        </label>
        <label className="text-sm">
          <span className="mb-1 block font-medium">Release bundle</span>
          <input
            className={inputClass}
            type="file"
            accept=".tar,.tar.gz,.tgz,application/gzip"
            required
            onChange={(event) => setBundle(event.target.files?.[0] ?? null)}
          />
        </label>
      </div>
      <label className="block text-sm">
        <span className="mb-1 block font-medium">Host environment</span>
        <textarea
          className={inputClass}
          rows={14}
          value={environment}
          required
          spellCheck={false}
          placeholder="Paste the completed compute-host.env template"
          onChange={(event) => setEnvironment(event.target.value)}
        />
      </label>
      <details>
        <summary className="cursor-pointer text-sm font-medium">Tunnel credentials</summary>
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          {CREDENTIALS.map(([name, title]) => (
            <label className="text-sm" key={name}>
              <span className="mb-1 block font-medium">{title}</span>
              <textarea
                className={inputClass}
                rows={name.endsWith('.key') ? 7 : 4}
                required
                spellCheck={false}
                value={files[name] ?? ''}
                onChange={(event) =>
                  setFiles((current) => ({ ...current, [name]: event.target.value }))
                }
              />
            </label>
          ))}
        </div>
      </details>
      {error && <ErrorNotice error={error} />}
      <div className="flex justify-end border-t border-gray-200 pt-4 dark:border-white/10">
        <button className={primaryClass} disabled={busy || !bundle} type="submit">
          {busy ? 'Encrypting and saving…' : 'Save server setup'}
        </button>
      </div>
    </form>
  );
}
