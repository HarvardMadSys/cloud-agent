import { agentApiBase } from '@/config/env';
import { APIError } from '@/lib/utils/errors';

import type { AdminAuditActor, SettingPlace } from './admin';
import { fetchWithAuth, jsonOrThrow, safeFetch } from './client';
import type { ApiSchemas } from './generated';
import { getJson, jsonOrThrowKeeping, jsonRequest, requestJson, withQuery } from './request';

const CONFIGURATION = '/admin/agent/configuration';

// Fields without a value are left out of the answer, so these are not `Sent`.
export type SettingDefinition = ApiSchemas['SettingDefinition'];
export type SettingState = ApiSchemas['SettingState'];
export type SettingsPageView = ApiSchemas['SettingsPageView'];
/** What the deployment still needs before its features work. */
export type SetupState = ApiSchemas['SetupState'];
/** The settings pages, what each setting is now, and what is not set up. */
export type Configuration = Omit<ApiSchemas['ConfigurationResponse'], 'setup'> & {
  // COMPAT(remove-after=2027-01-31): every control plane sends it; then the published type does.
  setup?: SetupState;
};
export type ConfigurationChange = ApiSchemas['SaveConfigurationRequest'];
export type SavedConfiguration = ApiSchemas['SaveConfigurationResponse'];
/** A value that a setting got. Every field is sent, null where there is nothing to say. */
export type SettingChange = Omit<Required<ApiSchemas['SettingChange']>, 'by'> & {
  by: AdminAuditActor | null;
  /** Where else changes are recorded, for a value without a record. Only some settings say so. */
  elsewhere?: string | null;
};
export interface ConfigurationHistory {
  changes: SettingChange[];
  next_before: number | null;
}
export type RefusedSetting = ApiSchemas['RefusedSetting'];
export type ChangedSetting = ApiSchemas['ChangedSetting'];

/** The `error.type` of a save that was refused, with the settings it is about in `details`. */
export const SETTINGS_REFUSED = 'settings_refused';
export const CONFIGURATION_CHANGED = 'configuration_changed';
/** Of a save that was made, though the server cannot load the secrets it has now. */
export const SAVED_NOT_LOADED = 'settings_saved_not_loaded';

/** `recoveryToken` is for administrator setup, which has no session. */
function send(path: string, init: RequestInit, recoveryToken?: string): Promise<Response> {
  if (!recoveryToken) return fetchWithAuth(path, init);
  return safeFetch(`${agentApiBase}${path}`, {
    ...init,
    headers: { ...init.headers, Authorization: `Bearer ${recoveryToken}` },
    credentials: 'omit',
    cache: 'no-store',
  });
}

export async function getConfiguration(
  signal?: AbortSignal,
  recoveryToken?: string,
): Promise<Configuration> {
  const answer = await jsonOrThrow<Partial<Configuration>>(
    await send(CONFIGURATION, { signal, cache: 'no-store' }, recoveryToken),
  );
  // A control plane from before this page answers something else for a while during a deployment.
  if (!Array.isArray(answer.pages) || !answer.documents) {
    throw new Error('The control plane sent no settings.');
  }
  return answer as Configuration;
}

/** Saves all of `change` or none of it. */
export async function saveConfiguration(
  change: ConfigurationChange,
  recoveryToken?: string,
): Promise<SavedConfiguration> {
  const response = await send(CONFIGURATION, jsonRequest('PUT', change), recoveryToken);
  return jsonOrThrowKeeping<SavedConfiguration, { detail?: { error?: { settings?: unknown } } }>(
    response,
    (body) => {
      const settings = body?.detail?.error?.settings;
      return Array.isArray(settings) ? { settings } : undefined;
    },
  );
}

/**
 * Saves one setting of the application, for a form that has no other. A refusal says what is wrong
 * with the setting, where that of a save only counts what it refused.
 */
export async function saveApplicationSetting(
  key: string,
  value: string,
  reviewedRevision: number,
): Promise<void> {
  try {
    await saveConfiguration({
      documents: [
        {
          document: 'application',
          reviewed_revision: reviewedRevision,
          changes: { [key]: value },
        },
      ],
    });
  } catch (cause) {
    const refused = settingsIn<RefusedSetting>(cause, SETTINGS_REFUSED)[0];
    if (refused) throw new APIError(SETTINGS_REFUSED, refused.message, 422);
    throw cause;
  }
}

/** What somebody else has saved for `key` since the revision that a save named, if it says so. */
export const changedMeanwhile = (cause: unknown, key: string): ChangedSetting | undefined =>
  settingsIn<ChangedSetting>(cause, CONFIGURATION_CHANGED).find((one) => one.key === key);

const settingsIn = <Setting>(cause: unknown, code: string): Setting[] =>
  cause instanceof APIError && cause.code === code && Array.isArray(cause.details?.settings)
    ? (cause.details.settings as Setting[])
    : [];

async function readHistory(
  query: Partial<SettingPlace> & { before?: number; limit: number },
  signal?: AbortSignal,
): Promise<ConfigurationHistory> {
  const answer = await getJson<Partial<ConfigurationHistory>>(
    withQuery(`${CONFIGURATION}/history`, { ...query }),
    signal,
  );
  // As for the settings: the control plane before this one answers something else.
  if (!Array.isArray(answer.changes)) throw new Error('The server is being updated.');
  return answer as ConfigurationHistory;
}

/** What the newest `limit` saves of `document`, or of every document, have changed. */
export const getRecentSaves = (limit: number, document?: string, signal?: AbortSignal) =>
  readHistory({ document, limit }, signal);

/** The values that one setting has had, newest first, from `before` on. */
export const getSettingHistory = (
  place: SettingPlace,
  page: { before?: number; limit: number },
  signal?: AbortSignal,
) => readHistory({ ...place, ...page }, signal);

export const sendTestAlert = () =>
  requestJson<ApiSchemas['AlertTestResult']>('/admin/agent/settings/test-alert', {
    method: 'POST',
  });
