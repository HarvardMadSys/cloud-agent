import { Refusal } from '@/lib/utils/errors';
import '@/lib/i18n/dictionaries/mcpServers';

/** Check an untrusted sign-in destination immediately before browser navigation. */
export function validateMcpAuthorizationUrl(value: string): string {
  const error = new Refusal('mcpServers.failed.unsafeAddress');
  if (
    typeof value !== 'string' ||
    !/^https:\/\//i.test(value) ||
    /\s|\\/.test(value) ||
    Array.from(value).some((char) => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127)
  ) {
    throw error;
  }
  let url: URL;
  try {
    // No base URL: relative and protocol-relative addresses are not accepted.
    url = new URL(value);
  } catch {
    throw error;
  }
  const authority = value.slice(value.indexOf('://') + 3).split(/[/?#]/, 1)[0];
  if (
    url.protocol !== 'https:' ||
    !url.hostname ||
    !authority ||
    authority.includes('@') ||
    value.includes('#')
  ) {
    throw error;
  }
  return value;
}
