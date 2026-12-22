/**
 * What an OAuth return page says about an authorization that did not finish.
 *
 * The outcome arrives in the query string, and so does anything a crafted link puts there, where it
 * would read as the app speaking. So these pages show wording written here, chosen by the outcome
 * the redirect names; any other text is shortened, quoted and labelled as unverified.
 */

import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import '@/lib/i18n/dictionaries/integrations';

/**
 * RFC 6749 §4.1.2.1, plus the two GitHub adds; fragments, framed by the MCP section's own sentence.
 */
const AUTHORIZATION_ERRORS = new Map<string, string>([
  ['access_denied', 'access was cancelled or denied'],
  ['invalid_request', 'the authorization request was refused as invalid'],
  ['unauthorized_client', 'this app is not allowed to ask for authorization this way'],
  ['unsupported_response_type', 'the server does not support this kind of authorization'],
  ['invalid_scope', 'the requested permissions were refused'],
  ['server_error', 'the server hit an error while authorizing'],
  ['temporarily_unavailable', 'the server is temporarily unavailable'],
  ['redirect_uri_mismatch', 'the app’s registered callback address does not match this site'],
  ['application_suspended', 'the app has been suspended'],
]);

/**
 * The fixed reasons that `apps/backend/cloud_agent/api/mcp_authorization.py` sends back as
 * `mcp_message`. One added there and not here still shows, as unverified detail.
 */
const MCP_CALLBACK_REASONS = new Set([
  'GitHub sign-in was cancelled. You can try again.',
  'missing state or code',
  'sign in to the account that started this authorization, then sign in to the server again',
  'this authorization expired, was already used, or was started by another account',
  'this authorization is not for that connection',
  'that connection was removed',
  'the connection was reconfigured',
  'the connection was reconnected',
  'a newer authorization replaced this one',
  'this flow could not be read',
  'the connection changed during authorization',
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

export function describeMcpAuthorizationFailure(message: string | null | undefined): string {
  const generic = 'Sign-in did not complete. Try again.';
  const reason = message?.trim();
  if (!reason) return generic;
  if (MCP_CALLBACK_REASONS.has(reason)) return reason;
  const known = AUTHORIZATION_ERRORS.get(reason);
  if (known) return `Sign-in did not complete: ${known} (${reason}). Try again.`;
  const detail = quotable(reason);
  return detail ? `${generic} Unverified detail from the redirect: “${detail}”` : generic;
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
