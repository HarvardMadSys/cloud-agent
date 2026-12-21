'use client';

import { useState } from 'react';

import {
  actOnComputeOperation,
  type ComputeAllocation,
  type ComputeOperation,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';

import { Time } from '../shared';
import { buttonClass, ErrorNotice } from './compute-ui';
import { ServerFixes } from './ServerCheckNotice';

// The server's newest setup, when it stopped on reasons a retry can get past.
function stoppedSetup(
  allocationId: string,
  operations: ComputeOperation[],
): ComputeOperation | null {
  const [setup] = operations
    .filter((operation) => operation.allocation_id === allocationId && operation.kind === 'acquire')
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
  if (!setup || !['blocked', 'failed'].includes(setup.state)) return null;
  return setup.allowed_actions.includes('retry') ? setup : null;
}

interface SetupProps {
  allocation: ComputeAllocation;
  onOperation: (operation: ComputeOperation) => void;
  onShowOperation: (id: string) => void;
}

// A server whose setup stopped says why, with the retry, on its Overview: that
// is where an administrator looks when a new server does not come up. The
// operation's own panel, under Activity, keeps the same retry.
export function SetupNeedsAttention({
  operations,
  ...props
}: SetupProps & { operations: ComputeOperation[] }) {
  const setup = stoppedSetup(props.allocation.id, operations);
  // Keyed by the operation, so a retry still running or refused for one
  // server never shows on the next server opened.
  return setup ? <StoppedSetup key={setup.id} setup={setup} {...props} /> : null;
}

function StoppedSetup({
  setup,
  allocation,
  onOperation,
  onShowOperation,
}: SetupProps & { setup: ComputeOperation }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { id } = setup;

  async function retry() {
    setBusy(true);
    setError(null);
    try {
      onOperation((await actOnComputeOperation(id, 'retry')).operation);
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      aria-label="Setup needs attention"
      className="space-y-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-200"
    >
      <p className="font-medium">Setup stopped. Fix the server, then retry setup.</p>
      {setup.blocked_reasons.length ? (
        <ServerFixes
          reasons={setup.blocked_reasons}
          user={allocation.nodes.find((node) => node.username)?.username ?? '<user>'}
          path={allocation.sandbox_storage_path ?? '<path>'}
          address={allocation.nodes.find((node) => node.address)?.address}
        />
      ) : (
        <p>{setup.message}</p>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className={buttonClass} disabled={busy} onClick={() => void retry()}>
          {busy ? 'Retrying setup…' : 'Retry setup'}
        </button>
        <button type="button" className="underline" onClick={() => onShowOperation(id)}>
          Show the operation
        </button>
      </div>
      <ErrorNotice error={error} />
    </section>
  );
}

// The server's Activity tab: each of its operations, opened for details.
/** When an operation last changed, so an entry says whether it is today's. */
export function OperationTime({ operation }: { operation: ComputeOperation }) {
  const at = operation.updated_at || operation.created_at;
  return (
    <Time
      value={at}
      fallback="Not observed"
      className="mt-1 block text-xs text-gray-500 dark:text-gray-400"
    />
  );
}

export function ServerActivity({
  allocationId,
  operations,
  onOpen,
}: {
  allocationId: string;
  operations: ComputeOperation[];
  onOpen: (id: string) => void;
}) {
  const own = operations.filter((operation) => operation.allocation_id === allocationId);
  if (!own.length) {
    return (
      <p className="py-6 text-sm text-gray-500 dark:text-gray-400">
        No operations for this server.
      </p>
    );
  }
  return own.map((operation) => (
    <button
      key={operation.id}
      type="button"
      className="block w-full border-b border-gray-100 py-4 text-left text-sm dark:border-white/5"
      onClick={() => onOpen(operation.id)}
    >
      {operation.kind} · {operation.state}
      <span className="mt-1 block text-xs text-gray-500 dark:text-gray-400">
        {operation.message}
      </span>
      <OperationTime operation={operation} />
    </button>
  ));
}
