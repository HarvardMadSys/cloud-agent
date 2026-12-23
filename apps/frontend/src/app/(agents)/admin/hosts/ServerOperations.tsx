'use client';

import { StatusText } from '@/components/ui/StatusText';
import { useState } from 'react';

import {
  actOnComputeOperation,
  type ComputeAllocation,
  type ComputeOperation,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';

import { Notice } from '../console';
import { Time } from '../shared';
import { buttonClass, operationTone, WARNING_TEXT } from './compute-ui';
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
    <Section level={3} title="Setup" label="Setup needs attention">
      <div className="space-y-3 pt-2 text-sm leading-6 text-foreground">
        <p className={`${WARNING_TEXT} font-medium`}>
          Setup stopped. Fix the server, then retry setup.
        </p>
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
          <button
            type="button"
            className={buttonClass}
            disabled={busy}
            onClick={() => void retry()}
          >
            {busy ? 'Retrying setup…' : 'Retry setup'}
          </button>
          <button
            type="button"
            className="ui-focus-ring rounded underline underline-offset-2"
            onClick={() => onShowOperation(id)}
          >
            Show the operation
          </button>
        </div>
        <Notice error className="my-3">
          {error}
        </Notice>
      </div>
    </Section>
  );
}

// The server's Activity tab: each of its operations, opened for details.
/** When an operation last changed, so an entry says whether it is today's. */
export function OperationTime({ operation }: { operation: ComputeOperation }) {
  const at = operation.updated_at || operation.created_at;
  return <Time value={at} fallback="Not observed" className="mt-0.5 block text-xs text-muted" />;
}

const ENTRY =
  'ui-focus-ring block w-full rounded border-b border-border/60 px-1 py-3 text-left text-sm leading-5 text-foreground transition-colors hover:bg-surface-muted/50';

/** One operation in a list: what it is, its state with a dot, what it last said and when. */
function OperationEntry({
  operation,
  name,
  onOpen,
}: {
  operation: ComputeOperation;
  /** The server it is for, where the list holds several servers'. */
  name?: string;
  onOpen: (id: string) => void;
}) {
  return (
    <button type="button" className={ENTRY} onClick={() => onOpen(operation.id)}>
      <StatusText tone={operationTone(operation.state)}>
        <span>
          {operation.kind} · {name === undefined ? '' : `${name} · `}
          {operation.state}
        </span>
      </StatusText>
      <span className="mt-0.5 block text-xs text-secondary">
        {name === undefined ? operation.message : operation.message || operation.step}
      </span>
      <OperationTime operation={operation} />
    </button>
  );
}

/** The Activity panel: the operations still going, or the recent ones. */
export function OperationList({
  operations,
  active,
  showAll,
  onShowAll,
  nameOf,
  onOpen,
}: {
  operations: ComputeOperation[];
  active: number;
  showAll: boolean;
  onShowAll: (showAll: boolean) => void;
  nameOf: (operation: ComputeOperation) => string;
  onOpen: (id: string) => void;
}) {
  return (
    <>
      <div className="flex items-center justify-between gap-3 border-b border-border pb-2 text-sm">
        <span className="text-muted">{active} active</span>
        <button
          type="button"
          className="ui-focus-ring rounded text-secondary underline underline-offset-4 hover:text-foreground"
          onClick={() => onShowAll(!showAll)}
        >
          {showAll ? 'Show active operations' : 'Show recent operations'}
        </button>
      </div>
      {operations.length === 0 && (
        <EmptyState className="py-6 text-center text-sm">
          No {showAll ? 'recent' : 'active'} operations.
        </EmptyState>
      )}
      <ul>
        {operations.map((operation) => (
          <li key={operation.id}>
            <OperationEntry operation={operation} name={nameOf(operation)} onOpen={onOpen} />
          </li>
        ))}
      </ul>
    </>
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
    return <EmptyState className="py-6 text-sm">No operations for this server.</EmptyState>;
  }
  return own.map((operation) => (
    <OperationEntry key={operation.id} operation={operation} onOpen={onOpen} />
  ));
}
