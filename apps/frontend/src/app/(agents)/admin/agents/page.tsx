'use client';

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from 'react';

import { useDrawn } from '@/components/ui/BelowRead';
import { GearIcon } from '@/components/features/settings/icons';
import { buttonClass } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageHeader } from '@/components/ui/PageHeader';
import { useAction } from '@/lib/useAction';
import { useRefocus } from '@/lib/useRefocus';

import { AdminPage } from '../AdminPage';
import type { NamedHost } from '../hosts/HostSettings';
import { Outlined } from '../outlines';
import { settingHref } from '../overview/security';
import { ReadNotice } from '../ReadNotice';
import { accessDenied, AdminRequired } from '../shared';
import { agentName } from './agentNames';
import { AgentTable, AgentTableOutline } from './AgentTable';
import { useRunnerPool } from './useRunnerPool';
import { useRuntimeUpgrades } from './useRuntimeUpgrades';
import { useRuntimeVersions } from './useRuntimeVersions';
import { VersionChangeDialog } from './VersionChangeDialog';
import {
  agentsOf,
  agentServers,
  downloads,
  isRelease,
  namedServers,
  type Agent,
  type VersionChange,
} from './versions';

const REGISTRY_SETTING = settingHref('runtime_registry_url');

export default function AdminAgentsPage() {
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  if (denied) return <AdminRequired message="Agent versions are visible to admins only." />;
  return <AgentsView onDenied={onDenied} />;
}

/**
 * An update that failed or still runs has a line of its own under its agent. The table waits for
 * the updates, a moment at most, so that no row moves when they are read.
 */
function useTableReady(servers: boolean, updates: boolean): boolean {
  const drawn = useDrawn(updates);
  return servers && drawn;
}

/** Focus for the menu of the agent the address names, as a search result in Settings does. */
function useNamedAgent(shown: boolean) {
  useEffect(() => {
    const id = window.location.hash.slice(1);
    if (!shown || !id.startsWith('agent-version-')) return;
    const menu = document.getElementById(id);
    menu?.focus();
    menu?.scrollIntoView?.({ block: 'center' });
  }, [shown]);
}

/** Focus for the menu of an agent whose Update has gone with the dialog it opened. */
function useMenuFocus(): (runtime: string) => void {
  const runtime = useRef('');
  const menu = useMemo<RefObject<HTMLElement>>(
    () => ({
      get current() {
        return document.getElementById(`agent-version-${runtime.current}`);
      },
    }),
    [],
  );
  const refocus = useRefocus(menu, menu);
  return (next) => {
    runtime.current = next;
    refocus([]);
  };
}

/** What new tasks do once `change` is made, for a screen reader; the table shows it. */
function outcome(agent: Agent, change: VersionChange): string {
  const name = agentName(agent.runtime);
  if (downloads(agent, change)) return `Installing ${name} ${change.to}.`;
  return change.to
    ? `New ${name} tasks use ${change.to}.`
    : `New ${name} tasks use each server’s default version.`;
}

/** One change of a version at a time: asked about, sent and told. */
function useVersionChange({
  setVersion,
  upgrades,
  onDenied,
}: {
  setVersion: ReturnType<typeof useRunnerPool>['setVersion'];
  upgrades: ReturnType<typeof useRuntimeUpgrades>;
  onDenied: () => void;
}) {
  const [change, setChange] = useState<VersionChange | null>(null);
  const [done, setDone] = useState('');
  const action = useAction();
  const refocusMenu = useMenuFocus();

  const ask = (next: VersionChange) => {
    action.clear();
    setDone('');
    setChange(next);
  };
  const close = () => {
    setChange(null);
    if (change) refocusMenu(change.runtime);
  };
  const send = async (agent: Agent, next: VersionChange) => {
    try {
      if (downloads(agent, next)) {
        await upgrades.update(next.runtime, next.to);
        return;
      }
      await setVersion(next.runtime, next.to || null);
      // A version chosen by hand withdraws an update.
      void upgrades.reload();
    } catch (cause) {
      if (accessDenied(cause)) onDenied();
      throw cause;
    }
  };
  const confirm = async (agent: Agent, next: VersionChange) => {
    if (!(await action.run(() => send(agent, next)))) return;
    setDone(outcome(agent, next));
    close();
  };
  return { change, done, ask, close, confirm, busy: Boolean(action.busy), error: action.error };
}

/** The names of the servers not yet on the saved package registry, which updates wait for. */
function waitingServers(hosts: string[], servers: NamedHost[]): string | null {
  if (hosts.length === 0) return null;
  const names = new Map(servers.map(({ name, host }) => [host.host, name]));
  return namedServers(hosts.map((host) => names.get(host) ?? host));
}

function ReadNotices({
  pool,
  upgrades,
}: {
  pool: ReturnType<typeof useRunnerPool>;
  upgrades: ReturnType<typeof useRuntimeUpgrades>;
}) {
  return (
    <>
      <ReadNotice
        error={pool.error}
        stale={pool.pool !== null}
        what="versions"
        onRetry={() => void pool.load()}
      />
      <ReadNotice
        error={upgrades.error && `Could not read the newest versions: ${upgrades.error}`}
        label="Retry the newest versions"
        onRetry={() => void upgrades.reload()}
      />
    </>
  );
}

/** Unmounted once a read or a change says admin access is gone, which stops every poll. */
function AgentsView({ onDenied }: { onDenied: () => void }) {
  const servers = useRunnerPool(onDenied);
  const { pool, load, setVersion } = servers;
  const upgrades = useRuntimeUpgrades({
    onAccessDenied: onDenied,
    onUpdated: () => void load(),
  });
  const { items } = upgrades;
  const releases = useRuntimeVersions({
    runtimes: items?.map((item) => item.runtime) ?? [],
    onAccessDenied: onDenied,
  });
  const named = useMemo(() => (pool ? agentServers(pool) : []), [pool]);
  const agents = agentsOf(named, pool?.runtime_versions ?? {}, items ?? [], releases);
  const { change, ...changing } = useVersionChange({ setVersion, upgrades, onDenied });
  const asked = change && agents.find(({ runtime }) => runtime === change.runtime);
  const waitingOn = waitingServers(upgrades.waitingOn, named);
  const ready = useTableReady(pool !== null, items !== null || upgrades.error !== null);
  useNamedAgent(ready && agents.length > 0);

  return (
    <AdminPage section="agents">
      <PageHeader
        title="Agents"
        about="Which version of each agent a new task starts with. Tasks that already started, and their forks, keep theirs."
        actions={
          <Link href={REGISTRY_SETTING} prefetch={false} className={buttonClass('secondary')}>
            <GearIcon />
            Package registry
          </Link>
        }
      />
      <p role="status" className="sr-only">
        {changing.done}
      </p>
      <ReadNotices pool={servers} upgrades={upgrades} />
      {(pool || !servers.error) && (
        <Outlined
          name="admin:agents"
          loading={!ready}
          label="Loading agents…"
          outline={<AgentTableOutline />}
        >
          {agents.length === 0 ? (
            <EmptyState className="py-4 text-sm">
              No server has reported available versions yet.
            </EmptyState>
          ) : (
            <>
              <AgentTable
                agents={agents}
                change={change}
                waiting={waitingOn !== null}
                reading={items === null && upgrades.error === null}
                onAsk={changing.ask}
              />
              {/* Read after the table is drawn, so it goes where it pushes nothing down. */}
              {waitingOn && (
                <p className="mt-4 break-words text-sm leading-6 text-status-warning">
                  Updates wait until every online server uses the saved agent package registry. Not
                  yet: {waitingOn}.
                </p>
              )}
            </>
          )}
        </Outlined>
      )}
      {change && asked && (
        <VersionChangeDialog
          agent={asked}
          change={change}
          waitingOn={isRelease(asked) ? null : waitingOn}
          busy={changing.busy}
          error={changing.error}
          onCancel={changing.close}
          onConfirm={() => void changing.confirm(asked, change)}
        />
      )}
    </AdminPage>
  );
}
