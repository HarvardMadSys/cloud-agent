'use client';

import { StatusText } from '@/components/ui/StatusText';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { FormField } from '@/components/ui/FormField';
import {
  actOnComputeOperation,
  resolveComputeOperation,
  type ComputeAllocation,
  type ComputeCatalog,
  type ComputeConnection,
  type ComputeOperation,
  type ComputeServerSnapshot,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';
import { RowMenu } from '@/components/ui/RowMenu';
import { ErrorText } from '@/components/ui/ErrorText';

import AddComputeServer from './AddComputeServer';
import ConfirmNothingCreated from './ConfirmNothingCreated';
import RemoveComputeServer from './RemoveComputeServer';
import ServerDetail, { HostFeedback, RemovalSection, type ServerTab } from './ServerDetail';
import ServersHead from './ServersHead';
import { OperationList } from './ServerOperations';
import ComputeServerList, { LiveState, type ComputeServerGroup } from './ComputeServerList';
import { addServerBlocked, NO_SECRET_STORE } from './InventoryActions';
import { buttonClass, inputClass, OperationDetails, Panel } from './compute-ui';
import { allocationHosts, serverStatus } from './serverStatus';
import {
  computeConnections,
  computeOperations,
  computeProviders,
  computeServers,
} from '../reads/servers';
import { useAgainAfterChange } from '../adminKept';
import { FINE_PRINT, Notice, PAGE_STACK } from '../console';
import { useDrawn } from '../outlines';
import { awaitsRead, startRead } from '../pollRead';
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

/** The list is drawn once, when its rows, their figures and the controls over it are all known. */
function useListDrawn(hostsPending = false, ...read: boolean[]) {
  return useDrawn(!hostsPending && read.every(Boolean));
}

function SecretStoreNotice({ catalog, drawn }: { catalog: ComputeCatalog | null; drawn: boolean }) {
  if (!drawn || !catalog || catalog.secret_store_configured) return null;
  return <p className="text-sm text-status-warning">{NO_SECRET_STORE}</p>;
}

/** What the last visit read of the inventory, shown until it is read again. */
function useKeptInventory() {
  const account = useSignedInAccount();
  const [kept] = useState(() => {
    const distribution = computeServers.last(account);
    return {
      catalog: computeProviders.last(account),
      connections: computeConnections.last(account)?.connections ?? [],
      distribution,
      allocations: distribution?.allocations ?? [],
      operations: computeOperations.last(account)?.operations ?? [],
      readAt: distribution && new Date(Date.now() - computeServers.age(account)).toISOString(),
    };
  });
  return { account, kept };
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
  hostsPending,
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
  /** The page's heading, with the inventory's actions. */
  header?: (actions: ReactNode) => ReactNode;
  /** The page's own notices, shown under the heading row. */
  banners?: ReactNode;
  /** What the page adds under the inventory. */
  footer?: ReactNode;
  /** The page has yet to read the hosts that `serverGroups` and `loadOf` tell of. */
  hostsPending?: boolean;
  loadOf?: (hosts: string[]) => ServerLoad | null;
}) {
  const { account, kept } = useKeptInventory();
  const [catalog, setCatalog] = useState<ComputeCatalog | null>(kept.catalog);
  // Whether the latest read of the providers failed, which leaves the catalog out of date.
  const [providersFailed, setProvidersFailed] = useState(false);
  const [serversFailed, setServersFailed] = useState(false);
  const [connections, setConnections] = useState<ComputeConnection[]>(kept.connections);
  const [distribution, setDistribution] = useState<ComputeServerSnapshot | null>(kept.distribution);
  const [allocations, setAllocations] = useState<ComputeAllocation[]>(kept.allocations);
  const [operations, setOperations] = useState<ComputeOperation[]>(kept.operations);
  const [panel, setPanel] = useState<OpenPanel>(null);
  const [serverTab, setServerTab] = useState<ServerTab>('overview');
  const [operationOrigin, setOperationOrigin] = useState<OpenPanel>({ kind: 'operations' });
  const [error, setError] = useState<string | null>(null);
  const [removalNotice, setRemovalNotice] = useState<string | null>(null);
  const [readAt, setReadAt] = useState<string | null>(kept.readAt);
  const [denied, setDenied] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [resolveExternalId, setResolveExternalId] = useState('');
  const [showAllOperations, setShowAllOperations] = useState(false);
  const generation = useRef(0);
  /** The refresh in flight. */
  const reading = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  const previousOperations = useRef(operations);
  const hostsChanged = useRef(onHostsChanged);
  hostsChanged.current = onHostsChanged;
  const inventoryChanged = useRef(onInventory);
  inventoryChanged.current = onInventory;

  const deny = useCallback(() => {
    // Drops the answers still on their way.
    generation.current += 1;
    setDenied(true);
    setPanel(null);
    setCatalog(null);
    setConnections([]);
    setAllocations([]);
    setDistribution(null);
    setOperations([]);
  }, []);
  const showInventory = useCallback((next: ComputeServerSnapshot) => {
    setAllocations(next.allocations);
    setDistribution(next);
    inventoryChanged.current?.(next);
  }, []);
  const showOperations = useCallback((next: ComputeOperation[]) => {
    const finished = next.some(
      (operation) =>
        !IN_FLIGHT.has(operation.state) &&
        previousOperations.current.some(
          (before) => before.id === operation.id && IN_FLIGHT.has(before.state),
        ),
    );
    if (finished) hostsChanged.current();
    previousOperations.current = next;
    setOperations(next);
  }, []);

  /** Reads everything again, in place of a refresh in flight: its answers may predate a change. */
  const refresh = useCallback(async () => {
    const current = ++generation.current;
    reading.current = startRead();
    const superseded = () => !mounted.current || current !== generation.current;
    // Each read shows its answer as soon as it has one: the operations take far longer than the
    // servers, and a failed catalog must not conceal a continuing operation or the Host controls.
    const show = async <T,>(
      read: Promise<T>,
      apply: (answer: T) => void,
      settled?: (failed: boolean) => void,
    ): Promise<unknown> => {
      try {
        const answer = await read;
        if (superseded()) return null;
        apply(answer);
        settled?.(false);
        return null;
      } catch (cause) {
        if (superseded()) return null;
        if (accessDenied(cause)) deny();
        else settled?.(true);
        return cause;
      }
    };
    const failures = await Promise.all([
      show(computeProviders.read(account), setCatalog, setProvidersFailed),
      show(computeConnections.read(account), (answer) => setConnections(answer.connections)),
      show(computeServers.read(account), showInventory, setServersFailed),
      show(computeOperations.read(account), (answer) => showOperations(answer.operations)),
    ]);
    if (superseded()) return;
    reading.current = null;
    const failed = failures.find((cause) => cause !== null);
    setError(failed === undefined ? null : getErrorMessage(failed));
    if (failed === undefined) setReadAt(new Date().toISOString());
  }, [account, deny, showInventory, showOperations]);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    const timer = setInterval(() => {
      if (!document.hidden && !awaitsRead(reading.current)) void refresh();
    }, 10_000);
    return () => {
      mounted.current = false;
      generation.current += 1;
      clearInterval(timer);
    };
  }, [refresh]);
  useAgainAfterChange(() => void refresh());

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
    const wanted = new URLSearchParams(window.location.search).get('server');
    const found = wanted !== null && allocations.some((item) => item.id === wanted);
    if (found) openResource(wanted);
    // Opened once, with the first inventory that has it or else the first one read, which one kept
    // from before is not; later refreshes leave the panel alone.
    linkedServer.current = found || distribution !== kept.distribution;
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
  const hostFeedback = <HostFeedback notice={hostNotice} />;
  function placementControls(hosts: string[]) {
    if (selectedHost && hosts.includes(selectedHost))
      return <StatusText tone="info">Default location for new sandboxes</StatusText>;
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

  const drawn = useListDrawn(
    hostsPending,
    catalog !== null || providersFailed,
    distribution !== null || serversFailed,
  );

  if (denied)
    return (
      <ErrorText className="mt-6 text-sm" role="alert">
        Resource management access was revoked.
      </ErrorText>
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
      {removalNotice && <Notice>{removalNotice}</Notice>}
      <SecretStoreNotice catalog={catalog} drawn={drawn} />
      {error && (
        <div>
          <Notice error>{error}</Notice>
          <p className={FINE_PRINT}>
            Last updated <Time value={readAt} fallback="Not observed" />. Displayed data may be
            stale.
          </p>
          <button
            className="ui-focus-ring mt-1 rounded text-sm text-secondary underline underline-offset-2 hover:text-foreground"
            type="button"
            onClick={() => void refresh()}
          >
            Refresh resource state
          </button>
        </div>
      )}
      <ComputeServerList
        loading={!drawn}
        footer={footer}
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
      {panel?.kind === 'operations' && (
        <Panel title="Server activity" onClose={() => setPanel(null)}>
          <OperationList
            operations={shownOperations}
            active={pending.length}
            showAll={showAllOperations}
            onShowAll={setShowAllOperations}
            nameOf={(operation) =>
              allocations.find((item) => item.id === operation.allocation_id)?.name ?? 'New server'
            }
            onOpen={openOperation}
          />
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
            <RowMenu
              endsRow={false}
              label="Server actions"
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
            <div className="flex flex-col gap-8">
              <div>
                {hostFeedback}
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  {placementControls(panel.hosts)}
                </div>
                {renderHostControls?.(panel.hosts)}
              </div>
              <RemovalSection
                hint="Stop the host agent first, then remove its records. The machine and its files stay intact."
                onRemove={() => setServerTab('remove')}
              />
            </div>
          )}
        </Panel>
      )}
      {currentAllocation && (
        <Panel
          title={currentAllocation.name}
          status={
            <LiveState
              read={() =>
                serverStatus(currentAllocation, allocationHosts(currentAllocation, distribution))
              }
            />
          }
          onClose={closeServer}
          actions={<RowMenu endsRow={false} label="Server actions" items={resourceActions} />}
        >
          {hostFeedback}
          <ServerDetail
            allocation={currentAllocation}
            allocations={allocations}
            catalog={catalog}
            connections={connections}
            operations={operations}
            activity={visibleOperations}
            tab={serverTab}
            onTab={setServerTab}
            release={releaseAction}
            placement={placementControls(currentAllocation.nodes.flatMap((node) => node.hosts))}
            hostControls={renderHostControls?.(
              currentAllocation.nodes.flatMap((node) => node.hosts),
            )}
            onOperation={receiveOperation}
            onShowOperation={openOperation}
            onConnectionSaved={saveConnectionInList}
            onPolicySaved={(allocation) => {
              generation.current += 1;
              setAllocations((current) =>
                current.map((item) => (item.id === allocation.id ? allocation : item)),
              );
              void refresh();
            }}
            onRemoved={() => removedServer(currentAllocation.name)}
            onPartialRemoval={partialRemoval}
          />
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
              <p className="text-sm leading-6 text-secondary">
                Check the provider portal for the resource created by this request. Enter its
                identity to reconcile this existing operation; this does not request another
                machine.
              </p>
              <FormField layout="setting" label="Existing experiment UUID">
                <input
                  className={inputClass}
                  required
                  value={resolveExternalId}
                  onChange={(event) => setResolveExternalId(event.target.value)}
                />
              </FormField>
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
          <div className="mt-4 flex flex-wrap gap-2">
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
          <Notice error className="my-3">
            {error}
          </Notice>
        </Panel>
      )}
    </section>
  );
}
