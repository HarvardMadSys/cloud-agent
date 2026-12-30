'use client';

import Link from 'next/link';
import { useState } from 'react';

import { useAuth } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { Drawer } from '@/components/ui/Drawer';
import { EmptyState } from '@/components/ui/EmptyState';
import { SearchField } from '@/components/ui/SearchField';
import { useConfirm } from '@/components/ui/useConfirm';
import {
  forgetAgentRunnerHost,
  type AdminAuditLogEntry,
  type AgentRunnerHostPool,
} from '@/lib/api/admin';
import { removeComputeServer } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { useAdminView } from '../adminKept';
import { AuditActor } from '../audit/AuditActor';
import { Notice } from '../console';
import { serverRemovals } from '../reads/removals';
import { serverHref } from '../serverName';
import { ADMIN_CONFIRM, ago, Time } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { endOf, matchingRemoved, removedServerId, type RemovedServer } from './removedServers';

const ignoreDenied = () => undefined;

/** Up to this many are found without a search, as on the page. */
const FEW = 5;

/** The servers out of use, why and since when, with the way to drop their records. */
export function RemovedServersDrawer({
  servers,
  onPool,
  onForgotten,
  onClose,
}: {
  servers: RemovedServer[];
  /** The pool that forgetting a host answered with. */
  onPool: (pool: AgentRunnerHostPool) => void;
  /** A managed server's record is gone, or was refused to go: read the servers again. */
  onForgotten: () => void;
  onClose: () => void;
}) {
  // Without it the list says why each one is out of use, only not by whom.
  const removals = useAdminRead(useAdminView(serverRemovals), 0, ignoreDenied).data ?? [];
  const [search, setSearch] = useState('');
  const shown = matchingRemoved(servers, removals, search);
  return (
    <Drawer title="Removed servers" onClose={onClose} lang="en">
      {(servers.length > FEW || search !== '') && (
        <SearchField
          label="Search removed servers"
          placeholder="Find a server…"
          value={search}
          onChange={setSearch}
          className="mb-2 mt-1 w-full"
        />
      )}
      {shown.length === 0 ? (
        <EmptyState className="py-2 text-sm">
          {servers.length === 0 ? 'No removed servers.' : 'No matching servers.'}
        </EmptyState>
      ) : (
        <ul>
          {shown.map((server) => (
            <Row key={removedServerId(server)} {...{ server, removals, onPool, onForgotten }} />
          ))}
        </ul>
      )}
    </Drawer>
  );
}

function Row({
  server,
  removals,
  onPool,
  onForgotten,
}: {
  server: RemovedServer;
  removals: AdminAuditLogEntry[];
  onPool: (pool: AgentRunnerHostPool) => void;
  onForgotten: () => void;
}) {
  const { name, source, allocation } = server;
  const userId = useAuth().state.user?.id ?? null;
  const { confirm, confirmation } = useConfirm(ADMIN_CONFIRM);
  const { busy, error, run } = useAction();
  const { why, at, by } = endOf(server, removals);

  const forget = async () => {
    const agreed = await confirm({
      title: `Forget ${name}?`,
      danger: true,
      confirmLabel: 'Forget',
      children: allocation
        ? 'Its record is deleted here. The Audit log keeps what was done.'
        : 'Its record is deleted here. The machine and its files stay as they are.',
    });
    if (!agreed) return;
    void run(async () => {
      if (!server.allocation) return onPool(await forgetAgentRunnerHost(server.host));
      try {
        await removeComputeServer(server.allocation.id, server.allocation.revision);
      } finally {
        onForgotten();
      }
    });
  };

  return (
    <li className="border-b border-border/60 py-2.5">
      <div className="flex items-center justify-between gap-4">
        <div className="min-w-0 text-sm leading-5 [overflow-wrap:anywhere]">
          <Link
            href={serverHref(removedServerId(server))}
            className="ui-focus-ring rounded-sm font-medium underline-offset-2 hover:text-accent hover:underline [@media(pointer:coarse)]:inline-flex [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:items-center"
          >
            {name}
          </Link>{' '}
          <span className="text-muted">{source}</span>
          <p className="text-xs leading-5 text-muted">
            {why}
            {at && (
              <>
                {' '}
                <Time value={at}>{ago(at)}</Time>
              </>
            )}
            {by && (
              <>
                , <AuditActor actor={by} currentUserId={userId} />
              </>
            )}
          </p>
        </div>
        <Button
          look="ghost"
          size="sm"
          className="shrink-0"
          busy={busy !== false}
          onClick={() => void forget()}
        >
          Forget
        </Button>
      </div>
      <Notice error className="mt-2">
        {error}
      </Notice>
      {confirmation}
    </li>
  );
}
