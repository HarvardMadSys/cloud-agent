'use client';

import { useQuery, type UseQueryResult } from '@tanstack/react-query';
import { useCallback, useMemo, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { AdminAuditLogEntry, HostSettingDefinition } from '@/lib/api/admin';
import type { Configuration } from '@/lib/api/adminConfiguration';
import type { AdminOverview } from '@/lib/api/adminOverview';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAdminView, useBothViews } from '../adminKept';
import { adminQueueQuery, adminSettingsQuery, settingsChanged } from '../adminReads';
import { useRecordNames } from '../audit/useRecordNames';
import { auditLosses, overviewSummary, securityChecks } from '../reads/overview';
import { sandboxInventory } from '../reads/sandboxes';
import {
  autoScaling,
  computeConnections,
  computeOperations,
  computeServers,
  runnerPool,
} from '../reads/servers';
import { usage } from '../reads/usage';
import type { SandboxInventorySnapshot } from '../sandboxes/inventorySync';
import { listed } from '../settings/catalogue';
import { usePartRead, type PartRead } from '../useAdminRead';
import { useFailure } from '../useFailure';
import { windowFor } from '../usage/present';
import type { AttentionReads } from './attention';
import { dayTime, USAGE_DAYS } from './present';
import { overviewServers } from './servers';

export type UsageRead = Awaited<ReturnType<typeof usage.read>>;

export type OverviewReads = {
  [Part in keyof AttentionReads]: PartRead<NonNullable<AttentionReads[Part]>>;
} & {
  sandboxes: PartRead<SandboxInventorySnapshot>;
  week: PartRead<UsageRead>;
  connections: PartRead<unknown>;
};

/** What the parts are called in the line that says they could not be read. */
const NAMES: Record<keyof OverviewReads, string> = {
  queue: 'the queue',
  overview: 'applications and turns',
  servers: 'servers',
  operations: 'server operations',
  pool: 'auto-scaling',
  security: 'security checks',
  settings: 'settings',
  audit: 'the audit log',
  sandboxes: 'sandboxes',
  week: 'usage',
  connections: 'the names of cloud accounts and SSH keys',
};

const NO_DEFINITIONS: HostSettingDefinition[] = [];
const NO_SERVERS = new Map();
const NO_ENTRIES: AdminAuditLogEntry[] = [];

type Source<T> = PartRead<T> & {
  loading: boolean;
  retry: () => void;
  /** How old what it holds is, in milliseconds. */
  age: () => number;
};

const settled = ({ data, error }: PartRead<unknown>) => data !== null || error !== null;

/** Not every reason ends as a sentence does, and another one follows it. */
const ended = (reason: string) => (/[.!?…]$/.test(reason) ? reason : `${reason}.`);

interface Unsent {
  /** What the answer lacks. */
  name: string;
  /** Whose answer it is. */
  part: keyof OverviewReads;
}

/** What answers lack when the release before this one gave them, while the service is updated. */
function unsentOf(overview: AdminOverview | null, settings: Configuration | null): Unsent[] {
  const unsent: Unsent[] = [];
  const look = (part: Unsent['part'], name: string, sent: unknown) => {
    if (!sent) unsent.push({ part, name });
  };
  if (overview) {
    const { turns, pending_applications: pending, unfinished_deletions: deletions } = overview;
    look('overview', 'running turns', turns);
    look('overview', 'the names of those who wait', pending.names || pending.count === 0);
    look('overview', 'sandbox deletions', deletions);
  }
  if (settings) look('settings', 'the settings left to set up', settings.setup);
  return unsent;
}

/** What could not be read, in one line for the whole page, and what reads only that again. */
function problemOf(sources: Record<keyof OverviewReads, Source<unknown>>, unsent: Unsent[]) {
  const failed = (Object.keys(sources) as (keyof OverviewReads)[]).filter(
    (part) => sources[part].error !== null,
  );
  if (failed.length + unsent.length === 0) return null;
  const lost = failed.filter((part) => sources[part].data === null);
  const old = failed.filter((part) => sources[part].data !== null);
  const lines: string[] = [];
  if (lost.length > 0) {
    const reasons = new Set(lost.map((part) => ended(sources[part].error ?? '')));
    lines.push(`Could not load ${listed(lost.map((part) => NAMES[part]))}.`, ...reasons);
  }
  if (unsent.length > 0) {
    const names = listed(unsent.map(({ name }) => name));
    lines.push(`Could not load ${names}.`, 'The server did not send them.');
  }
  if (old.length > 0) {
    // The names are told of only where one is missing.
    const all =
      old.filter((part) => part !== 'connections').length === Object.keys(sources).length - 1;
    lines.push(`Could not refresh${all ? '' : ` ${listed(old.map((part) => NAMES[part]))}`}.`);
    const read = Date.now() - Math.max(...old.map((part) => sources[part].age()));
    if (Number.isFinite(read)) lines.push(`Showing ${dayTime(read)}.`);
  }
  return {
    message: lines.join(' '),
    retry: () => {
      const again = new Set([...failed, ...unsent.map(({ part }) => part)]);
      again.forEach((part) => sources[part].retry());
    },
  };
}

function useShared<T>(
  { data, error, isFetching, dataUpdatedAt }: UseQueryResult<T>,
  retry: () => void,
): Source<T> {
  return {
    data: data ?? null,
    error: useFailure(error ? getErrorMessage(error) : null, isFetching),
    loading: isFetching,
    retry,
    age: () => Date.now() - dataUpdatedAt,
  };
}

/**
 * The Overview's reads, each of which fills its own part. Most are what another page opens with
 * too, so what that page has read is here at once.
 */
export function useOverview(onDenied: () => void) {
  const account = useSignedInAccount();
  const [refreshKey, setRefreshKey] = useState(0);
  const [week, setWeek] = useState(() => windowFor(USAGE_DAYS));

  const readShared = useCallback(() => settingsChanged(account), [account]);
  const queue = useShared(useQuery(adminQueueQuery(account), appQueryClient), readShared);
  const settings = useShared(useQuery(adminSettingsQuery(account), appQueryClient), readShared);
  const overview = usePartRead(useAdminView(overviewSummary), refreshKey, onDenied);
  const inventory = usePartRead(
    useBothViews(useAdminView(computeServers), useAdminView(runnerPool)),
    refreshKey,
    onDenied,
  );
  const activity = usePartRead(useAdminView(computeOperations), refreshKey, onDenied);
  const pool = usePartRead(useAdminView(autoScaling), refreshKey, onDenied);
  const security = usePartRead(useAdminView(securityChecks), refreshKey, onDenied);
  const audit = usePartRead(useAdminView(auditLosses), refreshKey, onDenied);
  const sandboxes = usePartRead(
    useAdminView(sandboxInventory, 'running', false),
    refreshKey,
    onDenied,
  );
  const used = usePartRead(useAdminView(usage, USAGE_DAYS, week, 'shown'), 0, onDenied);
  // A window that ends now is another one at each read.
  const readWeek = useCallback(() => setWeek(windowFor(USAGE_DAYS)), []);

  const servers = useMemo(
    () => (inventory.data ? overviewServers(...inventory.data) : null),
    [inventory.data],
  );
  const { names, ...connections } = useRecordNames(
    servers?.names ?? NO_SERVERS,
    overview.data?.sensitive_events ?? NO_ENTRIES,
    refreshKey,
  );
  const sources = {
    queue,
    settings,
    overview: { ...overview, age: () => overviewSummary.age(account) },
    servers: { ...inventory, data: servers, age: () => computeServers.age(account) },
    operations: {
      ...activity,
      data: activity.data?.operations ?? null,
      age: () => computeOperations.age(account),
    },
    pool: { ...pool, age: () => autoScaling.age(account) },
    security: { ...security, age: () => securityChecks.age(account) },
    audit: { ...audit, age: () => auditLosses.age(account) },
    sandboxes: { ...sandboxes, age: () => sandboxInventory.age(account, 'running', false) },
    week: { ...used, retry: readWeek, age: () => usage.age(account, USAGE_DAYS, week, 'shown') },
    connections: { ...connections, age: () => computeConnections.age(account) },
  };
  const { sandboxes: _sandboxes, week: _week, connections: _connections, ...attention } = sources;
  const unsent = unsentOf(overview.data, settings.data);

  return {
    reads: sources satisfies OverviewReads as OverviewReads,
    /** Whether all that "Needs attention" is made from has answered or failed. */
    known: Object.values(attention).every(settled),
    /** Whether all of it answered, so that no line can be missing. */
    sure: Object.values(attention).every(({ data }) => data !== null) && unsent.length === 0,
    problem: problemOf(sources, unsent),
    refreshing: Object.values(sources).some(({ loading }) => loading),
    refresh: useCallback(() => {
      setRefreshKey((value) => value + 1);
      readWeek();
      readShared();
    }, [readShared, readWeek]),
    /** The names and units of the settings that servers take. */
    hostSettings: inventory.data?.[1].pool.host_setting_definitions ?? NO_DEFINITIONS,
    /** What the servers, cloud accounts and SSH keys in the recent changes are called. */
    records: names,
  };
}
