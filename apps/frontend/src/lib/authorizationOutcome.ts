/**
 * What an OAuth return page says about an authorization that did not finish.
 *
 * The outcome arrives in the query string, and so does anything a crafted link puts there, where it
 * would read as the app speaking. So these pages show wording written here, chosen by the outcome
 * the redirect names; any other text is shortened, quoted and labelled as unverified.
 */

import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { serviceSentence } from '@/lib/i18n/mcpServiceText';
import '@/lib/i18n/dictionaries/integrations';
import '@/lib/i18n/dictionaries/mcpServers';

/**
 * RFC 6749 §4.1.2.1, plus the two GitHub adds; fragments, framed by the MCP section's own sentence.
 */
const AUTHORIZATION_ERRORS = new Map<string, TranslationKey>([
  ['access_denied', 'mcpServers.auth.accessDenied'],
  ['invalid_request', 'mcpServers.auth.invalidRequest'],
  ['unauthorized_client', 'mcpServers.auth.unauthorizedClient'],
  ['unsupported_response_type', 'mcpServers.auth.unsupportedResponseType'],
  ['invalid_scope', 'mcpServers.auth.invalidScope'],
  ['server_error', 'mcpServers.auth.serverError'],
  ['temporarily_unavailable', 'mcpServers.auth.temporarilyUnavailable'],
  ['redirect_uri_mismatch', 'mcpServers.auth.redirectUriMismatch'],
  ['application_suspended', 'mcpServers.auth.applicationSuspended'],
]);

/** The same errors as `/connected` says them, a whole sentence each. */
const PROVIDER_ERRORS = new Map<string, TranslationKey>([
  ['access_denied', 'integrations.authError.accessDenied'],
  ['invalid_request', 'integrations.authError.invalidRequest'],
  ['unauthorized_client', 'integrations.authError.unauthorizedClient'],
  ['unsupported_response_type', 'integrations.authError.unsupportedResponseType'],
  ['invalid_scope', 'integrations.authError.invalidScope'],
  ['server_error', 'integrations.authError.serverError'],
  ['temporarily_unavailable', 'integrations.authError.temporarilyUnavailable'],
  ['redirect_uri_mismatch', 'integrations.authError.redirectUriMismatch'],
  ['application_suspended', 'integrations.authError.applicationSuspended'],
]);

const DETAIL_LIMIT = 120;

/**
 * Query-string text fit to quote. Control and formatting characters go first: a bidirectional
 * override would reorder what is on screen.
 */
function quotable(text: string): string {
  const flat = text
    .replace(/[\p{Cc}\p{Cf}]/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  // By code point, so the cut never splits a surrogate pair.
  const characters = Array.from(flat);
  return characters.length > DETAIL_LIMIT
    ? `${characters.slice(0, DETAIL_LIMIT - 1).join('')}…`
    : flat;
}

/**
 * From `mcp_message`: one of the fixed reasons that `mcp_authorization.py` sends back, an error
 * code, or anything else. A reason added there and not to `mcpService.ts` shows as unverified.
 */
export function describeMcpAuthorizationFailure(
  t: Translator,
  message: string | null | undefined,
): string {
  const generic = t('mcpServers.auth.failed');
  const reason = message?.trim();
  if (!reason) return generic;
  const fixed = serviceSentence(reason, 'mcpService.return.');
  if (fixed) return t(fixed);
  const known = AUTHORIZATION_ERRORS.get(reason);
  if (known) return t('mcpServers.auth.failedBecause', { why: t(known), code: reason });
  const detail = quotable(reason);
  return detail ? t('integrations.authError.withDetail', { summary: generic, detail }) : generic;
}

/**
 * From the provider's `error` code. Its `error_description` is free text, so it shows only as
 * detail, when the code names nothing known.
 */
export function describeProviderAuthorizationFailure(
  t: Translator,
  providerName: string,
  error: string | null | undefined,
  description: string | null | undefined,
): string {
  const code = error?.trim() ?? '';
  const known = PROVIDER_ERRORS.get(code);
  if (known) return t(known, { code });
  const generic = t('integrations.authError.incomplete', { name: providerName });
  const detail = quotable(description?.trim() || code);
  return detail ? t('integrations.authError.withDetail', { summary: generic, detail }) : generic;
}
