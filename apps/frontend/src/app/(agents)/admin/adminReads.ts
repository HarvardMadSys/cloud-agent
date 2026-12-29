'use client';

import { CancelledError, queryOptions, useQuery, type QueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { getAgentAdminSettings, type AgentAdminSettings } from '@/lib/api/adminSettings';
import { getAdminQueueStatus, type AdminQueueStatus } from '@/lib/api/queueStatus';
import { isUnanswered } from '@/lib/api/serverReach';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { APIError } from '@/lib/utils/errors';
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
/** Longer than the API client may wait before it repeats a read that was refused for its rate. */
export const ADMIN_READ_LIMIT_MS = 60_000;
/** How long the server is given to finish a change whose answer will not come. */
export const ADMIN_UNANSWERED_CHANGE_MS = 5_000;

type Account = string | undefined;

const ADMIN_READS = 'admin-reads';
const accountReads = (account: Account) => [ADMIN_READS, account ?? null];

/** Gives a read up after a while, since every later view would wait for the same one. */
export async function withinLimit<T>(
  read: (signal: AbortSignal) => Promise<T>,
  dropped: AbortSignal,
): Promise<T> {
  const controller = new AbortController();
  const drop = () => controller.abort();
  dropped.addEventListener('abort', drop);
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      reject(new APIError('TIMEOUT_ERROR', 'The read took too long.'));
      controller.abort();
    }, ADMIN_READ_LIMIT_MS);
  });
  try {
    return await Promise.race([read(controller.signal), late]);
  } finally {
    clearTimeout(timer);
    dropped.removeEventListener('abort', drop);
  }
}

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
        return await withinLimit(read, signal);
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

export function adminQueueQuery(account: Account) {
  return sharedRead(account, 'queue-status', ADMIN_QUEUE_REFRESH_MS, getAdminQueueStatus);
}

const setupOf = (settings: AgentAdminSettings) => settings.setup;

/** Undefined until the settings are read, or when they cannot be. */
export function useAdminSetup(): AgentAdminSettings['setup'] {
  const query = adminSettingsQuery(useSignedInAccount());
  return useQuery({ ...query, select: setupOf }, appQueryClient).data;
}

const definitionsOf = (settings: AgentAdminSettings) => settings.definitions;

/** Undefined until the settings are read, or when they cannot be. */
export function useApplicationDefinitions(): AgentAdminSettings['definitions'] | undefined {
  const query = adminSettingsQuery(useSignedInAccount());
  return useQuery({ ...query, select: definitionsOf }, appQueryClient).data;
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
 * Reads the settings anew, or joins a read under way, and resolves once that read has answered. A
 * change of the settings cancels the reads begun before it, and a cancelled read resolves with the
 * answer before it, so this then reads again.
 */
export async function readAdminSettings(
  client: QueryClient,
  account: Account,
  signal: AbortSignal,
  recoveryToken?: string,
): Promise<AgentAdminSettings> {
  const query = { ...adminSettingsQuery(account, recoveryToken), staleTime: 0 };
  const answers = () => client.getQueryState(query.queryKey)?.dataUpdateCount ?? 0;
  const before = answers();
  for (;;) {
    // Whatever the clock says: once it was set back, an answer from before would count as recent.
    void client.invalidateQueries({ queryKey: query.queryKey, refetchType: 'none' });
    try {
      const settings = await client.query(query);
      if (signal.aborted || answers() !== before) return settings;
    } catch (cause) {
      const cancelled = cause instanceof CancelledError && cause.revert;
      if (signal.aborted || !cancelled) throw cause;
    }
  }
}

/**
 * Sends a save of the settings and shares its answer. Until it arrives the shared answers count as
 * old, and a read begun before it is dropped, since it may hold the settings from before the save.
 */
export async function saveAdminSettings(
  client: QueryClient,
  account: Account,
  signal: AbortSignal,
  send: () => Promise<AgentAdminSettings>,
): Promise<void> {
  const { queryKey } = adminSettingsQuery(account);
  void client.cancelQueries({ queryKey });
  void client.invalidateQueries({ queryKey: accountReads(account), refetchType: 'none' });
  try {
    const saved = await send();
    void client.cancelQueries({ queryKey });
    // Not kept once the session it was made in has ended, nor over a later save already read.
    client.setQueryData(queryKey, (current) =>
      current && current.revision > saved.revision ? current : current && saved,
    );
    void client.invalidateQueries({ queryKey: adminQueueQuery(account).queryKey });
  } catch (cause) {
    settingsChangeFailed(account, signal, cause, client);
    throw cause;
  }
}

/** Once the settings may have changed by another route, such as creating the GitHub App. */
export function settingsChanged(account: Account, client: QueryClient = appQueryClient) {
  const reads = { queryKey: accountReads(account) };
  void client.cancelQueries(reads);
  void client.invalidateQueries(reads);
}

/**
 * Once a request that changes the settings has failed. A refusal empties the shared answers, as a
 * refused read does. After any other answer they are read again, since part of the change may have
 * been made. A request that was aborted or lost may still be at work on the server, so a read now
 * can return the settings from before it: they count as old, and are read again after a while.
 */
export function settingsChangeFailed(
  account: Account,
  signal: AbortSignal,
  cause: unknown,
  client: QueryClient = appQueryClient,
) {
  const reads = { queryKey: accountReads(account) };
  if (accessDenied(cause)) {
    client
      .getQueryCache()
      .findAll(reads)
      .forEach((query) => query.reset());
  } else if (signal.aborted || isUnanswered(cause)) {
    void client.invalidateQueries({ ...reads, refetchType: 'none' });
    setTimeout(() => settingsChanged(account, client), ADMIN_UNANSWERED_CHANGE_MS);
  } else {
    settingsChanged(account, client);
  }
}
