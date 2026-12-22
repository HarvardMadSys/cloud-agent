'use client';

// Each area reads on its own, so one that fails says so and offers Retry while the rest still show.

import { useCallback, useState } from 'react';

import { useAuth } from '@/components/providers';
import { getAgentRunnerHosts } from '@/lib/api/admin';
import {
  getAdminOverview,
  getAdminOverviewTopUsers,
  getSecurityChecks,
} from '@/lib/api/adminOverview';
import { getComputeServers } from '@/lib/api/compute';
import { PageHeader } from '@/components/ui/PageHeader';

import { AdminNavigation } from './AdminNavigation';
import { ADMIN_PAGE } from './adminPage';
import { DETAIL_COLUMN } from './console';
import { serverInventory } from './hosts/format';
import { currentServers } from './hosts/serverStatus';
import { useAdminRead } from './measurements/useAdminRead';
import { Attention } from './overview/Attention';
import { Figures } from './overview/Figures';
import { OverviewOutline } from './overview/OverviewOutline';
import { settled } from './overview/OverviewSection';
import {
  FailedTurnsSection,
  PendingApplicationsSection,
  SensitiveActionsSection,
  ServersSection,
  TopUsersSection,
} from './overview/sections';
import { SecurityChecklist } from './overview/SecurityChecklist';
import { Below, Outlined, useDrawn } from './outlines';
import { AdminRequired } from './shared';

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

function useAreaRead<T>(read: (signal: AbortSignal) => Promise<T>, onDenied: () => void) {
  const [nonce, setNonce] = useState(0);
  const state = useAdminRead(read, nonce, onDenied);
  const retry = useCallback(() => setNonce((value) => value + 1), []);
  return [state, retry] as const;
}

export default function AdminOverviewPage() {
  const userId = useAuth().state.user?.id ?? null;
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const [overview, retryOverview] = useAreaRead(getAdminOverview, onDenied);
  const [servers, retryServers] = useAreaRead(readServers, onDenied);
  const [topUsers, retryTopUsers] = useAreaRead(getAdminOverviewTopUsers, onDenied);
  const [security, retrySecurity] = useAreaRead(getSecurityChecks, onDenied);
  // The first block sums up these three, so the page is drawn once it has all its lines.
  const drawn = useDrawn(settled(overview) && settled(servers) && settled(security));

  if (denied) return <AdminRequired message="The overview is visible to admins only." />;
  const serverList = { ...servers, data: servers.data?.servers ?? null };

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <PageHeader
          size="admin"
          title="Overview"
          description="Applications waiting, failed turns, servers, token use, security checks and recent sensitive actions."
          details="Each is linked to the page where you act on it."
        />
        <AdminNavigation current="overview" />
        <div className="mt-6">
          <Outlined
            name="admin:overview"
            loading={!drawn}
            label="Loading…"
            outline={<OverviewOutline />}
            mounted
            className={DETAIL_COLUMN}
          >
            <Attention overview={overview} servers={serverList} security={security} />
            <Figures
              overview={overview}
              servers={serverList}
              topUsers={topUsers}
              security={security}
            />
            {/* Two abreast where each is at least 18rem wide, one under another otherwise. */}
            <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,max(18rem,calc((100%_-_3rem)/2))),1fr))] gap-x-12 gap-y-9">
              <PendingApplicationsSection read={overview} onRetry={retryOverview} />
              <FailedTurnsSection read={overview} onRetry={retryOverview} />
              <ServersSection read={serverList} onRetry={retryServers} />
              <TopUsersSection read={topUsers} onRetry={retryTopUsers} />
            </div>
            <Below ready={settled(topUsers)} className={DETAIL_COLUMN}>
              <SecurityChecklist read={security} onRetry={retrySecurity} />
              <SensitiveActionsSection
                read={overview}
                onRetry={retryOverview}
                userId={userId}
                definitions={servers.data?.definitions ?? []}
              />
            </Below>
          </Outlined>
        </div>
      </section>
    </div>
  );
}
