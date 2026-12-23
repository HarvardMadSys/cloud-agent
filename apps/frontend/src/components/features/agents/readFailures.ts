import { APIError, failureText } from '@/lib/utils/errors';

/**
 * The API's 404. For a turn it answers alike for one that never existed, one deleted, and another
 * account's.
 */
export function isMissing(cause: unknown): boolean {
  return cause instanceof APIError && cause.statusCode === 404;
}

/** Whether the host stopped the read at its output limit and answered 413. */
export function isTooLarge(cause: unknown): boolean {
  return cause instanceof APIError && cause.statusCode === 413;
}

/** Whether the same read may be answered later: it was not refused, it only got no answer now. */
export function mayPass(cause: unknown): boolean {
  const status = cause instanceof APIError ? cause.statusCode : undefined;
  return status === undefined || status >= 500 || status === 408 || status === 429;
}

/** The API's 403: this account may no longer read it. */
export function isForbidden(cause: unknown): boolean {
  return cause instanceof APIError && cause.statusCode === 403;
}

/**
 * A failed read of the turn on screen in words, or `null` for a turn that is not there, which no
 * retry could read.
 */
export function jobReadError(cause: unknown): string | null {
  return isMissing(cause) ? null : failureText(cause, 'could not load the task');
}

export const filesError = (cause: unknown): string =>
  failureText(cause, 'Could not load workspace files');
