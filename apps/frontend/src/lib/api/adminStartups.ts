import { APIError } from '@/lib/utils/errors';

import type { ApiSchemas } from './generated';
import { getJson, withQuery } from './request';
import type { Sent } from './sent';

const STARTUPS = '/admin/agent/startups';

/** How the turns of a period started. A length that nothing gave is null. */
export type AdminStartupSummary = Sent<ApiSchemas['AdminStartupSummary']>;
export type AdminStartupGroup = Sent<ApiSchemas['AdminStartupGroup']>;
export type AdminStartupStage = Sent<ApiSchemas['AdminStartupStage']>;

/** The startup of one run of a turn. */
export type AdminStartup = Sent<ApiSchemas['AdminStartup']>;
export type AdminStartupList = Sent<ApiSchemas['AdminStartupList']>;
/** `lost` was cut off with its run, and `open` is still under way. */
export type StartupState = AdminStartup['state'];

interface Window {
  since?: string;
  until?: string;
}

/** `unknown` as a version or a path selects those it was not recorded for. */
export interface StartupFilters {
  runtime?: string;
  runtime_version?: string;
  execution_profile?: string;
  path?: string;
  host?: string;
}

/** With one that names a turn, a task or a run and no `since`, they are of any time. */
export interface StartupListFilters extends StartupFilters {
  state?: StartupState;
  job_id?: string;
  thread_id?: string;
  attempt_id?: number;
}

/** Null for a period that has too many startups to add up. */
export async function getAdminStartupSummary(
  query: StartupFilters & Window,
  signal?: AbortSignal,
): Promise<AdminStartupSummary | null> {
  try {
    return await getJson(withQuery(`${STARTUPS}/summary`, { ...query }), signal);
  } catch (cause) {
    if (cause instanceof APIError && cause.code === 'window_too_wide') return null;
    throw cause;
  }
}

/**
 * A page of startups, newest first. It looks at a bounded number of runs, so it can have none that
 * match and still have a next one. `cursor` holds the window of the first page.
 */
export function getAdminStartups(
  query: StartupListFilters & Window & { cursor?: string; limit?: number },
  signal?: AbortSignal,
): Promise<AdminStartupList> {
  return getJson(withQuery(STARTUPS, { ...query }), signal);
}
