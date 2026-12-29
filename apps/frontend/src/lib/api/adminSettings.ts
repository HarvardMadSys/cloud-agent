import { agentApiBase } from '@/config/env';

import { fetchWithAuth, jsonOrThrow, safeFetch } from './client';
import { jsonOrThrowKeeping, jsonRequest } from './request';

const SETTINGS = '/admin/agent/settings';

export type AdminSettingValue = string | number | boolean;

export interface AdminSettingDefinition {
  key: string;
  label: string;
  /** The name the admin pages showed before, which the search still finds. */
  former_label?: string;
  description: string;
  /** `page.md#section`. */
  guide?: string;
  category: string;
  kind: 'string' | 'boolean' | 'integer' | 'number';
  default: AdminSettingValue;
  /** The unit an amount is stored in; a plain count has none. */
  unit?: string;
  minimum?: number;
  maximum?: number;
  choices?: string[];
  minimum_bytes?: number;
  /** In characters, for a text. */
  maximum_length?: number;
  read_only?: boolean;
  /** Always null in a snapshot. */
  secret: boolean;
  /**
   * Where a saved secret is sent: changing one of these settings is refused unless the same save
   * replaces or clears the secret.
   */
  sent_to?: string[];
}

export interface AgentAdminSettings {
  revision: number;
  definitions: AdminSettingDefinition[];
  values: Record<string, AdminSettingValue | null>;
  secret_configured: Record<string, boolean>;
  setup?: {
    required: boolean;
    groups: {
      key: string;
      label: string;
      required: boolean;
      needs_setup: boolean;
      missing: { key: string; label: string }[];
    }[];
    bootstrap_missing: { key: string; label: string }[];
  };
}

async function settingsRequest(init: RequestInit, recoveryToken?: string): Promise<Response> {
  if (recoveryToken) {
    return safeFetch(`${agentApiBase}${SETTINGS}`, {
      ...init,
      headers: { ...init.headers, Authorization: `Bearer ${recoveryToken}` },
      credentials: 'omit',
      cache: 'no-store',
    });
  }
  return fetchWithAuth(SETTINGS, init);
}

export async function getAgentAdminSettings(
  signal?: AbortSignal,
  recoveryToken?: string,
): Promise<AgentAdminSettings> {
  return jsonOrThrow<AgentAdminSettings>(
    await settingsRequest({ signal, cache: 'no-store' }, recoveryToken),
  );
}

/** Keeps the key a refused save named as `details.setting`. */
function settingsJson<T>(resp: Response): Promise<T> {
  return jsonOrThrowKeeping<T, { detail?: { error?: { setting?: unknown } } }>(resp, (body) => {
    const setting = body?.detail?.error?.setting;
    return typeof setting === 'string' ? { setting } : undefined;
  });
}

/** Null restores the default. A 409 means that the settings have moved past `expectedRevision`. */
export async function setAgentAdminSettings(
  settings: Record<string, AdminSettingValue | null>,
  expectedRevision: number,
  signal?: AbortSignal,
  recoveryToken?: string,
): Promise<AgentAdminSettings> {
  return settingsJson<AgentAdminSettings>(
    await settingsRequest(
      jsonRequest('PUT', { settings, expected_revision: expectedRevision }, signal),
      recoveryToken,
    ),
  );
}
