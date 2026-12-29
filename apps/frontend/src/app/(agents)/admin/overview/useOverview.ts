'use client';

import { useQuery, type UseQueryResult } from '@tanstack/react-query';
import { useCallback, useMemo, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { AdminAuditLogResponse, HostSettingDefinition } from '@/lib/api/admin';
import type { AdminOverview } from '@/lib/api/adminOverview';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAdminView, useBothViews } from '../adminKept';
import { adminQueueQuery, adminSettingsQuery, settingsChanged } from '../adminReads';
import { overviewSummary, recentChanges, securityChecks } from '../reads/overview';
import { sandboxInventory } from '../reads/sandboxes';
import { computeOperations, computeServers, runnerPool } from '../reads/servers';
import { usage } from '../reads/usage';
import type { SandboxInventorySnapshot } from '../sandboxes/inventorySync';
import { listed } from '../settings/settingSecrets';
import { useAdminRead } from '../useAdminRead';
import { windowFor } from '../usage/present';
import type { AttentionReads } from './attention';
import { dayTime, USAGE_DAYS } from './present';
import { overviewServers } from './servers';

export type UsageRead = Awaited<ReturnType<typeof usage.read>>;

/** One read behind a part of the page: what it holds, and why it holds nothing newer. */
export interface PartRead<T> {
  data: T | null;
  error: string | null;
}

export type OverviewReads = {
  [Part in Exclude<keyof AttentionReads, 'audit'>]: PartRead<NonNullable<AttentionReads[Part]>>;
} & {
  audit: PartRead<AdminAuditLogResponse>;
  sandboxes: PartRead<SandboxInventorySnapshot>;
  week: PartRead<UsageRead>;
};

/** What the parts are called in the line that says they could not be read. */
const NAMES: Record<keyof OverviewReads, string> = {
  queue: 'the queue',
  overview: 'applications and turns',
  servers: 'servers',
  operations: 'server operations',
  security: 'security checks',
  settings: 'settings',
  audit: 'the audit log',
  sandboxes: 'sandboxes',
  week: 'usage',
};

const NO_DEFINITIONS: HostSettingDefinition[] = [];

type Source<T> = PartRead<T> & {
  loading: boolean;
  retry: () => void;
  /** How old what it holds is, in milliseconds. */
  age: () => number;
};

const settled = ({ data, error }: PartRead<unknown>) => data !== null || error !== null;

/** Not every reason ends as a sentence does, and another one follows it. */
const ended = (reason: string) => (/[.!?…]$/.test(reason) ? reason : `${reason}.`);

/** What the answer lacks when the release before this one gave it, while the service is updated. */
function unsentOf(overview: AdminOverview | null): string[] {
  if (overview === null) return [];
  const { turns, pending_applications: pending, unfinished_deletions: deletions } = overview;
  return [
    ...(turns ? [] : ['running turns']),
    ...(pending.names || pending.count === 0 ? [] : ['the names of those who wait']),
    ...(deletions ? [] : ['sandbox deletions']),
  ];
}

/** What could not be read, in one line for the whole page, and what reads only that again. */
function problemOf(sources: Record<keyof OverviewReads, Source<unknown>>, unsent: string[]) {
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
    lines.push(`Could not load ${listed(unsent)}.`, 'The server did not send them.');
  }
  if (old.length > 0) {
    const all = old.length === Object.keys(sources).length;
    lines.push(`Could not refresh${all ? '' : ` ${listed(old.map((part) => NAMES[part]))}`}.`);
    const read = Date.now() - Math.max(...old.map((part) => sources[part].age()));
    if (Number.isFinite(read)) lines.push(`Showing ${dayTime(read)}.`);
  }
  return {
    message: lines.join(' '),
    retry: () => {
      const again = unsent.length > 0 ? new Set([...failed, 'overview' as const]) : failed;
      again.forEach((part) => sources[part].retry());
    },
  };
}

/** Why the last read failed, also while the next one is under way: that is no answer yet. */
function useFailure(error: string | null, waiting: boolean): string | null {
  const [last, setLast] = useState(error);
  const failure = error ?? (waiting ? last : null);
  if (failure !== last) setLast(failure);
  return failure;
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

function useRead<T>(...asked: Parameters<typeof useAdminRead<T>>) {
  const read = useAdminRead(...asked);
  return { ...read, error: useFailure(read.error, read.loading) };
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
  const overview = useRead(useAdminView(overviewSummary), refreshKey, onDenied);
  const inventory = useRead(
    useBothViews(useAdminView(computeServers), useAdminView(runnerPool)),
    refreshKey,
    onDenied,
  );
  const activity = useRead(useAdminView(computeOperations), refreshKey, onDenied);
  const security = useRead(useAdminView(securityChecks), refreshKey, onDenied);
  const audit = useRead(useAdminView(recentChanges), refreshKey, onDenied);
  const sandboxes = useRead(useAdminView(sandboxInventory, 'running', false), refreshKey, onDenied);
  const used = useRead(useAdminView(usage, USAGE_DAYS, week, 'shown'), 0, onDenied);
  // A window that ends now is another one at each read.
  const readWeek = useCallback(() => setWeek(windowFor(USAGE_DAYS)), []);

  const servers = useMemo(
    () => (inventory.data ? overviewServers(...inventory.data) : null),
    [inventory.data],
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
    security: { ...security, age: () => securityChecks.age(account) },
    audit: { ...audit, age: () => recentChanges.age(account) },
    sandboxes: { ...sandboxes, age: () => sandboxInventory.age(account, 'running', false) },
    week: { ...used, retry: readWeek, age: () => usage.age(account, USAGE_DAYS, week, 'shown') },
  };
  const { sandboxes: _sandboxes, week: _week, ...attention } = sources;
  const unsent = unsentOf(overview.data);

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
  };
}
