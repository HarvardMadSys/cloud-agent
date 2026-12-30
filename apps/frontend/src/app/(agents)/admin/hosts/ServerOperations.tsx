'use client';

import Link from 'next/link';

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

import { Notice } from '../console';
import { serverHref } from '../serverName';
import { buttonClass, operationTone, WARNING_TEXT } from './compute-ui';
import { OperationTime } from './OperationBody';
import { isInProgress, operationState, operationTitle } from './operationWords';
import { ServerFixes } from './ServerCheckNotice';
import { creationAdvice, creationName, creationStatus, needsAttention } from './serverStatus';
import type { ServerInventory } from './useServerInventory';

// A server whose creation stopped says why, with the retry, on its Overview: that is where an
// administrator looks when a new server does not come up. The operation's own dialog, under
// History, keeps the same retry. All of it comes with the server itself, so that nothing here
// moves the facts below as the operations are read.
export function SetupNeedsAttention({
  allocation,
  inventory: { operations, operationsRead },
  onOperation,
  onShowOperation,
}: {
  allocation: ComputeAllocation;
  inventory: Pick<ServerInventory, 'operations' | 'operationsRead'>;
  onOperation: (operation: ComputeOperation) => void;
  onShowOperation: (id: string) => void;
}) {
  const { creation } = allocation;
  const listed = operations.find(({ id }) => id === creation?.id);
  // After a retry or a release the operations tell what goes on before the servers are read again.
  const going = operations.some(
    ({ allocation_id: id, kind, state }) =>
      id === allocation.id && ['retire', 'discard'].includes(kind) && isInProgress(state),
  );
  if (!creation || going || !needsAttention(listed ?? creation)) return null;
  // Keyed by the operation, so a retry still running or refused for one
  // server never shows on the next server opened.
  return (
    <Stopped
      key={creation.id}
      allocation={allocation}
      creation={creation}
      onOperation={onOperation}
      onShow={listed && (() => onShowOperation(listed.id))}
      waiting={operationsRead === 'waiting'}
    />
  );
}

const LINK = 'ui-focus-ring rounded underline underline-offset-2';

/** Why the creation of a server stopped, and what can be done about it. */
function Stopped({
  allocation,
  creation,
  onOperation,
  onShow,
  waiting,
}: {
  allocation: ComputeAllocation;
  creation: NonNullable<ComputeAllocation['creation']>;
  onOperation: (operation: ComputeOperation) => void;
  /** Opens the operation, where that is read. */
  onShow?: () => void;
  /** The operations are not read so far. */
  waiting: boolean;
}) {
  const { busy, error, run } = useAction();
  const again = async () =>
    onOperation((await actOnComputeOperation(creation.id, 'retry')).operation);
  const what = creationName(creation);
  const { blocked_reasons: reasons, message } = creation;
  const verb = busy ? 'Retrying' : 'Retry';

  return (
    <Section title={what} label={`${what} needs attention`}>
      <div className="space-y-3 pt-2 text-sm leading-6 text-foreground">
        <p className={`${WARNING_TEXT} font-medium`}>
          {`${creationStatus(creation)}. ${creationAdvice(allocation, creation)}`}
        </p>
        {reasons.length ? (
          <ServerFixes
            reasons={reasons}
            user={allocation.nodes.find((node) => node.username)?.username ?? '<user>'}
            path={allocation.sandbox_storage_path ?? '<path>'}
            address={allocation.nodes.find((node) => node.address)?.address}
          />
        ) : (
          <p>{message}</p>
        )}
        <div className="flex flex-wrap items-center gap-3">
          {creation.can_retry && (
            <button
              type="button"
              className={`${buttonClass} ui-button-held`}
              aria-disabled={busy}
              onClick={() => void run(again)}
            >
              {`${verb} ${what.toLowerCase()}${busy ? '…' : ''}`}
            </button>
          )}
          {onShow || waiting ? (
            <button
              type="button"
              className={`${LINK} ${onShow ? '' : 'invisible'}`}
              disabled={!onShow}
              onClick={onShow}
            >
              Show the operation
            </button>
          ) : (
            <Link className={LINK} href={serverHref(allocation.id, 'history')}>
              Show the operations
            </Link>
          )}
        </div>
        <Notice error className="my-3">
          {error}
        </Notice>
      </div>
    </Section>
  );
}

const ENTRY =
  'ui-focus-ring flex w-full items-start justify-between gap-4 rounded border-b border-border/60 px-1 py-3 text-left text-sm leading-5 text-foreground transition-colors hover:bg-surface-muted/50';

/** One operation of a server: what it does, when, what it waits for or why it stopped. */
function OperationEntry({
  operation,
  allocation,
  onOpen,
}: {
  operation: ComputeOperation;
  allocation: ComputeAllocation;
  onOpen: (id: string) => void;
}) {
  return (
    <button type="button" className={ENTRY} onClick={() => onOpen(operation.id)}>
      <span className="min-w-0">
        <span className="block">{operationTitle(operation, [allocation])}</span>
        {operation.message && (
          <span className="block text-xs text-secondary">{operation.message}</span>
        )}
        <span className="block text-xs text-muted">
          <OperationTime operation={operation} />
        </span>
      </span>
      <StatusText tone={operationTone(operation.state)}>{operationState(operation)}</StatusText>
    </button>
  );
}

/** One server's operations, each opened for details. */
export function ServerActivity({
  allocation,
  operations,
  read,
  onOpen,
}: {
  allocation: ComputeAllocation;
  operations: ComputeOperation[];
  read: ServerInventory['operationsRead'];
  onOpen: (id: string) => void;
}) {
  const own = operations.filter((operation) => operation.allocation_id === allocation.id);
  if (!own.length) {
    if (read === 'waiting') return <LoadingLine>Loading operations…</LoadingLine>;
    if (read === 'failed')
      return <EmptyState className="py-6 text-sm">The operations could not be read.</EmptyState>;
    return <EmptyState className="py-6 text-sm">No operations for this server.</EmptyState>;
  }
  return own.map((operation) => (
    <OperationEntry
      key={operation.id}
      operation={operation}
      allocation={allocation}
      onOpen={onOpen}
    />
  ));
}
