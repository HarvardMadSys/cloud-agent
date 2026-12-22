'use client';

import { queryOptions, useQuery, type QueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { getAgentAdminSettings, type AgentAdminSettings } from '@/lib/api/adminSettings';
import { getAdminQueueStatus, type AdminQueueStatus } from '@/lib/api/queueStatus';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { accessDenied } from './shared';

// The two answers that every admin page shows something of: the deployment's settings, for the
// setup notice, and whether queued turns are starting. The Admin area reads each once, and every
// page shows that answer until it is as old as the ages below. `AdminReads` then reads it again in
// the background. A failed read keeps the answer before it; a refused one empties it, as signing
// out does.
//
// A change this tab makes is shown at once (`saveAdminSettings`, `settingsChanged`). Another
// administrator's arrives with the next background read, or when the Settings page opens, which
// always reads the settings itself.

/** The settings answer is large, and a page needs only its setup status. */
export const ADMIN_SETTINGS_REFRESH_MS = 5 * 60_000;
export const ADMIN_QUEUE_REFRESH_MS = 60_000;

type Account = string | undefined;

const ADMIN_READS = 'admin-reads';
const accountReads = (account: Account) => [ADMIN_READS, account ?? null];

function sharedRead<T>(
  account: Account,
  name: string,
  refreshMs: number,
  read: (signal: AbortSignal) => Promise<T>,
) {
  const queryKey = [...accountReads(account), name];
  return queryOptions({
    queryKey,
    queryFn: async ({ client, signal }) => {
      try {
        return await read(signal);
      } catch (cause) {
        if (accessDenied(cause)) {
          client
            .getQueryCache()
            .find({ queryKey })
            ?.setState({ data: undefined, dataUpdatedAt: 0 });
        }
        throw cause;
      }
    },
    staleTime: refreshMs,
    // While offline a read fails at once, as every other read here does, and is not left waiting.
    networkMode: 'always',
  });
}

/** `recoveryToken` reads them for administrator setup, which has no session. */
export function adminSettingsQuery(account: Account, recoveryToken?: string) {
  return sharedRead(account, 'settings', ADMIN_SETTINGS_REFRESH_MS, (signal) =>
    getAgentAdminSettings(signal, recoveryToken),
  );
}

function adminQueueQuery(account: Account) {
  return sharedRead(account, 'queue-status', ADMIN_QUEUE_REFRESH_MS, getAdminQueueStatus);
}

const setupOf = (settings: AgentAdminSettings) => settings.setup;

/** Undefined until the settings are read, or when they cannot be. */
export function useAdminSetup(): AgentAdminSettings['setup'] {
  const query = adminSettingsQuery(useSignedInAccount());
  return useQuery({ ...query, select: setupOf }, appQueryClient).data;
}

/** Undefined until the queue is read, or when it cannot be. */
export function useAdminQueueStatus(): AdminQueueStatus | undefined {
  return useQuery(adminQueueQuery(useSignedInAccount()), appQueryClient).data;
}

/** Reads one of them again each time it is `refreshMs` old, while Admin is open and visible. */
function useKeptFresh<T>(
  queryOf: (account: Account) => ReturnType<typeof sharedRead<T>>,
  refreshMs: number,
) {
  const account = useSignedInAccount();
  // Holds the answer, and a read under way, while one page replaces another.
  useQuery(queryOf(account), appQueryClient);
  useEffect(() => {
    const query = queryOf(account);
    return pollWhileVisible(async () => {
      // Sends nothing while the answer is recent, whichever view read it.
      await appQueryClient.query(query).catch(() => undefined);
      const readAt = appQueryClient.getQueryState(query.queryKey)?.dataUpdatedAt ?? 0;
      const left = readAt + refreshMs - Date.now();
      return left > 0 ? left : refreshMs;
    });
  }, [account, queryOf, refreshMs]);
}

/** Reads both for the Admin area and keeps them recent. The admin layout mounts it once. */
export function AdminReads() {
  useKeptFresh(adminSettingsQuery, ADMIN_SETTINGS_REFRESH_MS);
  useKeptFresh(adminQueueQuery, ADMIN_QUEUE_REFRESH_MS);
  return null;
}

/** Once the account may no longer administer the deployment. */
export function forgetAdminReads() {
  appQueryClient.removeQueries({ queryKey: [ADMIN_READS] });
}

/**
 * Sends a save of the settings and shares its answer. Until that arrives the shared answers count
 * as old, so after a save that failed, or that its editor left, the next page reads them again.
 */
export async function saveAdminSettings(
  client: QueryClient,
  account: Account,
  signal: AbortSignal,
  send: () => Promise<AgentAdminSettings>,
): Promise<AgentAdminSettings> {
  const { queryKey } = adminSettingsQuery(account);
  // A read begun before the answer may hold the settings from before the save.
  const dropReads = () => void client.cancelQueries({ queryKey });
  dropReads();
  void client.invalidateQueries({ queryKey: accountReads(account), refetchType: 'none' });
  const saved = await send();
  if (signal.aborted) return saved;
  dropReads();
  client.setQueryData(queryKey, saved);
  return saved;
}

/** After this tab changed the settings by another route, such as creating the GitHub App. */
export function settingsChanged(account: Account) {
  const reads = { queryKey: accountReads(account) };
  void appQueryClient.cancelQueries(reads);
  void appQueryClient.invalidateQueries(reads);
}
