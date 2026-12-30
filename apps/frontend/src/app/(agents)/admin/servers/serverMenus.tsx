'use client';

// The menu of each server in the list, and what its entries open over the list. Both are those of
// the server's own page, where Pause is a button beside the menu.

import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import toast from 'react-hot-toast';

import { focusLost } from '@/components/features/admin/list/listFocus';
import { RowMenu } from '@/components/ui/RowMenu';
import type { ComputeOperation } from '@/lib/api/compute';

import type { ServerMenus } from '../hosts/ComputeResources';
import { withPool } from '../hosts/hostState';
import type { HostActions } from '../hosts/useHostActions';
import type { RunnerPool } from '../hosts/useRunnerPool';
import type { ServerInventory } from '../hosts/useServerInventory';
import { serverHref } from '../serverName';
import { findServer, serverNodes } from './[id]/oneServer';
import { ServerDialogs, type ServerDialog } from './[id]/ServerDialogs';
import { serverMenu } from './[id]/serverMenu';
import { useServer } from './[id]/useServer';

/** A dialog, the server it is about, and the button of the menu it was chosen from. */
interface Opened {
  id: string;
  dialog: ServerDialog;
  from: HTMLElement;
}

interface Known {
  pool: RunnerPool;
  inventory: ServerInventory;
}

function ListedServerMenu({
  id,
  pool,
  inventory,
  actions,
  onOpen,
}: Known & { id: string; actions: HostActions; onOpen: (opened: Opened) => void }) {
  const groups = pool.pool === null ? undefined : pool.servers;
  const servers = inventory.inventory && withPool(inventory.inventory, pool.hosts);
  const server = findServer(id, servers, groups);
  if (!server) return null;
  const items = serverMenu({
    server,
    nodes: serverNodes(server, pool.hosts, pool.executionProfile),
    pool,
    inventory,
    actions,
    withPause: true,
    onRelease: (from) => onOpen({ id, dialog: 'release', from }),
    onRemove: (from) => onOpen({ id, dialog: 'remove', from }),
  });
  return (
    <RowMenu
      label={`Actions for ${server.name}`}
      items={items}
      width={224}
      busy={pool.busy !== false}
    />
  );
}

function OpenedServer({
  id,
  dialog,
  from,
  pool,
  inventory,
  onOpen,
  onLeaving,
}: Known & Opened & { onOpen: (opened: Opened | null) => void; onLeaving: () => void }) {
  const router = useRouter();
  const server = useServer(id, pool, inventory);
  const gone = server === null;
  useEffect(() => {
    if (!gone) return;
    onLeaving();
    onOpen(null);
  }, [gone, onLeaving, onOpen]);
  if (!server) return null;
  return (
    <ServerDialogs
      open={dialog}
      onOpen={(next) => onOpen(next && { id, dialog: next, from })}
      server={server}
      nodes={serverNodes(server, pool.hosts, pool.executionProfile)}
      pool={pool}
      inventory={inventory}
      onOperation={(operation: ComputeOperation) => {
        inventory.keepOperation(operation);
        onOpen({ id, dialog: { operation: operation.id }, from });
      }}
      onHistory={() => {
        onOpen(null);
        router.push(serverHref(id, 'history'));
      }}
      onRemoved={(name) => {
        onOpen(null);
        toast.success(`${name} removed`);
      }}
      onGone={() => void Promise.all([pool.load(true), inventory.refresh()])}
      onLeaving={onLeaving}
    />
  );
}

/** What is open over the list. It keeps the focus on the page once the server has left it. */
function ListDialogs({
  opened,
  onOpen,
  title,
  pool,
  inventory,
}: Known & {
  opened: Opened | null;
  onOpen: (opened: Opened | null) => void;
  title: RefObject<HTMLElement>;
}) {
  const { acted } = pool;
  const { refresh } = inventory;
  useEffect(() => {
    if (acted > 0) void refresh();
  }, [acted, refresh]);
  /**
   * The button of a server that was released or removed from here, or that went while its dialog
   * was open. It is kept until the list no longer has the server, however long that takes, and
   * until nothing is open over the list, such as the operation of its release.
   */
  const leaving = useRef<HTMLElement | null>(null);
  const from = opened?.from ?? null;
  const onLeaving = useCallback(() => {
    leaving.current = from;
  }, [from]);
  useEffect(() => {
    if (opened || !leaving.current || leaving.current.isConnected) return;
    leaving.current = null;
    if (focusLost()) title.current?.focus({ preventScroll: true });
  });
  return (
    opened && (
      <OpenedServer
        {...opened}
        pool={pool}
        inventory={inventory}
        onOpen={onOpen}
        onLeaving={onLeaving}
      />
    )
  );
}

/** The menus of the list. `title` takes the focus where a server leaves the list with its menu. */
export function useServerMenus(
  pool: RunnerPool,
  actions: HostActions,
  title: RefObject<HTMLElement>,
): ServerMenus {
  const [opened, setOpened] = useState<Opened | null>(null);
  return {
    menu: (id, inventory) => (
      <ListedServerMenu
        id={id}
        pool={pool}
        inventory={inventory}
        actions={actions}
        onOpen={setOpened}
      />
    ),
    dialogs: (inventory) => (
      <ListDialogs
        opened={opened}
        onOpen={setOpened}
        title={title}
        pool={pool}
        inventory={inventory}
      />
    ),
  };
}
