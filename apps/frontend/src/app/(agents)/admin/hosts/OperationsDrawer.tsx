'use client';

import Link from 'next/link';
import { useEffect, useId, useRef, useState, type RefObject } from 'react';

import { Drawer } from '@/components/ui/Drawer';
import { EmptyState } from '@/components/ui/EmptyState';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Section } from '@/components/ui/Section';
import { ShowMore } from '@/components/ui/ShowMore';
import { StatusText } from '@/components/ui/StatusText';
import type { ComputeOperation } from '@/lib/api/compute';

import { serverHref } from '../serverName';
import { operationTone } from './compute-ui';
import { OperationBody, OperationTime } from './OperationBody';
import { operationState, operationTitle } from './operationWords';
import { isActive, type ServerInventory } from './useServerInventory';

/** How many finished operations show before the rest is asked for. */
const FINISHED_SHOWN = 20;

function OperationState({ operation }: { operation: ComputeOperation }) {
  return <StatusText tone={operationTone(operation.state)}>{operationState(operation)}</StatusText>;
}

/** What is under way or waits for an administrator, with what can be done, and what finished. */
export function OperationsDrawer({
  inventory,
  returnFocus,
  onClose,
}: {
  inventory: ServerInventory;
  /** The button that opens it, also when the page's address did. */
  returnFocus: RefObject<HTMLElement>;
  onClose: () => void;
}) {
  const { visibleOperations, operationsRead } = inventory;
  const [all, setAll] = useState(false);
  const list = useRef<HTMLUListElement>(null);
  const body = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // An operation that was just cancelled moves down, and its button had the focus.
    if (document.activeElement === document.body) body.current?.focus();
  }, [visibleOperations]);
  const active = (operation: ComputeOperation) => isActive(operation, visibleOperations);
  const open = visibleOperations.filter(active);
  const finished = visibleOperations.filter((operation) => !active(operation));
  const shown = all ? finished : finished.slice(0, FINISHED_SHOWN);
  return (
    <Drawer title="Operations" returnFocus={returnFocus} onClose={onClose} lang="en">
      {visibleOperations.length === 0 && operationsRead === 'waiting' ? (
        <LoadingLine>Loading operations…</LoadingLine>
      ) : visibleOperations.length === 0 && operationsRead === 'failed' ? (
        <EmptyState className="text-sm">The operations could not be read.</EmptyState>
      ) : (
        <div ref={body} tabIndex={-1} className="flex flex-col gap-6 outline-none">
          <Section title="Under way" level={3} ruled={false}>
            {open.length === 0 ? (
              <EmptyState className="py-2 text-sm">Nothing is under way.</EmptyState>
            ) : (
              <ul>
                {open.map((operation) => (
                  <Item key={operation.id} operation={operation} inventory={inventory} />
                ))}
              </ul>
            )}
          </Section>
          {finished.length > 0 && (
            <Section title="Finished" level={3} ruled={false}>
              <ul ref={list}>
                {shown.map((operation) => (
                  <Item key={operation.id} operation={operation} inventory={inventory} />
                ))}
              </ul>
              {shown.length < finished.length && (
                <ShowMore look="button" list={list} className="mt-3" onClick={() => setAll(true)}>
                  Show {finished.length - shown.length} more
                </ShowMore>
              )}
            </Section>
          )}
        </div>
      )}
    </Drawer>
  );
}

function Item({
  operation,
  inventory: { allocations, keepOperation, refresh },
}: {
  operation: ComputeOperation;
  inventory: ServerInventory;
}) {
  const id = useId();
  const title = operationTitle(operation, allocations);
  const server = allocations.find((item) => item.id === operation.allocation_id);
  return (
    <li className="border-b border-border/60 py-3">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p id={id} className="text-sm font-medium leading-5 [overflow-wrap:anywhere]">
            {server ? (
              <Link
                href={serverHref(server.id)}
                className="ui-focus-ring relative rounded-sm underline-offset-2 hover:text-accent hover:underline [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:inset-x-0 [@media(pointer:coarse)]:after:-inset-y-3.5 [@media(pointer:coarse)]:after:content-['']"
              >
                {title}
              </Link>
            ) : (
              title
            )}
          </p>
          <p className="text-xs leading-5 text-muted">
            <OperationTime operation={operation} />
          </p>
        </div>
        <span className="shrink-0 text-sm leading-5">
          <OperationState operation={operation} />
        </span>
      </div>
      <OperationBody
        operation={operation}
        titleId={id}
        server={server?.name}
        onOperation={keepOperation}
        onRefused={() => void refresh()}
      />
    </li>
  );
}

/** One operation of the server whose page this is on. */
export function OperationDrawer({
  id,
  inventory: { allocations, operations, keepOperation, refresh },
  onClose,
}: {
  id: string;
  inventory: ServerInventory;
  onClose: () => void;
}) {
  const titleId = useId();
  const operation = operations.find((item) => item.id === id);
  if (!operation) return null;
  return (
    <Drawer
      title={<span id={titleId}>{operationTitle(operation, allocations)}</span>}
      description={<OperationTime operation={operation} />}
      onClose={onClose}
      lang="en"
    >
      <OperationState operation={operation} />
      <OperationBody
        key={operation.id}
        operation={operation}
        titleId={titleId}
        server={allocations.find((item) => item.id === operation.allocation_id)?.name}
        open
        onOperation={keepOperation}
        onRefused={() => void refresh()}
      />
    </Drawer>
  );
}
