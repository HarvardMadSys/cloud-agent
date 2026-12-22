'use client';

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

import {
  actOnComputeOperation,
  getComputeConnections,
  getComputeOperations,
  getComputeProviders,
  getComputeServers,
  resolveComputeOperation,
  type ComputeAllocation,
  type ComputeCatalog,
  type ComputeConnection,
  type ComputeOperation,
  type ComputeServerSnapshot,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';

import AddComputeServer from './AddComputeServer';
import ConfirmNothingCreated from './ConfirmNothingCreated';
import RemoveComputeServer from './RemoveComputeServer';
import ServerAccess from './ServerAccess';
import ServerActions from './ServerActions';
import ServersHead from './ServersHead';
import { OperationTime, ServerActivity, SetupNeedsAttention } from './ServerOperations';
import ComputeResourcePanel from './ComputeResourcePanel';
import ComputeServerList, { type ComputeServerGroup } from './ComputeServerList';
import { addServerBlocked, NO_SECRET_STORE } from './InventoryActions';
import {
  buttonClass,
  dangerClass,
  ErrorNotice,
  Field,
  inputClass,
  OperationDetails,
  Panel,
} from './compute-ui';
import { PAGE_STACK } from '../console';
import { accessDenied, Time } from '../shared';
import type { ServerLoad } from './serverLoad';

type OpenPanel =
  | { kind: 'add' }
  | { kind: 'operations' }
  | { kind: 'resource'; id: string }
  | { kind: 'host'; hosts: string[]; name: string }
  | { kind: 'operation'; id: string }
  | null;

const IN_FLIGHT = new Set(['pending', 'running', 'waiting']);

function withoutSupersededInspections(operations: ComputeOperation[]): ComputeOperation[] {
  const inspectedAllocations = new Set<string>();
  return operations.filter((operation) => {
    if (operation.kind !== 'inspect' || operation.allocation_id === null) return true;
    if (inspectedAllocations.has(operation.allocation_id)) return false;
    inspectedAllocations.add(operation.allocation_id);
    return true;
  });
}

export default function ComputeResources({
  onHostsChanged,
  onInventory,
  placementControl,
  renderHostControls,
  onHostControlsClosed,
  eligibleHosts = [],
  onUseHost,
  settingBusy = false,
  hostNotice,
  activeHost,
  serverGroups,
  header,
  banners,
  footer,
  loadOf,
}: {
  onHostsChanged: () => void;
  onInventory?: (inventory: ComputeServerSnapshot) => void;
  placementControl?: ReactNode;
  renderHostControls?: (hosts: string[]) => ReactNode;
  onHostControlsClosed?: () => void;
  eligibleHosts?: string[];
  onUseHost?: (host: string) => void;
  settingBusy?: boolean;
  hostNotice?: string | null;
  activeHost?: string | null;
  serverGroups?: ComputeServerGroup[];
  /** The page's heading, which the actions share a row with. */
  header?: ReactNode;
  /** The page's own notices, shown under the heading row. */
  banners?: ReactNode;
  /** What the page adds under the inventory. */
  footer?: ReactNode;
  loadOf?: (hosts: string[]) => ServerLoad | null;
}) {
  const [catalog, setCatalog] = useState<ComputeCatalog | null>(null);
  // Whether the latest read of the providers failed, which leaves the catalog out of date.
  const [providersFailed, setProvidersFailed] = useState(false);
  const [connections, setConnections] = useState<ComputeConnection[]>([]);
  const [distribution, setDistribution] = useState<ComputeServerSnapshot | null>(null);
  const [allocations, setAllocations] = useState<ComputeAllocation[]>([]);
  const [operations, setOperations] = useState<ComputeOperation[]>([]);
  const [panel, setPanel] = useState<OpenPanel>(null);
  const [serverTab, setServerTab] = useState<
    'overview' | 'lease' | 'activity' | 'access' | 'retire' | 'remove'
  >('overview');
  const [operationOrigin, setOperationOrigin] = useState<OpenPanel>({ kind: 'operations' });
  const [error, setError] = useState<string | null>(null);
  const [removalNotice, setRemovalNotice] = useState<string | null>(null);
  const [readAt, setReadAt] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [resolveExternalId, setResolveExternalId] = useState('');
  const [showAllOperations, setShowAllOperations] = useState(false);
  const generation = useRef(0);
  const mounted = useRef(true);
  const previousOperations = useRef<ComputeOperation[]>([]);
  const hostsChanged = useRef(onHostsChanged);
  hostsChanged.current = onHostsChanged;
  const inventoryChanged = useRef(onInventory);
  inventoryChanged.current = onInventory;

  const refresh = useCallback(async () => {
    const current = ++generation.current;
    // Catalog failure must not conceal a continuing operation or existing Host controls.
    const result = await Promise.allSettled([
      getComputeProviders(),
      getComputeConnections(),
      getComputeServers(),
      getComputeOperations(),
    ]);
    if (!mounted.current || current !== generation.current) return;
    if (result.some((item) => item.status === 'rejected' && accessDenied(item.reason))) {
      setDenied(true);
      setPanel(null);
      setCatalog(null);
      setConnections([]);
      setAllocations([]);
      setDistribution(null);
      setOperations([]);
      return;
    }
    const [providers, accountConnections, servers, ops] = result;
    if (providers.status === 'fulfilled') setCatalog(providers.value);
    setProvidersFailed(providers.status === 'rejected');
    if (accountConnections.status === 'fulfilled')
      setConnections(accountConnections.value.connections);
    if (servers.status === 'fulfilled') {
      setAllocations(servers.value.allocations);
      setDistribution(servers.value);
      inventoryChanged.current?.(servers.value);
    }
    if (ops.status === 'fulfilled') {
      if (
        ops.value.operations.some(
          (next) =>
            !IN_FLIGHT.has(next.state) &&
            previousOperations.current.some(
              (before) => before.id === next.id && IN_FLIGHT.has(before.state),
            ),
        )
      ) {
        hostsChanged.current();
      }
      previousOperations.current = ops.value.operations;
      setOperations(ops.value.operations);
    }
    const failed = result.find((item) => item.status === 'rejected');
    setError(failed?.status === 'rejected' ? getErrorMessage(failed.reason) : null);
    if (!failed) setReadAt(new Date().toISOString());
  }, []);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    const timer = setInterval(() => document.hidden || void refresh(), 10_000);
    return () => {
      mounted.current = false;
      generation.current += 1;
      clearInterval(timer);
    };
  }, [refresh]);

  const receiveOperation = (operation: ComputeOperation, submitted = true) => {
    generation.current += 1;
    setOperations((current) => [operation, ...current.filter((item) => item.id !== operation.id)]);
    if (submitted) {
      if (panel?.kind !== 'operation') {
        setOperationOrigin(panel?.kind === 'resource' ? panel : { kind: 'operations' });
      }
      setPanel({ kind: 'operation', id: operation.id });
    }
    void refresh();
  };
  const saveConnectionInList = (connection: ComputeConnection) => {
    generation.current += 1;
    setConnections((current) => [
      connection,
      ...current.filter((item) => item.id !== connection.id),
    ]);
    void refresh();
  };
  // A link from another admin page (Sandboxes' host column) opens one server.
  const linkedServer = useRef(false);
  useEffect(() => {
    if (linkedServer.current || allocations.length === 0) return;
    linkedServer.current = true;
    const wanted = new URLSearchParams(window.location.search).get('server');
    if (wanted && allocations.some((item) => item.id === wanted)) openResource(wanted);
    // Opened once, when the first inventory arrives; later refreshes leave the panel alone.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [allocations]);
  function openResource(id: string) {
    onHostControlsClosed?.();
    setServerTab('overview');
    setPanel({ kind: 'resource', id });
  }
  function closeServer() {
    setPanel(null);
    onHostControlsClosed?.();
  }
  function removedServer(name: string) {
    closeServer();
    setRemovalNotice(`${name} was removed from the server inventory.`);
    hostsChanged.current();
    void refresh();
  }
  function partialRemoval() {
    hostsChanged.current();
    void refresh();
  }
  function openOperation(id: string) {
    setOperationOrigin(panel);
    setPanel({ kind: 'operation', id });
  }
  const currentOperation =
    panel?.kind === 'operation' ? operations.find((item) => item.id === panel.id) : undefined;
  const currentAllocation =
    panel?.kind === 'resource' ? allocations.find((item) => item.id === panel.id) : undefined;
  const selectedHost = activeHost === undefined ? (distribution?.active_host ?? null) : activeHost;
  const hostFeedback = hostNotice ? (
    <p role="status" className="mb-4 rounded-lg bg-surface-muted px-3 py-2 text-sm">
      {hostNotice}
    </p>
  ) : null;
  function placementControls(hosts: string[]) {
    if (selectedHost && hosts.includes(selectedHost))
      return (
        <p className="rounded-lg bg-crimson/5 px-3 py-2 text-sm text-crimson dark:text-crimson-light">
          Default location for new sandboxes
        </p>
      );
    const ready = [...new Set(hosts)].filter((host) => eligibleHosts.includes(host));
    return (
      onUseHost &&
      ready.map((host) => (
        <button
          key={host}
          type="button"
          className={buttonClass}
          disabled={settingBusy}
          onClick={() => onUseHost(host)}
        >
          Use for new sandboxes{ready.length > 1 ? ` · ${host}` : ''}
        </button>
      ))
    );
  }
  // Removal comes last, usually after a release, so both stay in view on the
  // server itself and not only in its actions menu.
  function removalControls(hint: string, release?: { label: string; onSelect: () => void }) {
    return (
      <div className="mt-6 space-y-3 border-t border-border pt-5">
        <h3 className="text-sm font-semibold">Remove from inventory</h3>
        <p className="text-sm text-secondary">{hint}</p>
        <div className="flex flex-wrap gap-2">
          {release && (
            <button type="button" className={buttonClass} onClick={release.onSelect}>
              {release.label}
            </button>
          )}
          <button type="button" className={dangerClass} onClick={() => setServerTab('remove')}>
            Remove server
          </button>
        </div>
      </div>
    );
  }
  const operationAllocation = allocations.find(
    (item) => item.id === currentOperation?.allocation_id,
  );
  // Each scheduled inspection replaces the previous observation for that server.
  // Keep the durable attempts in the API, but do not let recurring failures fill
  // either activity view with copies of the same current condition.
  const visibleOperations = withoutSupersededInspections(operations);
  const pending = visibleOperations.filter(
    (item) => IN_FLIGHT.has(item.state) || item.allowed_actions.length > 0,
  );
  const shownOperations = showAllOperations ? visibleOperations : pending;

  let releaseAction: { label: string; onSelect: () => void } | undefined;
  if (currentAllocation?.allowed_actions.includes('retire')) {
    releaseAction = {
      label:
        currentAllocation.provider_id === 'existing_ssh' ? 'Disconnect server' : 'Release server',
      onSelect: () => setServerTab('retire'),
    };
  }
  const resourceActions = [];
  if (catalog)
    resourceActions.push({ label: 'Access settings', onSelect: () => setServerTab('access') });
  if (releaseAction) resourceActions.push(releaseAction);
  if (currentAllocation) {
    resourceActions.push({ label: 'Remove server', onSelect: () => setServerTab('remove') });
  }

  if (denied)
    return (
      <p className="mt-6" role="alert">
        Resource management access was revoked.
      </p>
    );

  return (
    <section className={PAGE_STACK} aria-label="Servers">
      <ServersHead
        header={header}
        active={pending.length}
        blocked={addServerBlocked(catalog, providersFailed)}
        onActivity={() => setPanel({ kind: 'operations' })}
        onAdd={() => setPanel({ kind: 'add' })}
      />
      {banners}
      {removalNotice && (
        <p role="status" className="rounded-lg bg-surface-muted px-3 py-2 text-sm">
          {removalNotice}
        </p>
      )}
      {catalog && !catalog.secret_store_configured && (
        <p className="text-sm text-status-warning">{NO_SECRET_STORE}</p>
      )}
      {error && (
        <div className="rounded-lg border border-status-warning/30 p-4">
          <ErrorNotice error={error} />
          <p className="text-xs text-secondary">
            Last updated <Time value={readAt} fallback="Not observed" />. Displayed data may be
            stale.
          </p>
          <button className="mt-2 text-sm underline" type="button" onClick={() => void refresh()}>
            Refresh resource state
          </button>
        </div>
      )}
      <ComputeServerList
        allocations={allocations}
        serverGroups={serverGroups}
        inventory={distribution}
        catalog={catalog}
        activeHost={selectedHost}
        placement={placementControl}
        loadOf={loadOf}
        onManage={openResource}
        onManageHosts={(hosts, name) => {
          onHostControlsClosed?.();
          setServerTab('overview');
          setPanel({ kind: 'host', hosts, name });
        }}
      />
      {footer}
      {panel?.kind === 'operations' && (
        <Panel title="Server activity" onClose={() => setPanel(null)}>
          <div className="mb-4 flex items-center justify-between gap-3 text-sm">
            <span className="text-muted">{pending.length} active</span>
            <button
              type="button"
              className="underline underline-offset-4"
              onClick={() => setShowAllOperations(!showAllOperations)}
            >
              {showAllOperations ? 'Show active operations' : 'Show recent operations'}
            </button>
          </div>
          {shownOperations.length === 0 && (
            <p className="py-6 text-center text-sm text-secondary">
              No {showAllOperations ? 'recent' : 'active'} operations.
            </p>
          )}
          <ul className="divide-y divide-border">
            {shownOperations.map((operation) => (
              <li key={operation.id}>
                <button
                  type="button"
                  className="w-full rounded-lg px-3 py-4 text-left text-sm hover:bg-surface-hover"
                  onClick={() => openOperation(operation.id)}
                >
                  {operation.kind} ·{' '}
                  {allocations.find((item) => item.id === operation.allocation_id)?.name ??
                    'New server'}{' '}
                  · {operation.state}
                  <span className="mt-1 block text-xs text-secondary">
                    {operation.message || operation.step}
                  </span>
                  <OperationTime operation={operation} />
                </button>
              </li>
            ))}
          </ul>
        </Panel>
      )}

      {panel?.kind === 'add' && catalog && (
        <Panel title="Add server" onClose={() => setPanel(null)}>
          <AddComputeServer
            catalog={catalog}
            connections={connections}
            onOperation={receiveOperation}
          />
        </Panel>
      )}
      {panel?.kind === 'host' && (
        <Panel
          title={panel.name}
          onClose={closeServer}
          actions={
            <ServerActions
              items={[{ label: 'Remove server', onSelect: () => setServerTab('remove') }]}
            />
          }
        >
          {serverTab === 'remove' ? (
            <RemoveComputeServer
              key={panel.hosts.join(',')}
              name={panel.name}
              hosts={panel.hosts}
              onRemoved={() => removedServer(panel.name)}
              onPartialRemoval={partialRemoval}
              onCancel={() => setServerTab('overview')}
            />
          ) : (
            <>
              {hostFeedback}
              {placementControls(panel.hosts)}
              {renderHostControls?.(panel.hosts)}
              {removalControls(
                'Stop the host agent first, then remove its records. The machine and its files stay intact.',
              )}
            </>
          )}
        </Panel>
      )}
      {currentAllocation && (
        <Panel
          title={currentAllocation.name}
          onClose={closeServer}
          actions={<ServerActions items={resourceActions} />}
        >
          {hostFeedback}
          <nav className="mb-5 flex gap-1 border-b border-border" aria-label="Server sections">
            {(['overview', 'lease', 'activity'] as const)
              .filter(
                (tab) =>
                  tab !== 'lease' ||
                  currentAllocation.allowed_actions.some((action) =>
                    ['policy', 'extend'].includes(action),
                  ),
              )
              .map((tab) => (
                <button
                  key={tab}
                  type="button"
                  aria-pressed={serverTab === tab}
                  className={`border-b-2 px-4 py-2 text-sm ${serverTab === tab ? 'border-crimson font-medium text-crimson dark:text-crimson-light' : 'border-transparent text-secondary'}`}
                  onClick={() => setServerTab(tab)}
                >
                  {tab === 'overview' ? 'Overview' : tab === 'lease' ? 'Lease' : 'Activity'}
                </button>
              ))}
          </nav>
          <div hidden={serverTab !== 'overview'} className="space-y-5">
            <SetupNeedsAttention
              allocation={currentAllocation}
              operations={operations}
              onOperation={receiveOperation}
              onShowOperation={openOperation}
            />
            {placementControls(currentAllocation.nodes.flatMap((node) => node.hosts))}
            {currentAllocation.nodes.some((node) => node.hosts.length) &&
              renderHostControls?.(currentAllocation.nodes.flatMap((node) => node.hosts))}
            <ComputeResourcePanel
              section="details"
              allocation={currentAllocation}
              onSaved={() => undefined}
              onOperation={receiveOperation}
            />
            {catalog && (
              <button type="button" className={buttonClass} onClick={() => setServerTab('access')}>
                Access settings
              </button>
            )}
            {removalControls(
              releaseAction
                ? currentAllocation.provider_id === 'existing_ssh'
                  ? 'Disconnect the server first, then remove its records. The machine and its files stay intact.'
                  : 'Release the cloud resource first, then remove its records.'
                : 'Delete this server and its records from the inventory.',
              releaseAction,
            )}
          </div>
          {(serverTab === 'access' || serverTab === 'retire' || serverTab === 'remove') && (
            <button
              type="button"
              className="mb-4 text-sm text-secondary hover:underline"
              onClick={() => setServerTab('overview')}
            >
              ← Overview
            </button>
          )}
          <div hidden={serverTab !== 'access'}>
            {catalog && (
              <ServerAccess
                key={currentAllocation.id}
                allocation={currentAllocation}
                allocations={allocations}
                catalog={catalog}
                connections={connections}
                onSaved={saveConnectionInList}
              />
            )}
          </div>
          <div hidden={serverTab !== 'retire'}>
            <ComputeResourcePanel
              section="retire"
              allocation={currentAllocation}
              onSaved={() => undefined}
              onOperation={receiveOperation}
            />
          </div>
          {serverTab === 'remove' && (
            <RemoveComputeServer
              key={currentAllocation.id}
              name={currentAllocation.name}
              allocation={currentAllocation}
              onRemoved={() => removedServer(currentAllocation.name)}
              onPartialRemoval={partialRemoval}
              onCancel={() => setServerTab('overview')}
              onShowActivity={() => setServerTab('activity')}
              release={releaseAction}
            />
          )}
          <div hidden={serverTab !== 'lease'}>
            <ComputeResourcePanel
              key={currentAllocation.id}
              section="lease"
              allocation={currentAllocation}
              onOperation={receiveOperation}
              onSaved={(allocation) => {
                generation.current += 1;
                setAllocations((current) =>
                  current.map((item) => (item.id === allocation.id ? allocation : item)),
                );
                void refresh();
              }}
            />
          </div>
          <div hidden={serverTab !== 'activity'}>
            <ServerActivity
              allocationId={currentAllocation.id}
              operations={visibleOperations}
              onOpen={openOperation}
            />
          </div>
        </Panel>
      )}
      {currentOperation && (
        <Panel
          title="Resource operation"
          onClose={closeServer}
          onBack={() => setPanel(operationOrigin ?? { kind: 'operations' })}
        >
          {operationAllocation && (
            <button
              type="button"
              className={`${buttonClass} mb-4`}
              onClick={() => openResource(operationAllocation.id)}
            >
              View server
            </button>
          )}
          <OperationDetails operation={currentOperation} />
          {currentOperation.allowed_actions.includes('resolve') && (
            <form
              className="mt-4 space-y-3"
              onSubmit={async (event) => {
                event.preventDefault();
                setBusy(currentOperation.id);
                setError(null);
                try {
                  receiveOperation(
                    (await resolveComputeOperation(currentOperation.id, resolveExternalId))
                      .operation,
                  );
                  setResolveExternalId('');
                } catch (error) {
                  setError(getErrorMessage(error));
                } finally {
                  setBusy(null);
                }
              }}
            >
              <p className="text-sm">
                Check the provider portal for the resource created by this request. Enter its
                identity to reconcile this existing operation; this does not request another
                machine.
              </p>
              <Field label="Existing experiment UUID">
                <input
                  className={inputClass}
                  required
                  value={resolveExternalId}
                  onChange={(event) => setResolveExternalId(event.target.value)}
                />
              </Field>
              <button className={buttonClass} type="submit" disabled={busy === currentOperation.id}>
                Adopt this experiment and continue
              </button>
            </form>
          )}
          {currentOperation.allowed_actions.includes('confirm_absent') && (
            <ConfirmNothingCreated
              key={currentOperation.id}
              operation={currentOperation}
              onConfirmed={(operation) => receiveOperation(operation)}
            />
          )}
          <p className="mt-3 break-all text-xs text-muted">
            Request: {currentOperation.request_id}
          </p>
          <div className="mt-4 flex gap-2">
            {(['retry', 'cancel'] as const)
              .filter((action) => currentOperation.allowed_actions.includes(action))
              .map((action) => (
                <button
                  key={action}
                  className={buttonClass}
                  type="button"
                  disabled={busy === currentOperation.id}
                  onClick={async () => {
                    setBusy(currentOperation.id);
                    setError(null);
                    try {
                      receiveOperation(
                        (await actOnComputeOperation(currentOperation.id, action)).operation,
                      );
                    } catch (error) {
                      setError(getErrorMessage(error));
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  {action === 'retry' ? 'Retry operation' : 'Cancel operation'}
                </button>
              ))}
          </div>
          <ErrorNotice error={error} />
        </Panel>
      )}
    </section>
  );
}
