'use client';

import { StatusText } from '@/components/ui/StatusText';

import {
  actOnComputeOperation,
  type ComputeAllocation,
  type ComputeOperation,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';
import { ShowMore } from '@/components/ui/ShowMore';

import { Notice } from '../console';
import { Time } from '../shared';
import { buttonClass, operationTone, WARNING_TEXT } from './compute-ui';
import { ServerFixes } from './ServerCheckNotice';
import type { ServerInventory } from './useServerInventory';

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
// operation's own dialog, under History, keeps the same retry.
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
  const { busy, error, run } = useAction();
  const { id } = setup;
  const retry = async () => onOperation((await actOnComputeOperation(id, 'retry')).operation);

  return (
    <Section title="Setup" label="Setup needs attention">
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
            className={`${buttonClass} ui-button-held`}
            aria-disabled={busy}
            onClick={() => void run(retry)}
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

/** When an operation last changed, so an entry says whether it is today's. */
function OperationTime({ operation }: { operation: ComputeOperation }) {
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

/** The operations still going, or the recent ones. */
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
        <ShowMore onClick={() => onShowAll(!showAll)}>
          {showAll ? 'Show active operations' : 'Show recent operations'}
        </ShowMore>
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

/** One server's operations, each opened for details. */
export function ServerActivity({
  allocationId,
  operations,
  read,
  onOpen,
}: {
  allocationId: string;
  operations: ComputeOperation[];
  read: ServerInventory['operationsRead'];
  onOpen: (id: string) => void;
}) {
  const own = operations.filter((operation) => operation.allocation_id === allocationId);
  if (!own.length) {
    if (read === 'waiting') return <LoadingLine>Loading operations…</LoadingLine>;
    if (read === 'failed')
      return <EmptyState className="py-6 text-sm">The operations could not be read.</EmptyState>;
    return <EmptyState className="py-6 text-sm">No operations for this server.</EmptyState>;
  }
  return own.map((operation) => (
    <OperationEntry key={operation.id} operation={operation} onOpen={onOpen} />
  ));
}
