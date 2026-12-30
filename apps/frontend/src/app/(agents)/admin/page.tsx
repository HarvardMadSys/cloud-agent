'use client';

// Each part reads on its own, so one that is slow or fails holds up none of the others.

import { useCallback, useState } from 'react';

import { useAuth } from '@/components/providers';
import { useDrawn } from '@/components/ui/BelowRead';
import { PageHeader } from '@/components/ui/PageHeader';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { useNow } from '@/lib/useNow';

import { AdminPage } from './AdminPage';
import { DETAIL_COLUMN, FINE_PRINT } from './console';
import { Outlined } from './outlines';
import { Attention } from './overview/Attention';
import { attentionItems } from './overview/attention';
import { Figures } from './overview/Figures';
import { LowerParts } from './overview/LowerParts';
import { OverviewOutline } from './overview/OverviewOutline';
import { useOverview, type OverviewReads } from './overview/useOverview';
import { ago, AdminRequired, Time } from './shared';

/** The lines of what is known, or null while nothing is and something is still coming. */
function knownItems(reads: OverviewReads, known: boolean) {
  const { queue, overview, servers, operations, pool, security, settings, audit } = reads;
  const items = attentionItems({
    queue: queue.data,
    overview: overview.data,
    servers: servers.data,
    operations: operations.data,
    pool: pool.data,
    security: security.data,
    settings: settings.data,
    audit: audit.data,
  });
  return items.length === 0 && !known ? null : items;
}

export default function AdminOverviewPage() {
  const userId = useAuth().state.user?.id ?? null;
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const { reads, known, sure, problem, refreshing, refresh, hostSettings, records } =
    useOverview(onDenied);
  // The first part has a line for each of these reads, so the page is drawn once it has them all.
  const drawn = useDrawn(known);

  if (denied) return <AdminRequired message="The overview is visible to admins only." />;

  return (
    <AdminPage section="overview">
      <PageHeader
        title="Overview"
        beside
        actions={
          <>
            <Updated at={reads.overview.data?.generated_at} />
            <RefreshButton busy={refreshing} onClick={refresh} />
          </>
        }
      />
      <Outlined
        name="admin:overview"
        loading={!drawn}
        label="Loading…"
        outline={<OverviewOutline />}
        className={DETAIL_COLUMN}
      >
        {problem && (
          <RetryNotice
            className="text-sm"
            message={problem.message}
            label="Try again"
            onRetry={problem.retry}
          />
        )}
        <Attention items={knownItems(reads, known)} unsure={!sure} />
        <Figures label="Headline figures" reads={reads} />
        <LowerParts reads={reads} hostSettings={hostSettings} records={records} userId={userId} />
      </Outlined>
    </AdminPage>
  );
}

/** Its place beside Refresh is as wide before it is known as right after. */
function Updated({ at }: { at: string | undefined }) {
  const now = useNow(at !== undefined);
  if (at === undefined)
    return (
      <span aria-hidden className={`invisible ${FINE_PRINT}`}>
        Updated just now
      </span>
    );
  return (
    <span className={FINE_PRINT}>
      Updated <Time value={at}>{ago(at, now)}</Time>
    </span>
  );
}
