import { config } from '@/config/env';

import { fetchWithAuth, jsonOrThrow, safeFetch } from './client';
import { jsonOrThrowKeeping } from './request';

const SETTINGS = '/admin/agent/settings';

export type AdminSettingValue = string | number | boolean;

export interface AdminSettingDefinition {
  key: string;
  label: string;
  /** One short sentence; the longer explanation is in `guide`. */
  description: string;
  /** The guide section that explains it, as `page.md#section`; absent when none does. */
  guide?: string;
  category: string;
  kind: 'string' | 'boolean' | 'integer' | 'number';
  default: AdminSettingValue;
  minimum?: number;
  maximum?: number;
  choices?: string[];
  minimum_bytes?: number;
  /** Pinned identity and existing credential keys need a separate migration. */
  read_only?: boolean;
  /** Secrets are write-only; their values are always null in a snapshot. */
  secret: boolean;
  /**
   * For a secret: the settings that say where it is sent. While it is saved,
   * a change to one of them is refused unless the same save replaces or
   * clears the secret.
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
      configured: boolean;
      needs_setup: boolean;
      missing: { key: string; label: string }[];
    }[];
    bootstrap_missing: { key: string; label: string }[];
  };
}

async function settingsRequest(init: RequestInit, recoveryToken?: string): Promise<Response> {
  if (recoveryToken) {
    return safeFetch(`${config.apiBase}${SETTINGS}`, {
      ...init,
      headers: { ...init.headers, Authorization: `Bearer ${recoveryToken}` },
      credentials: 'omit',
      cache: 'no-store',
    });
  }
  return fetchWithAuth(config.apiBase, SETTINGS, init);
}

export async function getAgentAdminSettings(
  signal?: AbortSignal,
  recoveryToken?: string,
): Promise<AgentAdminSettings> {
  return jsonOrThrow<AgentAdminSettings>(
    await settingsRequest({ signal, cache: 'no-store' }, recoveryToken),
  );
}

/**
 * `jsonOrThrow`, keeping which setting a refused save named. The server's
 * `invalid_setting` refusal carries its key as `setting`, which the shared
 * parser drops; it is kept as the error's `details.setting`.
 */
function settingsJson<T>(resp: Response): Promise<T> {
  return jsonOrThrowKeeping<T, { detail?: { error?: { setting?: unknown } } }>(resp, (body) => {
    const setting = body?.detail?.error?.setting;
    return typeof setting === 'string' ? { setting } : undefined;
  });
}

/**
 * Patch only the named settings. Null restores the built-in default.
 *
 * Refused with a 409 unless the settings are still at `expectedRevision`, the
 * revision the change was reviewed against, and with a 422 naming the setting
 * (`details.setting`) when one value is not valid for it.
 */
export async function setAgentAdminSettings(
  settings: Record<string, AdminSettingValue | null>,
  expectedRevision: number,
  signal?: AbortSignal,
  recoveryToken?: string,
): Promise<AgentAdminSettings> {
  return settingsJson<AgentAdminSettings>(
    await settingsRequest(
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ settings, expected_revision: expectedRevision }),
        signal,
      },
      recoveryToken,
    ),
  );
}
