import 'server-only';
import { connection } from 'next/server';
import type { AuthConfig } from '@/lib/api/accounts';
import { controlPlaneUrl, readPublic } from './controlPlane.server';

/** Copies the public fields alone: of the provider, only its name. */
function parseAuthConfig(value: unknown): AuthConfig | null {
  const config = value as Partial<AuthConfig> | null;
  if (typeof config?.signup_enabled !== 'boolean') return null;
  const name = config.sign_in_provider?.name;
  return {
    signup_enabled: config.signup_enabled,
    sign_in_provider: typeof name === 'string' && name.trim() ? { name } : null,
  };
}

/** Read per request, so that the first document shows them; null leaves it to the browser. */
export async function readRuntimeAuthConfig(): Promise<AuthConfig | null> {
  await connection();
  const api = controlPlaneUrl();
  return api ? readPublic(`${api}/v1/auth/config`, parseAuthConfig) : null;
}
