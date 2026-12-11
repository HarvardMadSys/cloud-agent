'use client';

import { useEffect, useRef, useState, type RefObject } from 'react';

import {
  getCloudLabAutoscaling,
  getComputeAutomaticSetup,
  getComputeConnections,
  getComputeServers,
  removeComputeConnection,
  type ComputeCatalog,
  type ComputeConnection,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';

import { credentialLabel } from './ComputeCredentials';
import { buttonClass, dangerClass, ErrorNotice, Panel } from './compute-ui';

// The `data-focus` of the list's heading, and of each Remove.
const HEADING = 'heading';
const removeOf = (id: string) => `remove:${id}`;
// While a removal is sent its controls are aria-disabled, not disabled: a
// browser takes focus from a disabled button, the one just pressed.
const BUSY = 'aria-disabled:cursor-not-allowed aria-disabled:opacity-50';

interface Saved {
  connections: ComputeConnection[];
  /** What uses each account or key, by connection ID. */
  users: Map<string, Set<string>>;
}

/**
 * The saved accounts and SSH keys, with what uses each. The control plane
 * refuses to remove one that a server's records or the auto-scaling policy
 * name, so a server keeps its accounts until it is removed from the
 * inventory, even after it has ended. Server setup names the control-plane
 * machine's key for its next run. An auto-scaling or setup read that fails
 * names nothing: the control plane still refuses what auto-scaling uses.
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
  record(autoscaling?.policy.connection_id, 'CloudLab auto-scaling');
  record(autoscaling?.policy.ssh_connection_id, 'CloudLab auto-scaling');
  record(setup?.defaults?.control.connection_id, 'Server setup');
  return { connections: connections.connections, users };
}

/** The servers toolbar's way to see every saved account and SSH key, and remove an unused one. */
export default function SavedConnections({
  catalog,
  onRemoved,
}: {
  catalog: ComputeCatalog | null;
  onRemoved: () => void;
}) {
  const [open, setOpen] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <>
      <button className={buttonClass} type="button" onClick={() => setOpen(true)}>
        Accounts & SSH keys
      </button>
      {open && (
        <Panel title="Accounts & SSH keys" titleRef={heading} onClose={() => setOpen(false)}>
          <ConnectionList catalog={catalog} heading={heading} onRemoved={onRemoved} />
        </Panel>
      )}
    </>
  );
}

function ConnectionList({
  catalog,
  heading,
  onRemoved,
}: {
  catalog: ComputeCatalog | null;
  heading: RefObject<HTMLHeadingElement | null>;
  onRemoved: () => void;
}) {
  const [saved, setSaved] = useState<Saved | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    readSaved(controller.signal)
      .then((value) => controller.signal.aborted || setSaved(value))
      .catch((cause) => controller.signal.aborted || setLoadError(getErrorMessage(cause)));
    return () => controller.abort();
  }, []);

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

  if (loadError) return <ErrorNotice error={loadError} />;
  if (!saved) {
    return (
      <p className="text-sm text-gray-500 dark:text-gray-400">Loading accounts and SSH keys…</p>
    );
  }
  const removable = saved.connections.filter((item) => !saved.users.has(item.id));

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
    setBusy(true);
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
      setNotice(`${connection.name} was removed.`);
      setRefocus(next ? removeOf(next.id) : HEADING);
      onRemoved();
    } catch (cause) {
      setError(getErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div ref={list} className="space-y-4">
      <p className="text-sm text-gray-500 dark:text-gray-400">
        An account or SSH key can be removed once no server, CloudLab auto-scaling or Server setup
        uses it. A server uses its accounts until it is removed from the inventory, even after it
        has ended.
      </p>
      {saved.connections.length ? (
        <ul className="divide-y divide-gray-100 rounded-xl border border-gray-200 dark:divide-white/10 dark:border-white/10">
          {saved.connections.map((connection) => (
            <ConnectionRow
              key={connection.id}
              connection={connection}
              label={credentialLabel(
                connection.provider_id,
                catalog?.providers.find((provider) => provider.id === connection.provider_id)
                  ?.label,
              )}
              users={saved.users.get(connection.id)}
              confirming={confirming === connection.id}
              busy={busy}
              error={confirming === connection.id ? error : null}
              onToggle={() => toggle(confirming === connection.id ? null : connection.id)}
              onConfirm={() => void remove(connection)}
              onCancel={() => toggle(null)}
            />
          ))}
        </ul>
      ) : (
        <p className="text-sm text-gray-500 dark:text-gray-400">
          No accounts or SSH keys are saved.
        </p>
      )}
      {notice && (
        <p role="status" className="text-sm text-gray-600 dark:text-gray-300">
          {notice}
        </p>
      )}
    </div>
  );
}

function ConnectionRow({
  connection,
  label,
  users,
  confirming,
  busy,
  error,
  onToggle,
  onConfirm,
  onCancel,
}: {
  connection: ComputeConnection;
  label: string;
  users?: Set<string>;
  confirming: boolean;
  busy: boolean;
  error: string | null;
  onToggle: () => void;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <li className="space-y-2 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs text-gray-500 dark:text-gray-400">{label}</p>
          <p className="mt-1 break-words text-sm font-medium">{connection.name}</p>
        </div>
        {!users && (
          <button
            type="button"
            data-focus={removeOf(connection.id)}
            className={`${buttonClass} ${BUSY}`}
            aria-label={`Remove ${connection.name}`}
            aria-expanded={confirming}
            aria-disabled={busy}
            onClick={onToggle}
          >
            Remove
          </button>
        )}
      </div>
      {users && (
        <p className="text-sm text-gray-500 dark:text-gray-400">
          Used by {new Intl.ListFormat('en', { type: 'conjunction' }).format([...users])}.
        </p>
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
              aria-disabled={busy}
              onClick={onConfirm}
            >
              {busy ? 'Removing…' : 'Yes, remove'}
            </button>
            <button
              type="button"
              className={`${buttonClass} ${BUSY}`}
              aria-disabled={busy}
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
