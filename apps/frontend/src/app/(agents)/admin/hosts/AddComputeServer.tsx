'use client';

import Link from 'next/link';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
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
  type ComputeConnection,
  type ComputeField,
  type ComputeOperation,
  type ComputeProvider,
  type ServerRequest,
} from '@/lib/api/compute';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import { withinLimit } from '../adminReads';
import { CheckRow, EMPTY_VALUE, LINK_REACH, Notice } from '../console';
import type { ServerChoices } from '../reads/connections';
import { SERVERS_HREF } from '../serverName';
import { fromAddServer } from '../servers/add/fromAddServer';
import {
  forgetDraft,
  keepDraft,
  keptDraft,
  sentRequests,
  type ServerDraft,
} from '../servers/add/serverDraft';
import {
  changedSince,
  CLOUDLAB_DATA_MOUNT,
  serverOffer,
  type ServerOffer,
} from '../servers/add/serverOffer';
import { useChangedSettings } from '../servers/add/useChangedSettings';
import { addAccountHref } from '../settings/servers/addresses';
import { UNUSABLE } from '../settings/servers/connectionStates';
import { SETTING_LABEL, SETTING_ROW } from '../settings/settingRows';
import { CredentialNotes } from './ComputeCredentials';
import {
  inputClass,
  parseFields,
  ProviderFieldError,
  ProviderFields,
  revealInvalidControl,
  TEXT_LINK,
} from './compute-ui';
import ServerCheckNotice, { type FailedServerCheck } from './ServerCheckNotice';
import { FromSettings, KeyToInstall, SIGN_IN_KEY } from './SettingsSummary';

const OWN_SERVER = 'existing_ssh';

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
  account,
  state,
  onChange,
}: {
  provider: ComputeProvider;
  saved: ComputeConnection[];
  account: ComputeConnection | undefined;
  /** Whether it can be used, and what to do where not. */
  state?: (account: ComputeConnection) => ReactNode;
  onChange: (id: string) => void;
}) {
  const value = account?.id ?? '';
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
          <Link
            href={fromAddServer(addAccountHref(provider.id))}
            className={`${TEXT_LINK} ${LINK_REACH}`}
          >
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
              label: UNUSABLE[status] ? `${name} (${UNUSABLE[status]})` : name,
            })),
          ]}
        />
      </FormField>
      {account && state ? state(account) : <CredentialNotes selected={account} />}
    </>
  );
}

// An existing machine is checked before it is added: what to fix shows in the
// form, and no server is recorded until the check passes. The server it adds
// is checked again before anything is installed there.
async function checkBeforeAdding(
  body: ServerRequest,
  signal: AbortSignal,
): Promise<FailedServerCheck | null> {
  const { check } = await checkComputeServer(
    {
      provider_id: body.provider_id,
      configuration: body.configuration,
      deployment_profile: body.deployment_profile,
      sandbox_storage_path: body.sandbox_storage_path,
    },
    signal,
  );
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

/** What to send for this server, or the field that is wrong. */
function requestOf(offer: ServerOffer, draft: ServerDraft, requestId: string): ServerRequest {
  const configuration = parseFields(offer.asked, offer.values);
  const folder =
    draft.observeOnly || offer.preparedFolder ? null : parseSandboxStoragePath(offer.folder);
  if (offer.cloud && !offer.account) throw new Error(`Select a ${offer.provider.label} account.`);
  return {
    request_id: requestId,
    name: draft.name,
    provider_id: offer.provider.id,
    mode: offer.mode,
    // An existing machine names no key: it signs in with the one SSH key.
    ...(offer.account ? { connection_id: offer.account.id } : {}),
    configuration,
    ...(folder ? { sandbox_storage_path: folder } : {}),
  };
}

/** The control plane answered that it adds no server. Any other failure leaves that open. */
const isRefusal = (cause: unknown) =>
  cause instanceof APIError && cause.statusCode !== undefined && cause.statusCode < 500;

/** Fails where the server would now get anything else than the form shows. */
function refuseChanged(offer: ServerOffer, now: ServerOffer | null, button: string) {
  const changed = now ? changedSince(offer, now) : [];
  if (changed.length)
    throw new Error(
      `Nothing was sent, because this has changed: ${changed.join(', ')}. Press ${button} again to go on with what is shown now.`,
    );
  if (!now || now.provider.id !== offer.provider.id || now.blocked)
    throw new Error('Nothing was sent, because something this server needs is no longer there.');
}

/**
 * Adds one server with a saved cloud account and the one SSH key that new
 * servers accept, an existing machine included. What those need first is the
 * page's to say, over the form, since each part has a form of its own.
 */
export default function AddComputeServer({
  catalog,
  connections,
  reread,
  neededFirst,
  accountState,
  onObserveOnly,
  onOperation,
}: ServerChoices & {
  /** Reads what the server is made of once more, and shows it. */
  reread: () => Promise<ServerChoices>;
  /** What is missing for such a server, over the form. */
  neededFirst?: (server: { provider: ComputeProvider; observeOnly: boolean }) => ReactNode;
  accountState?: (account: ComputeConnection) => ReactNode;
  /** The server is only to be listed from now on, or no longer. */
  onObserveOnly?: (only: boolean) => void;
  onOperation: (operation: ComputeOperation, submitted: boolean) => void;
}) {
  const admin = useSignedInAccount();
  const form = useRef<HTMLFormElement>(null);
  const [draft, setDraft] = useState(() => keptDraft(admin));
  const latest = useRef(draft);
  // Kept at once: the next press may be a link that leaves the page.
  const edit = (patch: Partial<ServerDraft>) => {
    latest.current = { ...latest.current, ...patch };
    keepDraft(admin, latest.current);
    setDraft(latest.current);
    onObserveOnly?.(latest.current.observeOnly);
  };
  const { observeOnly } = draft;
  const offer = serverOffer({ catalog, connections }, draft);
  const { changed: changedSettings, accept } = useChangedSettings(offer, observeOnly);
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [failedCheck, setFailedCheck] = useState<FailedServerCheck | null>(null);
  /** Aborted when the page is left: a check stops there, and nothing is sent after it. */
  const stay = useRef(new AbortController());
  useEffect(() => {
    const page = new AbortController();
    stay.current = page;
    return () => page.abort();
  }, []);
  useEffect(() => {
    if (Object.keys(fieldErrors).length) {
      form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
    }
  }, [fieldErrors]);
  const forgetAnswers = () => {
    setError(null);
    setFieldErrors({});
    setFailedCheck(null);
  };
  /** A field was changed. Other values are another request. */
  const fill = (patch: Partial<ServerDraft>) => {
    edit({ ...patch, requests: {} });
    forgetAnswers();
  };

  if (!offer)
    return <Notice error>No way to add a server is turned on for this deployment.</Notice>;
  const { provider, providers, mode, cloud, asked, signIn } = offer;
  const label = submitLabel({ busy: false, checking: false, observeOnly, mode, cloud });
  const mainFields = asked.filter((field) => !field.advanced || field.required);
  const advancedFields = asked.filter((field) => field.advanced && !field.required);
  // A node that registers its host key at first boot is checked against that
  // key alone, so its SSH key needs no verified host keys. Every other node is
  // checked against the keys saved on the SSH key.
  const registersHostKey =
    asked.some((field) => field.key === 'host_key_source') &&
    offer.values.host_key_source === 'registration';
  const canObserve = mode === 'attach' && provider.capabilities.import;

  async function send(shown: ServerOffer) {
    const { signal: left } = stay.current;
    const action = observeOnly ? 'import' : 'deploy';
    // Kept after an ambiguous network result; repeated submits use the same intent.
    const requestId = latest.current.requests[action] ?? crypto.randomUUID();
    edit({ requests: { ...latest.current.requests, [action]: requestId } });
    const body = requestOf(shown, draft, requestId);
    const refuseIfChanged = async () => {
      const now = await withinLimit(() => reread(), left);
      if (!left.aborted) refuseChanged(shown, serverOffer(now, draft), label);
    };
    const added = (operation: ComputeOperation) => {
      forgetDraft(admin, requestId);
      if (!left.aborted) onOperation(operation, true);
    };
    await refuseIfChanged();
    if (left.aborted) return;
    accept();
    // Sending a request ID again recovers its server without checking the machine again: the first
    // send may already hold the setup a new check would need.
    if (!cloud && !observeOnly && !sentRequests.has(requestId)) {
      setChecking(true);
      const failed = await checkBeforeAdding(body, left);
      // The check can take a minute, and the server has to get the key that was checked.
      if (!failed) await refuseIfChanged();
      if (left.aborted) return;
      setChecking(false);
      if (failed) {
        setFailedCheck(failed);
        return;
      }
    }
    sentRequests.add(requestId);
    try {
      added((await (observeOnly ? importComputeResource : createComputeServer)(body)).operation);
    } catch (cause) {
      // A lost response does not justify creating a second resource. Ask by the
      // stable request ID before allowing a retry with the same payload.
      const found = await getComputeOperations(requestId).catch(() => null);
      const operation = found?.operations.find((item) => item.request_id === requestId);
      if (!operation) {
        if (isRefusal(cause)) sentRequests.delete(requestId);
        throw cause;
      }
      added(operation);
    }
  }

  async function submit(shown: ServerOffer) {
    if (busy) return;
    setBusy(true);
    forgetAnswers();
    try {
      await send(shown);
    } catch (cause) {
      const message = getErrorMessage(cause);
      if (cause instanceof ProviderFieldError) {
        // The field takes the focus, which it cannot while it is folded away.
        if (advancedFields.some(({ key }) => key === cause.field)) edit({ moreOpen: true });
        setFieldErrors({ [cause.field]: message });
      } else setError(message);
    } finally {
      setBusy(false);
      setChecking(false);
    }
  }

  const providerFields = (group: ComputeField[]) => (
    <ProviderFields
      fields={group}
      values={offer.values}
      onChange={(next) =>
        fill({
          values: Object.fromEntries(
            Object.entries(next).filter(
              ([key, value]) => key in draft.values || value !== offer.values[key],
            ),
          ),
        })
      }
      errors={fieldErrors}
    />
  );
  return (
    <div className="max-w-[736px] space-y-9">
      {neededFirst?.({ provider, observeOnly })}
      <form
        ref={form}
        onInvalid={revealInvalidControl}
        onSubmit={(event) => {
          event.preventDefault();
          void submit(offer);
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
                items={providers.map(({ id, label: name }) => ({
                  value: id,
                  label: id === OWN_SERVER ? 'Own server' : name,
                }))}
                value={provider.id}
                onChange={(id) =>
                  fill({ providerId: id, mode: null, observeOnly: false, values: {}, account: '' })
                }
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
                  onChange={(next) => fill({ mode: next, observeOnly: false })}
                />
              </Row>
            )}
            <FormField layout="setting" label="Name">
              <input
                className={inputClass}
                required
                value={draft.name}
                autoComplete="off"
                onChange={(event) => fill({ name: event.target.value })}
              />
            </FormField>
            {cloud && (
              <AccountField
                provider={provider}
                saved={offer.accounts}
                account={offer.account}
                state={accountState}
                onChange={(account) => fill({ account })}
              />
            )}
            {providerFields(mainFields.filter((field) => !field.section))}
            {providerFields(mainFields.filter((field) => field.section === 'template'))}
            {!observeOnly &&
              providerFields(mainFields.filter((field) => field.section === 'access'))}
            {!observeOnly && (
              <SandboxStorage
                prepared={offer.preparedFolder}
                value={offer.folder}
                onChange={(folder) => fill({ folder })}
                error={fieldErrors.sandbox_storage_path}
                about={
                  provider.id === 'cloudlab' && mode === 'provision'
                    ? ` CloudLab’s small-lan profile mounts its data disk at ${CLOUDLAB_DATA_MOUNT}.`
                    : ''
                }
              />
            )}
          </Section>
          {cloud ? (
            <FromSettings
              provider={provider}
              fields={offer.saved}
              signIn={signIn}
              changed={changedSettings}
            />
          ) : (
            <KeyToInstall sshKey={signIn.key} changed={changedSettings.includes(SIGN_IN_KEY)} />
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
              open={draft.moreOpen}
              onOpenChange={(moreOpen) => edit({ moreOpen })}
            >
              <div className="mt-1">
                {canObserve && (
                  <CheckRow
                    label="Only list it"
                    about="Nothing is installed, and it cannot run sandboxes."
                    checked={observeOnly}
                    onChange={(event) => fill({ observeOnly: event.target.checked })}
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
          <Link
            href={SERVERS_HREF}
            className={buttonClass('ghost')}
            onNavigate={() => {
              stay.current.abort();
              forgetDraft(admin);
            }}
          >
            Cancel
          </Link>
          <Button type="submit" look="primary" disabled={offer.blocked} busy={busy}>
            {submitLabel({ busy, checking, observeOnly, mode, cloud })}
          </Button>
        </div>
      </form>
    </div>
  );
}
