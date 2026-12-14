'use client';

import { useEffect, useRef, useState, type RefObject } from 'react';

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

import ComputeConnectionForm from './ComputeConnectionForm';
import {
  credentialLabel,
  CredentialFields,
  initialCredential,
  saveNewCredential,
} from './ComputeCredentials';
import {
  buttonClass,
  dangerClass,
  ErrorNotice,
  Field,
  inputClass,
  primaryClass,
  Reasons,
} from './compute-ui';

// The `data-focus` of the list's heading, and of each Remove.
const HEADING = 'heading';
const removeOf = (id: string) => `remove:${id}`;
// While a request is sent its controls are aria-disabled, not disabled: a
// browser takes focus from a disabled button, the one just pressed.
const BUSY = 'aria-disabled:cursor-not-allowed aria-disabled:opacity-50';
const SSH = 'existing_ssh';
// What `adding` holds while Generate SSH key's form is open.
const GENERATE = 'generate-ssh-key';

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
  record(autoscaling?.policy.ssh_connection_id, 'auto-scaling');
  record(setup?.defaults?.control.connection_id, 'Server setup');
  return { connections: connections.connections, users };
}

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
 * choose from these.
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
      <h2
        ref={heading}
        tabIndex={-1}
        className="ui-focus-ring rounded text-lg font-semibold text-gray-900 dark:text-gray-50"
      >
        Accounts & SSH keys
      </h2>
      <p className="text-sm text-gray-500 dark:text-gray-400">
        Add each cloud account and SSH key once, and check it. Add server, auto-scaling and Server
        setup then choose from these. One can be removed once no server, auto-scaling or Server
        setup uses it; a server uses its accounts until it is removed from the inventory, even after
        it has ended.
      </p>
      {!catalog.secret_store_configured && (
        <p className="text-sm text-amber-800 dark:text-amber-300">
          Configure the control plane secret store to add accounts and SSH keys.
        </p>
      )}
      {adding === null && (clouds.length > 0 || ssh) && (
        <div className="flex flex-wrap gap-2">
          {clouds.length > 0 && (
            <button className={buttonClass} type="button" onClick={() => setAdding(clouds[0].id)}>
              Add account
            </button>
          )}
          {ssh && (
            <button className={buttonClass} type="button" onClick={() => setAdding(ssh.id)}>
              Add SSH key
            </button>
          )}
          {ssh && (
            <button className={buttonClass} type="button" onClick={() => setAdding(GENERATE)}>
              Generate SSH key
            </button>
          )}
        </div>
      )}
      <ConnectionList
        catalog={catalog}
        heading={heading}
        adding={adding}
        clouds={clouds}
        revision={revision}
        onAdding={setAdding}
        onChanged={onChanged}
      />
    </div>
  );
}

function ConnectionList({
  catalog,
  heading,
  adding,
  clouds,
  revision,
  onAdding,
  onChanged,
}: {
  catalog: ComputeCatalog;
  heading: RefObject<HTMLHeadingElement | null>;
  adding: string | null;
  clouds: ComputeProvider[];
  revision: number;
  onAdding: (providerId: string | null) => void;
  onChanged?: () => void;
}) {
  const [saved, setSaved] = useState<Saved | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);

  // Read again at each revision; the list stays shown while it is read.
  useEffect(() => {
    const controller = new AbortController();
    readSaved(controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        setSaved(value);
        setLoadError(null);
      })
      .catch((cause) => controller.signal.aborted || setLoadError(getErrorMessage(cause)));
    return () => controller.abort();
  }, [revision]);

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
    if (loadError) return <ErrorNotice error={loadError} />;
    return (
      <p className="text-sm text-gray-500 dark:text-gray-400">Loading accounts and SSH keys…</p>
    );
  }
  const removable = saved.connections.filter((item) => !saved.users.has(item.id));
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

  return (
    <div ref={list} className="space-y-4">
      <ErrorNotice error={loadError} />
      {adding === GENERATE && (
        <GenerateKeyForm
          onCancel={() => onAdding(null)}
          onAdded={(connection) => {
            onAdding(null);
            replace(connection);
            void check(connection, true);
          }}
        />
      )}
      {adding !== null && adding !== GENERATE && (
        <AddConnectionForm
          key={adding}
          catalog={catalog}
          providerId={adding}
          clouds={clouds}
          onProvider={onAdding}
          onCancel={() => onAdding(null)}
          onAdded={(connection) => {
            onAdding(null);
            replace(connection);
            void check(connection, true);
          }}
        />
      )}
      {saved.connections.length ? (
        <ul className="divide-y divide-gray-100 rounded-xl border border-gray-200 dark:divide-white/10 dark:border-white/10">
          {saved.connections.map((connection) => (
            <ConnectionRow
              key={connection.id}
              catalog={catalog}
              connection={connection}
              users={saved.users.get(connection.id)}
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
        </ul>
      ) : (
        <p className="text-sm text-gray-500 dark:text-gray-400">
          No accounts or SSH keys are saved.
        </p>
      )}
      {notice && !notice.refused && (
        <p role="status" className="text-sm text-gray-600 dark:text-gray-300">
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
      className="space-y-4 rounded-xl border border-gray-200 p-4 dark:border-white/10"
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
      <h3 className="text-sm font-semibold">{title}</h3>
      <fieldset disabled={busy} className="space-y-4">
        {!ssh && clouds.length > 1 && (
          <Field label="Provider">
            <Select
              className={inputClass}
              value={provider.id}
              onValueChange={onProvider}
              options={clouds.map((item) => ({ value: item.id, label: item.label }))}
            />
          </Field>
        )}
        <CredentialFields
          provider={provider}
          value={draft}
          onChange={setDraft}
          suggestedName={suggested}
        />
        <ErrorNotice error={error} />
        <div className="flex flex-wrap gap-2">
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
      className="space-y-4 rounded-xl border border-gray-200 p-4 dark:border-white/10"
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
      <h3 className="text-sm font-semibold">Generate SSH key</h3>
      <p className="text-sm leading-6 text-gray-500 dark:text-gray-400">
        The control plane makes a new Ed25519 key pair and keeps its private key encrypted; only the
        public key is ever shown. Chameleon installs it on each new node. For CloudLab, add it to
        the CloudLab account&apos;s SSH keys or to CloudLab defaults. A machine of your own needs it
        in ~/.ssh/authorized_keys, and its host keys saved on this key with Edit.
      </p>
      <fieldset disabled={busy} className="space-y-4">
        <Field label="Key name">
          <input
            className={inputClass}
            value={name}
            required
            maxLength={120}
            autoComplete="off"
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        <ErrorNotice error={error} />
        <div className="flex flex-wrap gap-2">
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

/** An SSH key's public half, to install where the key signs in. */
function PublicKey({ name, value }: { name: string; value: string }) {
  const [copied, setCopied] = useState<boolean | 'failed'>(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // No clipboard on a page served over plain HTTP, or the browser refused.
      setCopied('failed');
    }
  };
  return (
    <div className="min-w-0">
      <div className="flex min-w-0 items-start gap-2">
        <code
          aria-label={`Public key of ${name}`}
          className="min-w-0 flex-1 select-all break-all rounded-lg bg-gray-50 px-3 py-2 font-mono text-xs dark:bg-white/5"
        >
          {value}
        </code>
        <button
          type="button"
          className={buttonClass}
          aria-label={`Copy the public key of ${name}`}
          onClick={() => void copy()}
        >
          {copied === true ? 'Copied' : 'Copy'}
        </button>
      </div>
      {copied === 'failed' && (
        <p role="alert" className="mt-1 text-xs text-red-600 dark:text-red-400">
          Could not copy. Select the key and copy it.
        </p>
      )}
    </div>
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
    <li className="space-y-2 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs text-gray-500 dark:text-gray-400">
            {label} · {statusText(connection)}
          </p>
          <p className="mt-1 break-words text-sm font-medium">{connection.name}</p>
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
      {users && (
        <p className="text-sm text-gray-500 dark:text-gray-400">
          Used by {new Intl.ListFormat('en', { type: 'conjunction' }).format([...users])}.
        </p>
      )}
      {typeof connection.configuration.public_key === 'string' && (
        <PublicKey name={connection.name} value={connection.configuration.public_key} />
      )}
      <Reasons
        reasons={connection.blocked_reasons.filter(
          (reason) => reason.code !== 'connection_unverified',
        )}
      />
      {refusal && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          {refusal}
        </p>
      )}
      {editing && (
        <ComputeConnectionForm
          catalog={catalog}
          connection={connection}
          onSaved={onSaved}
          onCancel={() => onEdit(false)}
        />
      )}
      {confirming && (
        <div
          role="group"
          aria-label={`Remove ${connection.name}?`}
          className="space-y-3 rounded-xl border border-status-error/20 bg-status-error/5 p-4"
        >
          <p className="text-sm leading-6">
            Remove <strong>{connection.name}</strong>? Its saved credential is deleted. This cannot
            be undone.
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className={`${dangerClass} ${BUSY}`}
              aria-disabled={working}
              onClick={onConfirm}
            >
              {working ? 'Removing…' : 'Yes, remove'}
            </button>
            <button
              type="button"
              className={`${buttonClass} ${BUSY}`}
              aria-disabled={working}
              onClick={onCancel}
            >
              Cancel
            </button>
          </div>
          <ErrorNotice error={error} />
        </div>
      )}
    </li>
  );
}
