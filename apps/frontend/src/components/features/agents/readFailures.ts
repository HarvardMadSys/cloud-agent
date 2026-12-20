import { APIError, failureText } from '@/lib/utils/errors';

// What a failed read of a turn, or of its workspace, leaves on screen.

/**
 * Whether a read found nothing at what it names: the API's 404. For a turn,
 * the API answers it alike for one that never existed, one deleted, and
 * another account's, so as not to say which. Reading it again finds nothing.
 */
export function isMissing(cause: unknown): boolean {
  return cause instanceof APIError && cause.statusCode === 404;
}

/**
 * A failed read of the turn on screen in words, offered with Retry, or `null`
 * for a turn that is not there: no failure, and nothing a retry could read,
 * so the page says the turn was not found instead.
 */
export function jobReadError(cause: unknown): string | null {
  return isMissing(cause) ? null : failureText(cause, 'could not load the task');
}

/** A failed read of the workspace's folders or files, in words. */
export const filesError = (cause: unknown): string =>
  failureText(cause, 'Could not load workspace files');
