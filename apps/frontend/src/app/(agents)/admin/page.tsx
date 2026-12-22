'use client';

// Admin → Overview, what `/admin` and the account menu's Admin item open: what may
// need an administrator now, each card linking to the page where they act.
//
// Each card reads on its own, so one that fails says so and offers Retry
// while the rest still show. The waiting applications, the failed turns and
// the sensitive actions come from one route (`GET /admin/agent/overview`),
// which counts what no other read counts. The top token users come from
// `GET /admin/agent/overview/top-users`, which sums a week too large for one
// Usage read in batches and says which window it counted. The servers come
// from the routes the Servers page reads. The security checklist comes from
// its own route (`GET /admin/agent/overview/security-checks`).

import { useCallback, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { getAgentRunnerHosts } from '@/lib/api/admin';
import {
  getAdminOverview,
  getAdminOverviewTopUsers,
  getSecurityChecks,
} from '@/lib/api/adminOverview';
import { getComputeServers } from '@/lib/api/compute';

import { AdminNavigation } from './AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from './AdminPageHeader';
import { serverInventory } from './hosts/format';
import { currentServers } from './hosts/serverStatus';
import { useAdminRead } from './measurements/useAdminRead';
import {
  FailedTurnsCard,
  PendingApplicationsCard,
  SensitiveActionsCard,
  ServersCard,
  TopUsersCard,
} from './overview/cards';
import { SecurityChecklistCard } from './overview/SecurityChecklistCard';
import { AdminRequired } from './shared';

const ADMINS_ONLY = 'The overview is visible to admins only.';

/** The servers as the Servers page lists them, and the setting names audit sentences use. */
async function readServers(signal: AbortSignal) {
  const [inventory, pool] = await Promise.all([
    getComputeServers(signal),
    getAgentRunnerHosts(signal),
  ]);
  return {
    servers: currentServers(inventory, serverInventory(pool.hosts, pool.execution_profile)),
    definitions: pool.host_setting_definitions,
  };
}

/** One card's read, with its own Retry. */
function useCardRead<T>(read: (signal: AbortSignal) => Promise<T>, onDenied: () => void) {
  const [nonce, setNonce] = useState(0);
  const state = useAdminRead(read, nonce, onDenied);
  const retry = useCallback(() => setNonce((value) => value + 1), []);
  return [state, retry] as const;
}

export default function AdminOverviewPage() {
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) {
    return <AdminRequired message={ADMINS_ONLY} />;
  }
  return <OverviewView key={state.user?.id ?? 'admin'} userId={state.user?.id ?? null} />;
}

function OverviewView({ userId }: { userId: string | null }) {
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const [overview, retryOverview] = useCardRead(getAdminOverview, onDenied);
  const [servers, retryServers] = useCardRead(readServers, onDenied);
  const [topUsers, retryTopUsers] = useCardRead(getAdminOverviewTopUsers, onDenied);
  const [security, retrySecurity] = useCardRead(getSecurityChecks, onDenied);

  if (denied) return <AdminRequired message={ADMINS_ONLY} />;

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <AdminPageHeader
          section="Overview"
          description="Applications waiting, failed turns, servers, token use, security checks and recent sensitive actions."
          details="Each is linked to the page where you act on it."
        />
        <AdminNavigation current="overview" />
        {/* Two columns where each is at least 18rem wide, one column otherwise. */}
        <div className="mt-6 grid grid-cols-[repeat(auto-fit,minmax(min(100%,max(18rem,calc((100%_-_1rem)/2))),1fr))] gap-4">
          <PendingApplicationsCard read={overview} onRetry={retryOverview} />
          <FailedTurnsCard read={overview} onRetry={retryOverview} />
          <ServersCard
            read={{ ...servers, data: servers.data?.servers ?? null }}
            onRetry={retryServers}
          />
          <TopUsersCard read={topUsers} onRetry={retryTopUsers} />
          <SecurityChecklistCard read={security} onRetry={retrySecurity} />
          <SensitiveActionsCard
            read={overview}
            onRetry={retryOverview}
            userId={userId}
            definitions={servers.data?.definitions ?? []}
          />
        </div>
      </section>
    </div>
  );
}
