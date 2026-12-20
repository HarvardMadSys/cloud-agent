'use client';

import Link from 'next/link';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';

import {
  checkComputeServer,
  createComputeServer,
  getComputeOperations,
  importComputeResource,
  type ComputeCatalog,
  type ComputeConnection,
  type ComputeField,
  type ComputeOperation,
  type ComputeProvider,
  type ServerRequest,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';

import {
  credentialChoice,
  CredentialNotes,
  CredentialPicker,
  CREDENTIALS_SETUP,
  initialCredential,
  SETUP_SECTION,
  type CredentialDraft,
} from './ComputeCredentials';
import {
  buttonClass,
  ErrorNotice,
  Field,
  initialFields,
  inputClass,
  parseFields,
  primaryClass,
  ProviderFieldError,
  ProviderFields,
} from './compute-ui';
import ServerCheckNotice, { type FailedServerCheck } from './ServerCheckNotice';
import SettingsSummary, { SshKeySummary, missingSettings, signInKey } from './SettingsSummary';

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section
      className="space-y-4 border-t border-gray-200 pt-5 dark:border-white/10"
      aria-label={title}
    >
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </section>
  );
}

// Where CloudLab's small-lan profile, and deploy/cloudlab/cloud-agent-node.py,
// mount a new experiment's data disk unless told otherwise.
const CLOUDLAB_DATA_MOUNT = '/mydata';

function defaultSandboxStoragePath(providerId: string, mode: 'attach' | 'provision'): string {
  return providerId === 'cloudlab' && mode === 'provision' ? CLOUDLAB_DATA_MOUNT : '';
}

function parseSandboxStoragePath(value: string): string {
  const path = value.trim();
  const invalid = (message: string): never => {
    throw new ProviderFieldError('sandbox_storage_path', message);
  };
  if (!path) return invalid('Sandbox storage path is required.');
  if (path.length > 4096) {
    return invalid('Sandbox storage path must be 4096 characters or fewer.');
  }
  if (!/^\/[A-Za-z0-9/_-]*$/.test(path) || path.includes('//')) {
    return invalid(
      'Sandbox storage path must be an absolute path using letters, numbers, /, _ or - with no repeated separators.',
    );
  }
  const normalized = path.replace(/\/$/, '') || '/';
  const systemRoots = [
    '/',
    '/home',
    '/media',
    '/mnt',
    '/opt',
    '/root',
    '/srv',
    '/tmp',
    '/var',
    '/var/lib',
  ];
  const protectedTrees = [
    '/bin',
    '/boot',
    '/dev',
    '/etc',
    '/lib',
    '/lib64',
    '/proc',
    '/run',
    '/sbin',
    '/sys',
    '/usr',
    '/var/lib/docker',
    '/var/lib/containerd',
    '/var/lib/cloud-agent',
    '/var/lib/hybridinference',
  ];
  if (
    systemRoots.includes(normalized) ||
    protectedTrees.some((root) => normalized === root || normalized.startsWith(`${root}/`))
  ) {
    return invalid(
      'Sandbox storage path must point to a dedicated mounted data disk outside system and service directories.',
    );
  }
  return normalized;
}

/**
 * Where the server keeps sandboxes, workspaces and session data: asked, or
 * shown when the node prepares it itself at first boot.
 */
function SandboxStorage({
  prepared,
  value,
  onChange,
  error,
  hint,
}: {
  prepared: string | null;
  value: string;
  onChange: (value: string) => void;
  error?: string;
  hint: string;
}) {
  const id = useId();
  if (prepared) {
    return (
      <Section title="Sandbox storage">
        <p className="text-xs text-gray-500 dark:text-gray-400">
          Sandboxes, workspaces, and session data are stored at{' '}
          <code className="font-mono">{prepared}</code> on the node&apos;s own disk. The node
          prepares it when it first boots, so there is nothing to set.
        </p>
      </Section>
    );
  }
  return (
    <Section title="Sandbox storage">
      <div>
        <Field label="Sandbox storage path">
          <input
            className={inputClass}
            required
            maxLength={4096}
            value={value}
            placeholder="e.g. /mnt/data"
            autoComplete="off"
            spellCheck={false}
            aria-invalid={Boolean(error) || undefined}
            aria-describedby={[`${id}-help`, error && `${id}-error`].filter(Boolean).join(' ')}
            onChange={(event) => onChange(event.target.value)}
          />
        </Field>
        <p id={`${id}-help`} className="mt-1 text-xs text-gray-500 dark:text-gray-400">
          Absolute path to a mount point on this server, such as a mounted data disk. Sandboxes,
          workspaces, and session data are stored there. On a machine with one disk, bind a folder
          onto itself in /etc/fstab.
          {hint}
        </p>
        {error && (
          <p
            id={`${id}-error`}
            role="alert"
            className="mt-1 text-xs text-red-700 dark:text-red-300"
          >
            {error}
          </p>
        )}
      </div>
    </Section>
  );
}

/**
 * The provider's fields this server uses: those of its mode, less the ones
 * setup needs when it only tracks the resource. Each one set in Settings goes
 * in `saved`; the form shows it and sends none, and the control plane fills it.
 */
function serverFields(
  provider: ComputeProvider | undefined,
  mode: 'attach' | 'provision',
  observeOnly: boolean,
): { asked: ComputeField[]; saved: ComputeField[] } {
  const used = (provider?.fields ?? []).filter(
    (field) =>
      (!field.modes || field.modes.includes(mode)) && !(observeOnly && field.deployment_only),
  );
  return {
    asked: used.filter((field) => !field.setting),
    saved: used.filter((field) => field.setting),
  };
}

// An existing machine is checked before it is added: what to fix shows in the
// form, and no server is recorded until the check passes. The server it adds
// is checked again before anything is installed there.
async function checkBeforeAdding(body: ServerRequest): Promise<FailedServerCheck | null> {
  const { check } = await checkComputeServer({
    provider_id: body.provider_id,
    configuration: body.configuration,
    deployment_profile: body.deployment_profile,
    sandbox_storage_path: body.sandbox_storage_path,
  });
  if (check.ready) return null;
  return {
    check,
    address: String(body.configuration.address ?? ''),
    user: String(body.configuration.username ?? ''),
    path: body.sandbox_storage_path ?? '',
  };
}

// What the submit button does, or, while the form is busy, what it is doing:
// checking a machine over SSH can take most of a minute.
function submitLabel({
  busy,
  checking,
  observeOnly,
  mode,
}: {
  busy: boolean;
  checking: boolean;
  observeOnly: boolean;
  mode: 'attach' | 'provision';
}): string {
  if (checking) return 'Checking server…';
  if (busy) return 'Submitting…';
  if (observeOnly) return 'Import resource';
  return mode === 'provision' ? 'Create server' : 'Add server';
}

/**
 * Add one server from what Settings' Compute tab has set up: a saved cloud
 * account is chosen here, never added. Every server, an existing machine
 * included, signs in with the one SSH key named in Settings → Compute.
 */
export default function AddComputeServer({
  catalog,
  connections,
  onOperation,
}: {
  catalog: ComputeCatalog;
  connections: ComputeConnection[];
  onOperation: (operation: ComputeOperation, submitted: boolean) => void;
}) {
  const form = useRef<HTMLFormElement>(null);
  const [providerId, setProviderId] = useState(catalog.providers[0]?.id ?? '');
  const provider = catalog.providers.find((item) => item.id === providerId);
  const [mode, setMode] = useState<'attach' | 'provision'>(provider?.modes[0] ?? 'attach');
  const [name, setName] = useState('');
  // Null until the administrator types one: a new CloudLab experiment's disk
  // is where small-lan mounts it, and that follows the server type until then.
  const [sandboxStorageInput, setSandboxStorageInput] = useState<string | null>(null);
  const sandboxStoragePath = sandboxStorageInput ?? defaultSandboxStoragePath(providerId, mode);
  // A node the provider creates may prepare its own storage: nothing to ask.
  const preparedStorage = (mode === 'provision' && provider?.provision_storage_path) || null;
  const [account, setAccount] = useState(() => initialCredential(provider, connections));
  const deploymentConfigured = catalog.deployment_profiles.length > 0;
  const [values, setValues] = useState(() => initialFields(provider?.fields ?? []));
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [accountError, setAccountError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [failedCheck, setFailedCheck] = useState<FailedServerCheck | null>(null);
  const [observeOnly, setObserveOnly] = useState(false);
  // Retained after an ambiguous network result; repeated submits use the same intent.
  const requestIds = useRef<Partial<Record<'deploy' | 'import', string>>>({});
  // The request ID last sent to create a server. Sending it again recovers that
  // server without checking the machine again: the first send may already hold
  // the setup a new check would need.
  const sentRequest = useRef<string | null>(null);
  const { asked: fields, saved: providerSettings } = serverFields(provider, mode, observeOnly);
  // Every server signs in with the one SSH key named in Settings → Compute.
  const signIn = signInKey(catalog, provider, connections, observeOnly);
  const settingsMissing =
    missingSettings(providerSettings).length > 0 || (signIn.needed && !signIn.key);
  const mainFields = fields.filter((field) => !field.advanced || field.required);
  const advancedFields = fields.filter((field) => field.advanced && !field.required);
  const resourceFields = mainFields.filter((field) => !field.section);
  const templateFields = mainFields.filter((field) => field.section === 'template');
  const accessFields = mainFields.filter((field) => field.section === 'access');
  // A node that registers its host key at first boot is checked against that
  // key alone, so its SSH key needs no verified host keys. Every other node is
  // checked against the keys saved on the SSH key.
  const registersHostKey =
    fields.some((field) => field.key === 'host_key_source') &&
    values.host_key_source === 'registration';
  const cloud = provider?.id !== 'existing_ssh';
  const canObserve = mode === 'attach' && provider?.capabilities.import;
  const changed = () => {
    requestIds.current = {};
    setError(null);
    setAccountError(null);
    setFieldErrors({});
    setFailedCheck(null);
  };
  useEffect(() => {
    if (Object.keys(fieldErrors).length) {
      form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
    }
  }, [fieldErrors]);

  /** The saved cloud account chosen for this server. */
  function chosen(draft: CredentialDraft, owner: ComputeProvider): string {
    const saved = connections.filter((item) => item.provider_id === owner.id);
    const id = credentialChoice(draft.selection, saved);
    if (!id) {
      const what = `a ${owner.label} account`;
      throw new Error(
        saved.length
          ? `Select ${what}.`
          : `Add ${what} under Settings → Compute before adding this server.`,
      );
    }
    return id;
  }

  async function submit() {
    if (busy || !provider) return;
    setBusy(true);
    setError(null);
    setAccountError(null);
    setFieldErrors({});
    setFailedCheck(null);
    const action = observeOnly ? 'import' : 'deploy';
    const requestId = requestIds.current[action] ?? crypto.randomUUID();
    requestIds.current[action] = requestId;
    let stage: 'fields' | 'account' | 'check' | 'server' = 'fields';
    let submitted = false;
    try {
      if (!observeOnly && !deploymentConfigured) {
        throw new Error('Configure server setup before this server can run sandboxes.');
      }
      const configuration = parseFields(fields, values);
      const storagePath =
        observeOnly || preparedStorage ? undefined : parseSandboxStoragePath(sandboxStoragePath);
      stage = 'account';
      // An existing machine names no key: it signs in with the one SSH key.
      const connectionId = cloud ? chosen(account, provider) : undefined;
      const body: ServerRequest = {
        request_id: requestId,
        name,
        provider_id: provider.id,
        mode,
        ...(connectionId ? { connection_id: connectionId } : {}),
        configuration,
        ...(storagePath ? { sandbox_storage_path: storagePath } : {}),
      };
      if (!cloud && !observeOnly && sentRequest.current !== requestId) {
        stage = 'check';
        setChecking(true);
        const failed = await checkBeforeAdding(body);
        setChecking(false);
        if (failed) {
          setFailedCheck(failed);
          return;
        }
      }
      stage = 'server';
      submitted = true;
      sentRequest.current = requestId;
      const { operation } = await (observeOnly ? importComputeResource : createComputeServer)(body);
      onOperation(operation, true);
    } catch (error) {
      // A lost response does not justify creating a second resource. Ask by the
      // stable request ID before allowing a retry with the same payload.
      try {
        const recovered = submitted ? await getComputeOperations(requestId) : { operations: [] };
        const operation = recovered.operations.find((item) => item.request_id === requestId);
        if (operation) {
          onOperation(operation, true);
          return;
        }
      } catch {
        /* The same request ID remains available for reconciliation. */
      }
      const message = getErrorMessage(error);
      if (stage === 'fields' && error instanceof ProviderFieldError) {
        setFieldErrors({ [error.field]: message });
      } else if (stage === 'account') setAccountError(message);
      else setError(message);
    } finally {
      setBusy(false);
      setChecking(false);
    }
  }

  return (
    <form
      ref={form}
      className="space-y-5"
      onChange={changed}
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <fieldset disabled={busy} className="space-y-5">
        <fieldset>
          <legend className="mb-2 text-sm font-medium">Server type</legend>
          <div className="grid gap-3 sm:grid-cols-2">
            {catalog.providers.map((item) => (
              <label key={item.id} className="cursor-pointer">
                <input
                  className="peer sr-only"
                  type="radio"
                  name="provider"
                  value={item.id}
                  checked={providerId === item.id}
                  onChange={() => {
                    setProviderId(item.id);
                    setMode(item.modes.includes('provision') ? 'provision' : 'attach');
                    setObserveOnly(false);
                    setValues(initialFields(item.fields));
                    setAccount(initialCredential(item, connections));
                  }}
                />
                <span className="block h-full rounded-xl border border-gray-200 p-4 peer-checked:border-crimson peer-checked:bg-crimson/5 peer-focus-visible:ring-2 peer-focus-visible:ring-crimson dark:border-white/15 dark:peer-checked:border-crimson-light">
                  <span className="block text-sm font-medium">{item.label}</span>
                  <span className="mt-1 block text-xs text-gray-500 dark:text-gray-400">
                    {item.id === 'existing_ssh'
                      ? 'Connect a machine you already have'
                      : item.modes.includes('provision')
                        ? 'Create or connect a cloud server'
                        : 'Connect a cloud server'}
                  </span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
        {provider && provider.modes.length > 1 && (
          <fieldset className="flex flex-wrap gap-4" aria-label="Cloud resource">
            {provider.modes.map((item) => (
              <label key={item} className="flex items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="mode"
                  value={item}
                  checked={mode === item}
                  onChange={() => {
                    setMode(item);
                    setObserveOnly(false);
                  }}
                />
                {item === 'attach' ? 'Connect existing' : 'Create new'}
              </label>
            ))}
          </fieldset>
        )}
        <div>
          <Field label="Server name">
            <input
              className={inputClass}
              required
              value={name}
              placeholder="e.g. Research server"
              aria-describedby="server-name-help"
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
          <span id="server-name-help" className="block text-xs text-gray-500 dark:text-gray-400">
            Name shown in your server list.
          </span>
        </div>
        {provider && cloud && (
          <CredentialPicker
            key={provider.id}
            provider={provider}
            connections={connections}
            value={account}
            onChange={setAccount}
            error={accountError}
          />
        )}
        <SettingsSummary provider={provider} fields={providerSettings} />
        <SshKeySummary needed={signIn.needed} sshKey={signIn.key} install={!cloud} />
        <CredentialNotes
          selected={signIn.key}
          requireHostKeys={!registersHostKey}
          suppressUnverified={registersHostKey}
        />
        {resourceFields.length > 0 && (
          <Section title={cloud ? 'Cloud resource' : 'Server address'}>
            <div
              className={resourceFields.length === 2 ? 'grid gap-4 sm:grid-cols-2' : 'space-y-4'}
            >
              <ProviderFields
                fields={resourceFields}
                values={values}
                onChange={setValues}
                errors={fieldErrors}
              />
            </div>
          </Section>
        )}
        {templateFields.length > 0 && (
          <Section title="Machine template">
            <div className="grid gap-4 sm:grid-cols-2">
              <ProviderFields
                fields={templateFields}
                values={values}
                onChange={setValues}
                errors={fieldErrors}
              />
            </div>
          </Section>
        )}
        {!observeOnly && (
          <SandboxStorage
            prepared={preparedStorage}
            value={sandboxStoragePath}
            onChange={setSandboxStorageInput}
            error={fieldErrors.sandbox_storage_path}
            hint={
              providerId === 'cloudlab' && mode === 'provision'
                ? ` CloudLab's small-lan profile mounts its data disk at ${CLOUDLAB_DATA_MOUNT}; change this if your template mounts it elsewhere.`
                : ''
            }
          />
        )}
        {!observeOnly && provider && (!cloud || accessFields.length > 0) && (
          <Section title="SSH access">
            <div
              className={
                accessFields.length === 2 &&
                accessFields.every((field) => field.type !== 'textarea' && field.type !== 'json')
                  ? 'grid gap-4 sm:grid-cols-2'
                  : 'space-y-4'
              }
            >
              <ProviderFields
                fields={accessFields}
                values={values}
                onChange={setValues}
                errors={fieldErrors}
              />
            </div>
            {!cloud && (
              <>
                <p className="text-xs text-gray-500 dark:text-gray-400">
                  The server needs Ubuntu 22.04, 24.04 or 26.04 on x86-64 with KVM, and the SSH user
                  needs passwordless sudo. Add server checks the machine first and adds nothing
                  until it passes.
                </p>
                {accountError && (
                  <p role="alert" className="text-sm text-red-700 dark:text-red-300">
                    {accountError}
                  </p>
                )}
              </>
            )}
          </Section>
        )}
        {(advancedFields.length > 0 || canObserve) && (
          <Section title="Additional options">
            <div className="space-y-4">
              <ProviderFields
                fields={advancedFields}
                values={values}
                onChange={setValues}
                errors={fieldErrors}
              />
              {canObserve && (
                <label className="flex items-start gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={observeOnly}
                    onChange={(event) => setObserveOnly(event.target.checked)}
                  />
                  Only track this resource (skip server setup)
                </label>
              )}
            </div>
          </Section>
        )}
        {!deploymentConfigured && !observeOnly && (
          <div
            role="alert"
            className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-200"
          >
            <p>No server setup is configured. Configure it before this server can run sandboxes.</p>
            <Link
              className={`${buttonClass} mt-3 bg-white dark:bg-gray-900`}
              href={`${CREDENTIALS_SETUP}#${SETUP_SECTION}`}
            >
              Configure server setup
            </Link>
          </div>
        )}
        <ServerCheckNotice failed={failedCheck} />
        <div className="flex flex-wrap items-center justify-between gap-4 border-t border-gray-200 pt-4 dark:border-white/10">
          <p className="text-xs text-gray-500 dark:text-gray-400">
            {observeOnly
              ? 'Tracks status only. This resource cannot run sandboxes.'
              : 'Access checks and setup run automatically.'}
          </p>
          <button
            className={primaryClass}
            type="submit"
            disabled={!provider || settingsMissing || (!observeOnly && !deploymentConfigured)}
          >
            {submitLabel({ busy, checking, observeOnly, mode })}
          </button>
        </div>
      </fieldset>
      <ErrorNotice error={error} />
    </form>
  );
}
