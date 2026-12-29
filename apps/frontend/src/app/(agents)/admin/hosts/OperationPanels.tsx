'use client';

import Link from 'next/link';
import { useState } from 'react';

import { FormField } from '@/components/ui/FormField';
import { resolveComputeOperation, type ComputeOperation } from '@/lib/api/compute';

import { Notice } from '../console';
import { serverHref } from '../serverName';
import { buttonClass, inputClass, OperationDetails, Panel } from './compute-ui';
import ConfirmNothingCreated from './ConfirmNothingCreated';
import OperationActions from './OperationActions';
import { OperationList } from './ServerOperations';
import { isActive, type ServerInventory } from './useServerInventory';

/** The list of operations, or one of them. */
export type OpenOperations = 'list' | { id: string } | null;

/** The operations' dialogs: the list, and one operation with what can be done about it. */
export default function OperationPanels({
  inventory,
  open,
  onOpen,
  serverId,
}: {
  inventory: ServerInventory;
  open: OpenOperations;
  onOpen: (open: OpenOperations) => void;
  /** The server whose page this is on. Its operations are listed there, so there is no way back. */
  serverId?: string;
}) {
  const { allocations, operations, visibleOperations } = inventory;
  const [showAll, setShowAll] = useState(false);

  if (open === null) return null;
  if (open === 'list') {
    const active = visibleOperations.filter(isActive);
    return (
      <Panel title="Server activity" onClose={() => onOpen(null)}>
        <OperationList
          operations={showAll ? visibleOperations : active}
          active={active.length}
          showAll={showAll}
          onShowAll={setShowAll}
          nameOf={(operation) =>
            allocations.find((item) => item.id === operation.allocation_id)?.name ?? 'New server'
          }
          onOpen={(id) => onOpen({ id })}
        />
      </Panel>
    );
  }
  const operation = operations.find((item) => item.id === open.id);
  if (!operation) return null;
  const server = allocations.find((item) => item.id === operation.allocation_id);
  return (
    <Panel
      title="Resource operation"
      onClose={() => onOpen(null)}
      onBack={serverId === undefined ? () => onOpen('list') : undefined}
    >
      {server && server.id !== serverId && (
        <Link className={`${buttonClass} mb-4`} href={serverHref(server.id)}>
          View server
        </Link>
      )}
      <OneOperation key={operation.id} operation={operation} inventory={inventory} />
    </Panel>
  );
}

function OneOperation({
  operation,
  inventory: { busy, error, run, refresh, keepOperation },
}: {
  operation: ComputeOperation;
  inventory: ServerInventory;
}) {
  const [externalId, setExternalId] = useState('');
  return (
    <>
      <OperationDetails operation={operation} />
      {operation.allowed_actions.includes('resolve') && (
        <form
          className="mt-4 space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              keepOperation((await resolveComputeOperation(operation.id, externalId)).operation);
              setExternalId('');
            });
          }}
        >
          <p className="text-sm leading-6 text-secondary">
            Enter the experiment the provider portal shows for this request. This does not request
            another machine.
          </p>
          <FormField layout="setting" label="Existing experiment UUID">
            <input
              className={inputClass}
              required
              value={externalId}
              onChange={(event) => setExternalId(event.target.value)}
            />
          </FormField>
          <button className={`${buttonClass} ui-button-held`} type="submit" aria-disabled={busy}>
            Adopt this experiment and continue
          </button>
        </form>
      )}
      {operation.allowed_actions.includes('confirm_absent') && (
        <ConfirmNothingCreated operation={operation} onConfirmed={keepOperation} />
      )}
      <p className="mt-3 break-all text-xs text-muted">Request: {operation.request_id}</p>
      <OperationActions
        operation={operation}
        onOperation={keepOperation}
        onRefused={() => void refresh()}
      />
      <Notice error className="my-3">
        {error}
      </Notice>
    </>
  );
}
