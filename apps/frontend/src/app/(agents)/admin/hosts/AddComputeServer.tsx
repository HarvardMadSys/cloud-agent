'use client';

import Link from 'next/link';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { Button, buttonClass } from '@/components/ui/Button';
import { Disclosure } from '@/components/ui/Disclosure';
import { FormField } from '@/components/ui/FormField';
import { Section } from '@/components/ui/Section';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { Select } from '@/components/ui/Select';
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

import { CheckRow, EMPTY_VALUE, Notice } from '../console';
import { SERVERS_HREF } from '../serverName';
import { addAccountHref } from '../settings/servers/addresses';
import { SETTING_LABEL, SETTING_ROW } from '../settings/settingRows';
import { credentialChoice, CredentialNotes } from './ComputeCredentials';
import {
  initialFields,
  inputClass,
  LINK_REACH,
  parseFields,
  ProviderFieldError,
  ProviderFields,
  revealInvalidControl,
  TEXT_LINK,
} from './compute-ui';
import ServerCheckNotice, { type FailedServerCheck } from './ServerCheckNotice';
import { FromSettings, KeyToInstall, missingSettings, signInKey } from './SettingsSummary';

// Where CloudLab's small-lan profile, and deploy/cloudlab/cloud-agent-node.py,
// mount a new experiment's data disk unless told otherwise.
const CLOUDLAB_DATA_MOUNT = '/mydata';

const OWN_SERVER = 'existing_ssh';

function firstMode(provider: ComputeProvider | undefined): 'attach' | 'provision' {
  return provider?.modes.includes('provision') ? 'provision' : 'attach';
}

function defaultSandboxStoragePath(providerId: string, mode: 'attach' | 'provision'): string {
  return providerId === 'cloudlab' && mode === 'provision' ? CLOUDLAB_DATA_MOUNT : '';
}

function parseSandboxStoragePath(value: string): string {
  const path = value.trim();
  const invalid = (message: string): never => {
    throw new ProviderFieldError('sandbox_storage_path', message);
  };
  if (!path) return invalid('The folder for sandboxes is required.');
  if (path.length > 4096) {
    return invalid('The folder for sandboxes must be 4096 characters or fewer.');
  }
  if (!/^\/[A-Za-z0-9/_-]*$/.test(path) || path.includes('//')) {
    return invalid(
      'The folder for sandboxes must be an absolute path using letters, numbers, /, _ or - with no repeated separators.',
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
      'The folder for sandboxes must point to a dedicated mounted data disk outside system and service directories.',
    );
  }
  return normalized;
}

/** What a machine that is not created for this server has to have already. */
const MACHINE_NEEDS =
  'The server needs Ubuntu 22.04, 24.04 or 26.04 on x86-64 with KVM, and the SSH user needs sudo without a password.';

/**
 * Where the server keeps sandboxes, workspaces and session data: asked, or
 * shown when the node prepares it itself at first boot.
 */
function SandboxStorage({
  prepared,
  value,
  onChange,
  error,
  about,
}: {
  prepared: string | null;
  value: string;
  onChange: (value: string) => void;
  error?: string;
  /** Where this provider's own template mounts its data disk. */
  about: string;
}) {
  if (prepared)
    return (
      <Row label="Folder for sandboxes">
        <span className="font-mono text-sm leading-6 text-foreground">{prepared}</span>
      </Row>
    );
  return (
    <FormField
      layout="setting"
      label="Folder for sandboxes"
      hint="An absolute path to a mount point of its own on this server."
      about={
        <>
          Sandboxes, workspaces and session data are stored there. On a machine with one disk, bind
          a folder onto itself in /etc/fstab.{about}
        </>
      }
      error={error}
      announceError
    >
      <input
        className={inputClass}
        required
        maxLength={4096}
        value={value}
        placeholder="/mnt/data"
        autoComplete="off"
        spellCheck={false}
        onChange={(event) => onChange(event.target.value)}
      />
    </FormField>
  );
}

/** A row like a field's, for what is not one input. */
function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={SETTING_ROW}>
      <span className={SETTING_LABEL}>{label}</span>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

/** The saved account a cloud server is leased with. `NeededFirst` adds one where none is. */
function AccountField({
  provider,
  saved,
  value,
  onChange,
}: {
  provider: ComputeProvider;
  saved: ComputeConnection[];
  value: string;
  onChange: (id: string) => void;
}) {
  if (saved.length === 0)
    return (
      <Row label="Account">
        <span className={`text-sm leading-6 ${EMPTY_VALUE}`}>None yet</span>
      </Row>
    );
  return (
    <>
      <FormField
        layout="setting"
        label="Account"
        hint={
          <Link href={addAccountHref(provider.id)} className={`${TEXT_LINK} ${LINK_REACH}`}>
            Add another account
          </Link>
        }
      >
        <Select
          className={inputClass}
          required
          value={value}
          onValueChange={onChange}
          options={[
            ...(value ? [] : [{ value: '', label: 'Select…' }]),
            ...saved.map(({ id, name, status }) => ({
              value: id,
              label: status === 'rejected' ? `${name} (refused)` : name,
            })),
          ]}
        />
      </FormField>
      <CredentialNotes selected={saved.find(({ id }) => id === value)} />
    </>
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
  cloud,
}: {
  busy: boolean;
  checking: boolean;
  observeOnly: boolean;
  mode: 'attach' | 'provision';
  cloud: boolean;
}): string {
  if (checking) return 'Checking…';
  if (busy) return 'Adding…';
  if (observeOnly) return 'Add to the list';
  if (!cloud) return 'Check and add';
  return mode === 'provision' ? 'Create server' : 'Connect server';
}

/**
 * Adds one server with a saved cloud account and the one SSH key that new
 * servers accept, an existing machine included. What those need first is the
 * page's to say, over the form, since each part has a form of its own.
 */
export default function AddComputeServer({
  catalog,
  connections,
  neededFirst,
  onOperation,
}: {
  catalog: ComputeCatalog;
  connections: ComputeConnection[];
  /** What is missing for such a server, over the form. */
  neededFirst?: (server: { provider: ComputeProvider; observeOnly: boolean }) => ReactNode;
  onOperation: (operation: ComputeOperation, submitted: boolean) => void;
}) {
  const form = useRef<HTMLFormElement>(null);
  // Providers first, then the machine an administrator brings.
  const providers = [...catalog.providers].sort(
    (a, b) => Number(a.id === OWN_SERVER) - Number(b.id === OWN_SERVER),
  );
  const [providerId, setProviderId] = useState(providers[0]?.id ?? '');
  const provider = catalog.providers.find((item) => item.id === providerId);
  const [mode, setMode] = useState(() => firstMode(provider));
  const [name, setName] = useState('');
  // Null until the administrator types one: a new CloudLab experiment's disk
  // is where small-lan mounts it, and that follows the server type until then.
  const [sandboxStorageInput, setSandboxStorageInput] = useState<string | null>(null);
  const sandboxStoragePath = sandboxStorageInput ?? defaultSandboxStoragePath(providerId, mode);
  // A node the provider creates may prepare its own storage: nothing to ask.
  const preparedStorage = (mode === 'provision' && provider?.provision_storage_path) || null;
  const accountsOf = (owner?: ComputeProvider) =>
    connections.filter((item) => item.provider_id === owner?.id);
  const [account, setAccount] = useState(() => credentialChoice('', accountsOf(provider)));
  const deploymentConfigured = catalog.deployment_profiles.length > 0;
  const [values, setValues] = useState(() => initialFields(provider?.fields ?? []));
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [failedCheck, setFailedCheck] = useState<FailedServerCheck | null>(null);
  const [observeOnly, setObserveOnly] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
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
  const cloud = provider?.id !== OWN_SERVER;
  const accounts = accountsOf(provider);
  const accountId = credentialChoice(account, accounts);
  const canObserve = mode === 'attach' && provider?.capabilities.import;
  const changed = () => {
    requestIds.current = {};
    setError(null);
    setFieldErrors({});
    setFailedCheck(null);
  };
  useEffect(() => {
    if (Object.keys(fieldErrors).length) {
      form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
    }
  }, [fieldErrors]);

  /** The saved cloud account chosen for this server. */
  function chosen(owner: ComputeProvider): string {
    const saved = accountsOf(owner);
    const id = credentialChoice(account, saved);
    if (!id) {
      const what = `a ${owner.label} account`;
      throw new Error(saved.length ? `Select ${what}.` : `Add ${what} first.`);
    }
    return id;
  }

  async function submit() {
    if (busy || !provider) return;
    setBusy(true);
    setError(null);
    setFieldErrors({});
    setFailedCheck(null);
    const action = observeOnly ? 'import' : 'deploy';
    const requestId = requestIds.current[action] ?? crypto.randomUUID();
    requestIds.current[action] = requestId;
    let readingFields = true;
    let submitted = false;
    try {
      if (!observeOnly && !deploymentConfigured) {
        throw new Error('Prepare servers first.');
      }
      const configuration = parseFields(fields, values);
      const storagePath =
        observeOnly || preparedStorage ? undefined : parseSandboxStoragePath(sandboxStoragePath);
      readingFields = false;
      // An existing machine names no key: it signs in with the one SSH key.
      const connectionId = cloud ? chosen(provider) : undefined;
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
        setChecking(true);
        const failed = await checkBeforeAdding(body);
        setChecking(false);
        if (failed) {
          setFailedCheck(failed);
          return;
        }
      }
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
      if (readingFields && error instanceof ProviderFieldError) {
        // The field takes the focus, which it cannot while it is folded away.
        if (advancedFields.some(({ key }) => key === error.field)) setMoreOpen(true);
        setFieldErrors({ [error.field]: message });
      } else setError(message);
    } finally {
      setBusy(false);
      setChecking(false);
    }
  }

  const choose = (next: ComputeProvider) => {
    setProviderId(next.id);
    setMode(firstMode(next));
    setObserveOnly(false);
    setValues(initialFields(next.fields));
    setAccount(credentialChoice('', accountsOf(next)));
  };
  const providerFields = (group: ComputeField[]) => (
    <ProviderFields fields={group} values={values} onChange={setValues} errors={fieldErrors} />
  );
  const blocked =
    settingsMissing || (cloud && accounts.length === 0) || (!observeOnly && !deploymentConfigured);

  if (!provider)
    return <Notice error>No way to add a server is turned on for this deployment.</Notice>;
  return (
    <div className="max-w-[736px] space-y-9">
      {neededFirst?.({ provider, observeOnly })}
      <form
        ref={form}
        onInvalid={revealInvalidControl}
        onChange={changed}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <fieldset disabled={busy} className="m-0 mb-8 min-w-0 space-y-9 border-0 p-0">
          <Section title="Server" about={cloud ? undefined : MACHINE_NEEDS}>
            <Row label="Where">
              <SegmentedControl
                kind="radio"
                layout="fill"
                name="provider"
                label="Where"
                items={providers.map(({ id, label }) => ({
                  value: id,
                  label: id === OWN_SERVER ? 'Own server' : label,
                }))}
                value={provider.id}
                onChange={(id) => {
                  const next = providers.find((item) => item.id === id);
                  if (next) choose(next);
                }}
              />
            </Row>
            {provider.modes.length > 1 && (
              <Row label="Which">
                <SegmentedControl
                  kind="radio"
                  layout="fill"
                  name="mode"
                  label="Which"
                  items={[
                    { value: 'provision' as const, label: 'A new one' },
                    { value: 'attach' as const, label: 'One I have' },
                  ]}
                  value={mode}
                  onChange={(next) => {
                    setMode(next);
                    setObserveOnly(false);
                  }}
                />
              </Row>
            )}
            <FormField layout="setting" label="Name">
              <input
                className={inputClass}
                required
                value={name}
                autoComplete="off"
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>
            {cloud && (
              <AccountField
                provider={provider}
                saved={accounts}
                value={accountId}
                onChange={(id) => {
                  setAccount(id);
                  changed();
                }}
              />
            )}
            {providerFields(resourceFields)}
            {providerFields(templateFields)}
            {!observeOnly && providerFields(accessFields)}
            {!observeOnly && (
              <SandboxStorage
                prepared={preparedStorage}
                value={sandboxStoragePath}
                onChange={setSandboxStorageInput}
                error={fieldErrors.sandbox_storage_path}
                about={
                  providerId === 'cloudlab' && mode === 'provision'
                    ? ` CloudLab’s small-lan profile mounts its data disk at ${CLOUDLAB_DATA_MOUNT}.`
                    : ''
                }
              />
            )}
          </Section>
          {cloud ? (
            <FromSettings provider={provider} fields={providerSettings} signIn={signIn} />
          ) : (
            <KeyToInstall sshKey={signIn.key} />
          )}
          <CredentialNotes
            selected={signIn.key}
            requireHostKeys={!registersHostKey}
            suppressUnverified={registersHostKey}
          />
          {(advancedFields.length > 0 || canObserve) && (
            <Disclosure
              summary="More options"
              summaryClassName="text-sm font-medium text-foreground"
              open={moreOpen}
              onOpenChange={setMoreOpen}
            >
              <div className="mt-1">
                {canObserve && (
                  <CheckRow
                    label="Only list it"
                    about="Nothing is installed, and it cannot run sandboxes."
                    checked={observeOnly}
                    onChange={(event) => setObserveOnly(event.target.checked)}
                  />
                )}
                {providerFields(advancedFields)}
              </div>
            </Disclosure>
          )}
          <ServerCheckNotice failed={failedCheck} />
        </fieldset>
        <Notice error className="my-3">
          {error}
        </Notice>
        {/* Outside the fieldset: disabled with the fields, the button pressed would lose focus. */}
        <div className="flex justify-end gap-2 border-t border-border pt-4">
          <Link href={SERVERS_HREF} className={buttonClass('ghost')}>
            Cancel
          </Link>
          <Button type="submit" look="primary" disabled={blocked} busy={busy}>
            {submitLabel({ busy, checking, observeOnly, mode, cloud })}
          </Button>
        </div>
      </form>
    </div>
  );
}
