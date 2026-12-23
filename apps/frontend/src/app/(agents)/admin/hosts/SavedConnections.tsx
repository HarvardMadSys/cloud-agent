'use client';

import { StatusText } from '@/components/ui/StatusText';
import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { ConfirmInline } from '@/components/ui/ConfirmInline';
import { Disclosing, DisclosingSlot } from '@/components/ui/Disclosing';
import { MovingRows } from '@/components/ui/MovingRows';
import { FormField } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';
import {
  generateComputeSshKey,
  getCloudLabAutoscaling,
  getComputeAutomaticSetup,
  getComputeConnections,
  getComputeServers,
  removeComputeConnection,
  validateComputeConnection,
  type ComputeCatalog,
  type ComputeConnection,
  type ComputeProvider,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { SECTION_HEADING } from '@/components/ui/Section';

import { ReadNotice } from '../ReadNotice';
import ComputeConnectionForm from './ComputeConnectionForm';
import {
  credentialLabel,
  CredentialFields,
  initialCredential,
  saveNewCredential,
} from './ComputeCredentials';
import { buttonClass, inputClass, primaryClass, Reasons, WARNING_TEXT } from './compute-ui';
import { adminKept, useAgainAfterChange } from '../adminKept';
import { Notice } from '../console';
import { SUBGROUP_HEADING } from '../settings/settingRows';
import SshKeyFacts from './SshKeyFacts';
import SshKeyName from './SshKeyName';

// The `data-focus` of the list's heading, and of each Remove.
const HEADING = 'heading';
const removeOf = (id: string) => `remove:${id}`;
// While a request is sent its controls are aria-disabled, not disabled: a
// browser takes focus from a disabled button, the one just pressed.
const BUSY = 'aria-disabled:cursor-not-allowed aria-disabled:opacity-50';
const SSH = 'existing_ssh';
// What `adding` holds while Generate SSH key's form is open.
const GENERATE = 'generate-ssh-key';
// The two groups' headings, which also name their lists.
const ACCOUNTS_HEADING = 'compute-accounts-heading';
const KEYS_HEADING = 'compute-ssh-keys-heading';

interface Saved {
  connections: ComputeConnection[];
  /** What uses each account or key, by connection ID. */
  users: Map<string, Set<string>>;
}

/** What the list last said: a check's answer, a save or a removal. */
interface Notice {
  text: string;
  /** The connection a refusal belongs to: it is shown on that row as an alert. */
  refused?: string;
}

/**
 * The saved accounts and SSH keys, with what uses each. The control plane
 * refuses to remove one that a server's records or the auto-scaling policy
 * name, so a server keeps its accounts until it is removed from the
 * inventory, even after it has ended. Server setup names the control-plane
 * machine's key for its next run, and the control plane refuses to remove that
 * key too. An auto-scaling or setup read that fails names nothing: the control
 * plane still refuses what either uses.
 */
async function readSaved(signal: AbortSignal): Promise<Saved> {
  const [connections, servers, autoscaling, setup] = await Promise.all([
    getComputeConnections(signal),
    getComputeServers(signal),
    getCloudLabAutoscaling(signal).catch(() => null),
    getComputeAutomaticSetup(signal).catch(() => null),
  ]);
  const users = new Map<string, Set<string>>();
  const record = (id: string | null | undefined, user: string) => {
    if (id) users.set(id, (users.get(id) ?? new Set<string>()).add(user));
  };
  for (const server of servers.allocations) {
    record(server.connection_id, server.name);
    record(server.ssh_connection_id, server.name);
  }
  record(autoscaling?.policy.connection_id, 'auto-scaling');
  record(setup?.defaults?.control.connection_id, 'Server setup');
  return { connections: connections.connections, users };
}

const savedAccounts = adminKept('saved-accounts', readSaved);

/**
 * What uses each connection, with the one SSH key every new server signs in
 * with. The catalog names it, so the list follows a change to it whenever the
 * page reads the catalog again.
 */
function withSignInKeys(
  users: Map<string, Set<string>>,
  catalog: ComputeCatalog,
): Map<string, Set<string>> {
  const all = new Map([...users].map(([id, names]) => [id, new Set(names)]));
  const id = catalog.ssh_connection_id;
  if (id) all.set(id, new Set(['every new server', ...(all.get(id) ?? [])]));
  return all;
}

const STATUS_TONES: Record<string, 'success' | 'error'> = {
  verified: 'success',
  rejected: 'error',
};

function statusText(connection: ComputeConnection): string {
  if (connection.status === 'verified') return 'Verified';
  if (connection.status === 'rejected') return 'Rejected';
  return 'Not checked yet';
}

/** The providers whose accounts can be added here, and the SSH key provider. */
function addable(catalog: ComputeCatalog): { clouds: ComputeProvider[]; ssh?: ComputeProvider } {
  if (!catalog.secret_store_configured) return { clouds: [] };
  return {
    clouds: catalog.providers.filter((provider) => provider.id !== SSH),
    ssh: catalog.providers.find((provider) => provider.id === SSH),
  };
}

/**
 * Every cloud account and SSH key, in one place: add one, check it, edit it,
 * and remove one nothing uses. Add server, auto-scaling and Server setup only
 * choose from these. Accounts and keys are listed apart, each kind with what
 * it is for, because they do different jobs: an account asks a provider for
 * servers, a key signs in to a machine.
 */
export default function SavedConnections({
  catalog,
  adding: firstAdding = null,
  revision = 0,
  onChanged,
}: {
  catalog: ComputeCatalog;
  /** A provider whose add form opens at once, as Add server's link asks. */
  adding?: string | null;
  /**
   * Changed when Server setup adds its key or saves a setup that uses one:
   * the list reads the accounts and what uses them again.
   */
  revision?: number;
  /** After an account or key is added, changed, checked or removed. */
  onChanged?: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const { clouds, ssh } = addable(catalog);
  const known = (id: string | null) =>
    id !== null && (id === ssh?.id || clouds.some((provider) => provider.id === id));
  const [adding, setAdding] = useState<string | null>(known(firstAdding) ? firstAdding : null);
  return (
    <div className="space-y-4">
      <div className="border-b border-border pb-3">
        <h2 ref={heading} tabIndex={-1} className={`ui-focus-ring rounded ${SECTION_HEADING}`}>
          Accounts & SSH keys
        </h2>
        <p className="text-xs leading-5 text-secondary">
          Add each once and check it: Add server, auto-scaling and Server setup only choose from
          these. One can be removed once nothing uses it; a server uses its account and SSH key
          until it is removed from the inventory, even after it has ended.
        </p>
      </div>
      {!catalog.secret_store_configured && (
        <p className={WARNING_TEXT}>
          Set the compute credential encryption key, under Settings → Operations → Advanced, to add
          accounts and SSH keys.
        </p>
      )}
      <ConnectionList
        catalog={catalog}
        heading={heading}
        adding={adding}
        clouds={clouds}
        ssh={ssh}
        revision={revision}
        onAdding={setAdding}
        onChanged={onChanged}
      />
    </div>
  );
}

/** A group's heading and what its kind of credential is for. */
function GroupHeading({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <h3 id={id} className={`pt-0 ${SUBGROUP_HEADING}`}>
        {title}
      </h3>
      <div className="space-y-2 text-xs leading-5 text-secondary">{children}</div>
    </div>
  );
}

function SshKeysIntro() {
  return (
    <>
      <p>
        The private keys Cloud Agent can sign in to machines with. Every server and this node sign
        in with the one chosen under SSH key above. Generate SSH key makes a new one here, so no
        private key is pasted; Add SSH key saves one you already have.
      </p>
      <ul className="list-disc space-y-1 pl-5">
        <li>
          <strong className="font-medium text-foreground">Public key</strong>: a machine accepts the
          key once this is in the SSH user’s ~/.ssh/authorized_keys. A new CloudLab or Chameleon
          server gets it when it is created; on a machine you already have, add it yourself.
        </li>
        <li>
          <strong className="font-medium text-foreground">Verified host keys</strong>: how Cloud
          Agent knows a machine is the one you mean. A new CloudLab or Chameleon server registers
          its own at first boot; for Server setup and a machine you already have, save that
          machine’s host keys on the key with Edit.
        </li>
        <li>
          <strong className="font-medium text-foreground">Check</strong> only makes sure the private
          key loads; it signs in nowhere.
        </li>
      </ul>
    </>
  );
}

/** The saved accounts, read again at each `revision`; the list stays shown while it is read. */
function useSavedAccounts(revision: number) {
  const account = useSignedInAccount();
  // What the last visit read, until it is read again.
  const [saved, setSaved] = useState<Saved | null>(() => savedAccounts.last(account));
  const [error, setError] = useState<string | null>(null);
  const [changes, setChanges] = useState(0);
  useAgainAfterChange(() => setChanges((value) => value + 1));
  useEffect(() => {
    let left = false;
    savedAccounts
      .read(account)
      .then((value) => {
        if (left) return;
        setSaved(value);
        setError(null);
      })
      .catch((cause) => left || setError(getErrorMessage(cause)));
    return () => {
      left = true;
    };
  }, [account, changes, revision]);
  const retry = () => {
    setError(null);
    setChanges((value) => value + 1);
  };
  return { saved, setSaved, loadError: error, retry };
}

function ConnectionList({
  catalog,
  heading,
  adding,
  clouds,
  ssh,
  revision,
  onAdding,
  onChanged,
}: {
  catalog: ComputeCatalog;
  heading: RefObject<HTMLHeadingElement | null>;
  adding: string | null;
  clouds: ComputeProvider[];
  ssh?: ComputeProvider;
  revision: number;
  onAdding: (providerId: string | null) => void;
  onChanged?: () => void;
}) {
  const { saved, setSaved, loadError, retry } = useSavedAccounts(revision);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);

  // Once the row whose Remove was pressed is gone, focus moves to the next
  // row's Remove, else the one before, else the list's heading; after Cancel,
  // back to its Remove: the `data-focus` named here. Focus moved elsewhere
  // meanwhile stays.
  const list = useRef<HTMLDivElement>(null);
  const [refocus, setRefocus] = useState<string | null>(null);
  useEffect(() => {
    if (refocus === null) return;
    setRefocus(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const targets = list.current?.querySelectorAll<HTMLElement>('[data-focus]') ?? [];
    const target =
      refocus === HEADING
        ? heading.current
        : [...targets].find((control) => control.dataset.focus === refocus);
    target?.focus();
  }, [heading, refocus]);

  if (!saved) {
    if (loadError) return <ReadNotice error={loadError} onRetry={retry} className="my-3" />;
    return <LoadingLine>Loading accounts and SSH keys…</LoadingLine>;
  }
  // Accounts, then keys, each in the order the control plane lists them.
  const accounts = saved.connections.filter((item) => item.provider_id !== SSH);
  const keys = saved.connections.filter((item) => item.provider_id === SSH);
  const users = withSignInKeys(saved.users, catalog);
  const removable = [...accounts, ...keys].filter((item) => !users.has(item.id));
  const replace = (connection: ComputeConnection) =>
    setSaved(
      (current) =>
        current && {
          ...current,
          connections: current.connections.some((item) => item.id === connection.id)
            ? current.connections.map((item) => (item.id === connection.id ? connection : item))
            : [connection, ...current.connections],
        },
    );

  // Check an account or key with its provider. A save is always followed by
  // one, so what was saved is known to work, or why not is shown at once. A
  // check that passes verifies it; one the provider refuses is recorded on it.
  const check = async (connection: ComputeConnection, afterSave = false) => {
    setBusy(connection.id);
    setError(null);
    setNotice(null);
    try {
      const result = await validateComputeConnection(connection.id);
      replace(result.connection);
      setNotice({
        text: `${connection.name} ${afterSave ? 'was saved and verified' : 'is verified'}.`,
      });
    } catch (cause) {
      const after = afterSave ? ' was saved, but it' : '';
      setNotice({
        text: `${connection.name}${after} did not pass its check: ${getErrorMessage(cause)}`,
        refused: connection.id,
      });
      const fresh = await getComputeConnections()
        .then(({ connections }) => connections.find((item) => item.id === connection.id))
        .catch(() => undefined);
      if (fresh) replace(fresh);
    } finally {
      setBusy(null);
      onChanged?.();
    }
  };

  const toggle = (id: string | null) => {
    if (busy) return;
    if (id === null && confirming) setRefocus(removeOf(confirming));
    setConfirming(id);
    setError(null);
  };
  const remove = async (connection: ComputeConnection) => {
    if (busy) return;
    const index = removable.indexOf(connection);
    const next = removable[index + 1] ?? removable[index - 1];
    setBusy(connection.id);
    setError(null);
    setNotice(null);
    try {
      await removeComputeConnection(connection.id, connection.revision);
      setSaved(
        (current) =>
          current && {
            ...current,
            connections: current.connections.filter((item) => item.id !== connection.id),
          },
      );
      setConfirming(null);
      setNotice({ text: `${connection.name} was removed.` });
      setRefocus(next ? removeOf(next.id) : HEADING);
      onChanged?.();
    } catch (cause) {
      setError(getErrorMessage(cause));
    } finally {
      setBusy(null);
    }
  };

  const added = (connection: ComputeConnection) => {
    onAdding(null);
    replace(connection);
    void check(connection, true);
  };
  const addForm = (providerId: string) => (
    <AddConnectionForm
      key={providerId}
      catalog={catalog}
      providerId={providerId}
      clouds={clouds}
      onProvider={onAdding}
      onCancel={() => onAdding(null)}
      onAdded={added}
    />
  );
  const rows = (items: ComputeConnection[], labelledBy: string, empty: string) => (
    <MovingRows
      as="ul"
      rows={items.map((connection) => connection.id)}
      aria-labelledby={labelledBy}
      className={items.length ? 'divide-y divide-border/60 border-t border-border/60' : ''}
    >
      {items.length === 0 ? (
        <li>
          <EmptyState>{empty}</EmptyState>
        </li>
      ) : null}
      {items.map((connection) => (
        <ConnectionRow
          key={connection.id}
          catalog={catalog}
          connection={connection}
          users={users.get(connection.id)}
          confirming={confirming === connection.id}
          editing={editing === connection.id}
          busy={busy}
          error={confirming === connection.id ? error : null}
          refusal={notice?.refused === connection.id ? notice.text : null}
          onToggle={() => toggle(confirming === connection.id ? null : connection.id)}
          onConfirm={() => void remove(connection)}
          onCancel={() => toggle(null)}
          onCheck={() => void check(connection)}
          onEdit={(open) => {
            setEditing(open ? connection.id : null);
            setNotice(null);
          }}
          onSaved={(changed) => {
            setEditing(null);
            replace(changed);
            void check(changed, true);
          }}
        />
      ))}
    </MovingRows>
  );

  return (
    <div ref={list} className="space-y-6">
      <ReadNotice error={loadError} stale onRetry={retry} className="my-3" />
      <div className="space-y-3">
        <GroupHeading id={ACCOUNTS_HEADING} title="Cloud accounts">
          <p>
            Let Cloud Agent create, renew and release servers with a cloud provider. Check asks the
            provider whether it accepts the account.
          </p>
        </GroupHeading>
        {adding === null && clouds.length > 0 && (
          <button className={buttonClass} type="button" onClick={() => onAdding(clouds[0].id)}>
            Add account
          </button>
        )}
        <DisclosingSlot>
          {adding !== null && adding !== GENERATE && adding !== ssh?.id ? addForm(adding) : null}
        </DisclosingSlot>
        {rows(accounts, ACCOUNTS_HEADING, 'No cloud accounts are saved.')}
      </div>
      <div className="space-y-3">
        <GroupHeading id={KEYS_HEADING} title="SSH keys">
          <SshKeysIntro />
        </GroupHeading>
        {adding === null && ssh && (
          <div className="flex flex-wrap gap-2">
            <button className={buttonClass} type="button" onClick={() => onAdding(GENERATE)}>
              Generate SSH key
            </button>
            <button className={buttonClass} type="button" onClick={() => onAdding(ssh.id)}>
              Add SSH key
            </button>
          </div>
        )}
        <DisclosingSlot>
          {adding === GENERATE ? (
            <GenerateKeyForm onCancel={() => onAdding(null)} onAdded={added} />
          ) : ssh && adding === ssh.id ? (
            addForm(ssh.id)
          ) : null}
        </DisclosingSlot>
        {rows(keys, KEYS_HEADING, 'No SSH keys are saved.')}
      </div>
      {notice && !notice.refused && (
        <p role="status" className="text-sm leading-6 text-secondary">
          {notice.text}
        </p>
      )}
    </div>
  );
}

/** Add one cloud account, or one SSH key; the list checks it once it is saved. */
function AddConnectionForm({
  catalog,
  providerId,
  clouds,
  onProvider,
  onCancel,
  onAdded,
}: {
  catalog: ComputeCatalog;
  providerId: string;
  clouds: ComputeProvider[];
  onProvider: (providerId: string) => void;
  onCancel: () => void;
  onAdded: (connection: ComputeConnection) => void;
}) {
  const provider = catalog.providers.find((item) => item.id === providerId)!;
  const ssh = provider.id === SSH;
  const title = ssh ? 'Add SSH key' : 'Add account';
  const suggested = ssh ? 'SSH key' : `${provider.label} account`;
  const [draft, setDraft] = useState(() => initialCredential(provider, []));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    form.current?.scrollIntoView?.({ block: 'nearest' });
    form.current?.querySelector<HTMLElement>('input, textarea, button')?.focus();
  }, []);
  return (
    <form
      ref={form}
      aria-label={title}
      className="border-t border-border/60 pt-3.5"
      onSubmit={async (event) => {
        event.preventDefault();
        if (busy) return;
        setBusy(true);
        setError(null);
        try {
          onAdded(await saveNewCredential(provider, draft, suggested));
        } catch (cause) {
          setError(getErrorMessage(cause));
          setBusy(false);
        }
      }}
    >
      <h3 className={SECTION_HEADING}>{title}</h3>
      <fieldset disabled={busy} className="m-0 min-w-0 border-0 p-0">
        {!ssh && clouds.length > 1 && (
          <FormField layout="setting" label="Provider">
            <Select
              className={inputClass}
              value={provider.id}
              onValueChange={onProvider}
              options={clouds.map((item) => ({ value: item.id, label: item.label }))}
            />
          </FormField>
        )}
        <CredentialFields
          provider={provider}
          value={draft}
          onChange={setDraft}
          suggestedName={suggested}
        />
        <Notice error className="my-3">
          {error}
        </Notice>
        <div className="flex flex-wrap gap-2 pb-4 pt-2">
          <button className={primaryClass} type="submit">
            {busy ? 'Saving…' : 'Save and check'}
          </button>
          <button className={buttonClass} type="button" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </fieldset>
    </form>
  );
}

/**
 * Make an SSH key in the control plane, so no private key is pasted. The list
 * checks it once it is saved, as it does a pasted one.
 */
function GenerateKeyForm({
  onCancel,
  onAdded,
}: {
  onCancel: () => void;
  onAdded: (connection: ComputeConnection) => void;
}) {
  const [name, setName] = useState('Node SSH key');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    form.current?.scrollIntoView?.({ block: 'nearest' });
    form.current?.querySelector<HTMLElement>('input')?.focus();
  }, []);
  return (
    <form
      ref={form}
      aria-label="Generate SSH key"
      className="border-t border-border/60 pt-3.5"
      onSubmit={async (event) => {
        event.preventDefault();
        if (busy) return;
        setBusy(true);
        setError(null);
        try {
          onAdded((await generateComputeSshKey(name.trim())).connection);
        } catch (cause) {
          setError(getErrorMessage(cause));
          setBusy(false);
        }
      }}
    >
      <h3 className={SECTION_HEADING}>Generate SSH key</h3>
      <p className="text-xs leading-5 text-secondary">
        The control plane makes a new Ed25519 key pair and keeps its private key encrypted; only the
        public key is ever shown, to put on the machines the key signs in to.
      </p>
      <fieldset disabled={busy} className="m-0 min-w-0 border-0 p-0">
        <FormField layout="setting" label="Key name">
          <input
            className={inputClass}
            value={name}
            required
            maxLength={120}
            autoComplete="off"
            onChange={(event) => setName(event.target.value)}
          />
        </FormField>
        <Notice error className="my-3">
          {error}
        </Notice>
        <div className="flex flex-wrap gap-2 pb-4 pt-2">
          <button className={primaryClass} type="submit">
            {busy ? 'Generating…' : 'Generate and check'}
          </button>
          <button className={buttonClass} type="button" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </fieldset>
    </form>
  );
}

function ConnectionRow({
  catalog,
  connection,
  users,
  confirming,
  editing,
  busy,
  error,
  refusal,
  onToggle,
  onConfirm,
  onCancel,
  onCheck,
  onEdit,
  onSaved,
}: {
  catalog: ComputeCatalog;
  connection: ComputeConnection;
  users?: Set<string>;
  confirming: boolean;
  editing: boolean;
  busy: string | null;
  error: string | null;
  refusal: string | null;
  onToggle: () => void;
  onConfirm: () => void;
  onCancel: () => void;
  onCheck: () => void;
  onEdit: (open: boolean) => void;
  onSaved: (connection: ComputeConnection) => void;
}) {
  const label = credentialLabel(
    connection.provider_id,
    catalog.providers.find((provider) => provider.id === connection.provider_id)?.label,
  );
  const working = busy === connection.id;
  const usable = catalog.secret_store_configured;
  return (
    <Disclosing as="li" open={`${confirming} ${editing}`} className="space-y-2 py-3.5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs leading-5 text-secondary">
            {label} ·{' '}
            <StatusText tone={STATUS_TONES[connection.status] ?? 'neutral'}>
              {statusText(connection)}
            </StatusText>
          </p>
          {connection.provider_id === SSH ? (
            <SshKeyName sshKey={connection} className="mt-1" />
          ) : (
            <p className="mt-1 break-words text-sm font-medium text-foreground">
              {connection.name}
            </p>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={`${buttonClass} ${BUSY}`}
            aria-label={`Check ${connection.name}`}
            aria-disabled={!usable || busy !== null}
            onClick={() => usable && busy === null && onCheck()}
          >
            {working && !confirming ? 'Checking…' : 'Check'}
          </button>
          <button
            type="button"
            className={`${buttonClass} ${BUSY}`}
            aria-label={`Edit ${connection.name}`}
            aria-expanded={editing}
            aria-disabled={!usable || busy !== null}
            onClick={() => usable && busy === null && onEdit(!editing)}
          >
            Edit
          </button>
          {!users && (
            <button
              type="button"
              data-focus={removeOf(connection.id)}
              className={`${buttonClass} ${BUSY}`}
              aria-label={`Remove ${connection.name}`}
              aria-expanded={confirming}
              aria-disabled={busy !== null}
              onClick={onToggle}
            >
              Remove
            </button>
          )}
        </div>
      </div>
      <p className="text-xs leading-5 text-secondary">
        {users
          ? `Used by ${new Intl.ListFormat('en', { type: 'conjunction' }).format([...users])}.`
          : 'Not used by any server, auto-scaling or Server setup.'}
      </p>
      {connection.provider_id === SSH && <SshKeyFacts connection={connection} />}
      <Reasons
        reasons={connection.blocked_reasons.filter(
          (reason) => reason.code !== 'connection_unverified',
        )}
      />
      {refusal && (
        <ErrorText role="alert" className="text-sm leading-6">
          {refusal}
        </ErrorText>
      )}
      {editing && (
        <div data-disclosure-body="">
          <ComputeConnectionForm
            catalog={catalog}
            connection={connection}
            onSaved={onSaved}
            onCancel={() => onEdit(false)}
          />
        </div>
      )}
      {confirming && (
        <div data-disclosure-body="">
          <ConfirmInline
            className="border-t border-border/60 pt-3"
            title={
              <>
                Remove <strong>{connection.name}</strong>?
              </>
            }
            confirmLabel={working ? 'Removing…' : `Delete ${connection.name}`}
            cancelLabel="Cancel"
            busy={working}
            onConfirm={onConfirm}
            onCancel={onCancel}
          >
            <p>Its saved credential is deleted. This cannot be undone.</p>
            <Notice error className="my-3">
              {error}
            </Notice>
          </ConfirmInline>
        </div>
      )}
    </Disclosing>
  );
}
