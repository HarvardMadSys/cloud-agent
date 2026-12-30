'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type {
  ComputeAllocation,
  ComputeCatalog,
  ComputeConnection,
  ComputeOperation,
  ComputeServerSnapshot,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';
import { awaitsRead, startRead, usePoll } from '@/lib/usePoll';

import { useAgainAfterChange } from '../adminKept';
import {
  computeConnections,
  computeOperations,
  computeProviders,
  computeServers,
} from '../reads/servers';
import { accessDenied } from '../shared';
import { hasStopped, isMadeUpFor } from './operationWords';

/** How often the servers are read again while their page is shown. */
export const SERVERS_REFRESH_MS = 10_000;

const IN_FLIGHT = new Set(['pending', 'running', 'waiting']);

/** What a server's scheduled read or automatic renewal repeats: a newer one replaces it. */
function repeated({ kind, request_id, allocation_id }: ComputeOperation): string | null {
  if (allocation_id === null) return null;
  return kind === 'inspect' || request_id.startsWith('renew:') ? `${kind} ${allocation_id}` : null;
}

/** Newest first, as the API lists them. Of older renewals, only refused ones are left out. */
function withoutSuperseded(operations: ComputeOperation[]): ComputeOperation[] {
  const newer = new Set<string>();
  return operations.filter((operation) => {
    const key = repeated(operation);
    if (key === null) return true;
    if (newer.has(key)) {
      return operation.kind !== 'inspect' && !['blocked', 'failed'].includes(operation.state);
    }
    newer.add(key);
    return true;
  });
}

/**
 * Still going, or waiting for an administrator. The last renewal is always among the operations,
 * and one that stopped before the server was updated or replaced waits for nobody.
 */
export function isActive(operation: ComputeOperation, operations: ComputeOperation[]): boolean {
  if (IN_FLIGHT.has(operation.state)) return true;
  if (operation.kind === 'extend' && hasStopped(operation) && isMadeUpFor(operation, operations))
    return false;
  return operation.allowed_actions.length > 0;
}

export type ServerInventory = ReturnType<typeof useServerInventory>;

/**
 * What the control plane knows of its servers apart from their hosts: the ways to add one, the
 * saved accounts, the servers and their operations. The last visit's answers show until these are
 * read again, on opening and every ten seconds.
 */
export function useServerInventory({
  onHostsChanged,
  onInventory,
}: {
  /** An operation ended, which may have changed the pool of hosts. */
  onHostsChanged: () => void;
  onInventory?: (inventory: ComputeServerSnapshot) => void;
}) {
  const account = useSignedInAccount();
  const [kept] = useState(() => {
    const inventory = computeServers.last(account);
    return {
      inventory,
      readAt: inventory && new Date(Date.now() - computeServers.age(account)).toISOString(),
    };
  });
  const [catalog, setCatalog] = useState<ComputeCatalog | null>(() =>
    computeProviders.last(account),
  );
  // Whether the latest read of the providers failed, which leaves the catalog out of date.
  const [providersFailed, setProvidersFailed] = useState(false);
  const [serversFailed, setServersFailed] = useState(false);
  const [connections, setConnections] = useState<ComputeConnection[]>(
    () => computeConnections.last(account)?.connections ?? [],
  );
  const [inventory, setInventory] = useState<ComputeServerSnapshot | null>(kept.inventory);
  const [operations, setOperations] = useState<ComputeOperation[]>(
    () => computeOperations.last(account)?.operations ?? [],
  );
  // Unknown until a read has answered, now or on the last visit.
  const [operationsRead, setOperationsRead] = useState<'waiting' | 'failed' | 'read'>(() =>
    computeOperations.last(account) === null ? 'waiting' : 'read',
  );
  const { busy, error, run, fail } = useAction();
  const [readAt, setReadAt] = useState<string | null>(kept.readAt);
  const [denied, setDenied] = useState(false);
  const generation = useRef(0);
  /** The refresh in flight. */
  const reading = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  const previousOperations = useRef(operations);
  const told = useRef({ onHostsChanged, onInventory });
  told.current = { onHostsChanged, onInventory };

  const deny = useCallback(() => {
    // Drops the answers still on their way.
    generation.current += 1;
    setDenied(true);
    setCatalog(null);
    setConnections([]);
    setInventory(null);
    setOperations([]);
  }, []);
  const showInventory = useCallback((next: ComputeServerSnapshot) => {
    setInventory(next);
    told.current.onInventory?.(next);
  }, []);
  const showOperations = useCallback((next: ComputeOperation[]) => {
    const finished = next.some(
      (operation) =>
        !IN_FLIGHT.has(operation.state) &&
        previousOperations.current.some(
          (before) => before.id === operation.id && IN_FLIGHT.has(before.state),
        ),
    );
    if (finished) told.current.onHostsChanged();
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
    const show = async <T>(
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
      show(
        computeOperations.read(account),
        (answer) => showOperations(answer.operations),
        (failed) =>
          setOperationsRead((before) => (failed && before !== 'read' ? 'failed' : 'read')),
      ),
    ]);
    if (superseded()) return;
    reading.current = null;
    const failed = failures.find((cause) => cause !== null) ?? null;
    fail(failed);
    if (failed === null) setReadAt(new Date().toISOString());
  }, [account, deny, fail, showInventory, showOperations]);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    return () => {
      mounted.current = false;
      generation.current += 1;
    };
  }, [refresh]);
  usePoll(() => (awaitsRead(reading.current) ? undefined : refresh()), SERVERS_REFRESH_MS);
  useAgainAfterChange(() => void refresh());

  /** Shows what a change answered with, and reads everything again behind it. */
  const change = (apply: () => void) => {
    generation.current += 1;
    apply();
    void refresh();
  };

  return {
    catalog,
    providersFailed,
    connections,
    inventory,
    serversFailed,
    /** The servers have been read since the page opened. */
    current: inventory !== null && inventory !== kept.inventory,
    allocations: inventory?.allocations ?? NO_ALLOCATIONS,
    /** Every operation read. */
    operations,
    /** Whether `operations` holds an answer: one that failed later leaves the last one. */
    operationsRead,
    // Each scheduled inspection replaces the previous observation for that server, and each
    // automatic renewal the one refused before it. The API keeps the attempts; here, a failure
    // that recurs must not fill a list with copies of one condition.
    visibleOperations: withoutSuperseded(operations),
    readAt,
    denied,
    busy,
    error,
    run,
    refresh,
    keepOperation: (operation: ComputeOperation) =>
      change(() => {
        const known = previousOperations.current.filter((item) => item.id !== operation.id);
        // The next read may already find it finished.
        previousOperations.current = [operation, ...known];
        setOperations(previousOperations.current);
      }),
    keepConnection: (connection: ComputeConnection) =>
      change(() =>
        setConnections((current) => [
          connection,
          ...current.filter((item) => item.id !== connection.id),
        ]),
      ),
    /** Shows servers that another request has read, as after a save of their settings. */
    keepInventory: (next: ComputeServerSnapshot) => {
      if (mounted.current) change(() => showInventory(next));
    },
    keepAllocation: (allocation: ComputeAllocation) =>
      change(() =>
        setInventory(
          (current) =>
            current && {
              ...current,
              allocations: current.allocations.map((item) =>
                item.id === allocation.id ? allocation : item,
              ),
            },
        ),
      ),
  };
}

const NO_ALLOCATIONS: ComputeAllocation[] = [];
