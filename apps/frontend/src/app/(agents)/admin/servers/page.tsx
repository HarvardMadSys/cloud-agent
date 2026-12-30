'use client';

// The list of servers, with where new sandboxes start. Each server's own page (`[id]`) has its
// load, its settings and what can be done with it.

import { useSearchParams } from 'next/navigation';
import { useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { PageHeader } from '@/components/ui/PageHeader';
import type { ComputeServerSnapshot } from '@/lib/api/compute';

import { AdminPage } from '../AdminPage';
import ComputeResources from '../hosts/ComputeResources';
import { placementHosts } from '../hosts/format';
import HostsBanners from '../hosts/HostsBanners';
import { ServerDefaultsNote } from '../hosts/HostSettings';
import PlacementControl from '../hosts/PlacementControl';
import { serverLoad } from '../hosts/serverLoad';
import { ServersFigures } from '../hosts/ServersFigures';
import { StaleReadNote } from '../hosts/StaleReadNote';
import { useHostActions } from '../hosts/useHostActions';
import { useRunnerPool } from '../hosts/useRunnerPool';
import { computeServers } from '../reads/servers';
import { asksForOperations, SERVERS_HREF } from '../serverName';
import { AdminRequired } from '../shared';
import { useServerMenus } from './serverMenus';

// A host heartbeats every 30 seconds, busy or idle, so ten missed heartbeats
// mean it has gone quiet, not that it is busy.
const QUIET_HOST_SECONDS = 300;

export default function AdminServersPage() {
  const { state } = useAuth();
  // Keyed on the account: switching users remounts the view, which aborts
  // every request and drops the pool rather than showing one account the
  // other's fleet.
  return <ServersView key={state.user?.id ?? 'admin'} />;
}

function ServersView() {
  const account = useSignedInAccount();
  const [inventory, setInventory] = useState<ComputeServerSnapshot | null>(() =>
    computeServers.last(account),
  );
  const showOperations = asksForOperations(useSearchParams());
  const runners = useRunnerPool();
  const actions = useHostActions(runners);
  const title = useRef<HTMLHeadingElement>(null);
  const menus = useServerMenus(runners, actions, title);
  const { pool, hosts, servers, elapsedMs, notice } = runners;
  const busy = runners.busy !== false;

  if (runners.denied) {
    return <AdminRequired message="Your access to the runner host pool was revoked." />;
  }

  const availableHosts = placementHosts(hosts, inventory, runners.executionProfile);
  const activeHost = pool?.activeHost ?? null;
  // Silence blocks new-chat placement on the selected host. Existing retained
  // chats have the same host-local dependency on each of their own owners.
  const staleActive = hosts.find((h) => h.active && h.seconds_since_seen > QUIET_HOST_SECONDS);

  return (
    <AdminPage section="servers">
      <ComputeResources
        showOperations={showOperations}
        // A reload after they are closed does not open them again.
        onOperationsClosed={() => {
          if (showOperations) window.history.replaceState(null, '', SERVERS_HREF);
        }}
        header={(headActions) => (
          <>
            <PageHeader titleRef={title} title="Servers" actions={headActions} />
            <ServerDefaultsNote />
          </>
        )}
        banners={
          <>
            <HostsBanners
              error={runners.error}
              onRetry={() => void runners.load()}
              notice={notice}
              quiet={
                staleActive && {
                  host: staleActive.host,
                  secondsSinceSeen: staleActive.seconds_since_seen,
                  readAtMs: runners.readAtMs,
                }
              }
            />
            {runners.refreshFailed && <StaleReadNote observedAt={pool?.observedAt} />}
          </>
        }
        figures={(shown) => (
          <ServersFigures
            servers={runners.refreshFailed ? { ...shown, error: 'The hosts were not read' } : shown}
            hosts={pool && !runners.refreshFailed ? hosts : null}
            allocations={inventory?.allocations ?? []}
            onDenied={runners.deny}
          />
        )}
        placementControl={
          <PlacementControl
            busy={busy}
            loaded={pool !== null}
            activeHost={activeHost}
            selectionUnavailable={
              activeHost !== null && !availableHosts.some((host) => host.host === activeHost)
            }
            availableHosts={availableHosts}
            servers={servers}
            computeInventory={inventory}
            onPin={actions.pin}
          />
        }
        hosts={hosts}
        onPool={runners.keep}
        loadOf={(ids) =>
          serverLoad(
            servers
              .map((server) => server.members.filter((member) => ids.includes(member.host)))
              .filter((members) => members.length > 0),
            elapsedMs,
          )
        }
        onHostsChanged={() => void runners.load(true)}
        onInventory={setInventory}
        activeHost={activeHost}
        serverGroups={pool === null ? undefined : servers}
        hostsPending={runners.loading}
        menus={menus}
      />
    </AdminPage>
  );
}
